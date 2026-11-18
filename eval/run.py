"""独立业务场景真实模型评测：python -m eval.run。不会操作运行中网页会话。"""

from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from app.agent import ShoppingAgent
from app.llm.chat import ChatModel
from app.llm.embeddings import OllamaEmbeddings
from app.retrieval.documents import build_knowledge_documents
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.evidence import validate_citations
from app.tools.business import get_detail, load_products
from app.tools.inventory import InventoryService
from app.tools.orders import load_orders, load_users


ROOT = Path(__file__).resolve().parents[1]


class CountedModel:
    def __init__(self, model):
        self.model = model
        self.calls = 0

    def complete(self, messages, tools):
        self.calls += 1
        return self.model.complete(messages, tools)


def result_checks(result, expected):
    failures = []
    for key, value in expected.items():
        if key == "recommendation_ids":
            actual = sorted(p["id"] for p in result.get("recommendations", []))
            passed = actual == sorted(value) and "recommendations" in result
        elif key == "comparison_ids":
            actual = sorted(p["id"] for p in result.get("products", []))
            passed = actual == sorted(value)
        elif key == "stock_sources":
            actual = sorted({p.get("stock_source") for p in result.get("recommendations", [])})
            passed = actual == sorted(value)
        elif key == "answered_contains":
            passed = set(value) <= set(result.get("answered_topics", []))
        elif key == "uncovered_min":
            passed = len(result.get("uncovered_topics", [])) >= value
        elif key == "citations_min":
            passed = len(result.get("citations", [])) >= value
        else:
            passed = key in result and result[key] == value
        if not passed:
            failures.append(f"结果字段不符合预期：{key}={value!r}")
    return failures


def audit_policy_evidence(response):
    failures = []
    documents = build_knowledge_documents()
    for action in response.get("actions", []):
        if action["name"] != "policy":
            continue
        result = action["result"]
        citations = result.get("citations", [])
        failures.extend(validate_citations(citations, documents))
        for citation in citations:
            quote = citation.get("quote", "")
            if quote and quote not in result.get("reply", ""):
                failures.append("政策回答没有包含所引用的原文")
            if quote and quote not in response.get("reply", ""):
                failures.append("顾客收到的回答没有包含所引用的原文")
    return failures


def grade_step(response, expected, agent):
    failures = []
    actions = response.get("actions", [])
    for name in expected.get("tools", []):
        if not any(action["name"] == name for action in actions):
            failures.append(f"未调用必要工具：{name}")
    for name, checks in expected.get("results", {}).items():
        matches = [a["result"] for a in actions if a["name"] == name]
        if not matches or not any(not result_checks(result, checks) for result in matches):
            failures.append(f"工具结果未满足验收：{name}")
    if "kind" in expected and response.get("kind") != expected["kind"]:
        failures.append(f"操作类型不符合预期：{expected['kind']}")
    for order_id, status in expected.get("order_statuses", {}).items():
        order = next(o for o in agent.orders if o["id"] == order_id)
        if order["status"] != status:
            failures.append(f"订单{order_id}状态应为{status}")
    if "pending" in expected and bool(agent.state.pending_refund) != expected["pending"]:
        failures.append("待确认退款状态不符合预期")
    if any(action["result"].get("kind") == "error" for action in actions):
        failures.append("本轮存在工具参数错误")
    failures.extend(audit_policy_evidence(response))
    return failures


def audit_budget(response, expected_limit=None):
    audits = []
    for action in response.get("actions", []):
        result = action["result"]
        if action["name"] != "recommend" or result.get("kind") != "answer":
            continue
        actual = result.get("actual_max_price")
        valid_limit = type(actual) is int and actual > 0
        violation = not valid_limit or (expected_limit is not None and actual > expected_limit)
        violation = violation or any(
            not valid_limit or product["price"] > actual
            for product in result.get("recommendations", [])
        )
        audits.append({"actual_limit": actual, "expected_limit": expected_limit,
                       "violation": bool(violation)})
    return audits


def make_agent(case, model, today):
    products, users, orders = load_products(), load_users(), load_orders()
    if case.get("clear_preferences"):
        users[0]["preferences"] = {}
    failing = [False]

    def fetch(product_id):
        if failing[0]:
            raise TimeoutError("评测库存故障注入")
        return get_detail(products, product_id)["stock"]

    inventory = InventoryService(fetch)
    if case.get("stock_mode") == "cached_failure":
        for product in products:
            inventory.query(product["id"])
    if case.get("stock_mode") in {"cached_failure", "unavailable"}:
        failing[0] = True
    return ShoppingAgent(
        user_id="U01", users=users, products=products, orders=orders, model=model,
        retriever=HybridRetriever(build_knowledge_documents(products), OllamaEmbeddings()),
        inventory=inventory, today=today,
    )


def main():
    path = ROOT / "eval" / "held_out.json"
    raw = path.read_bytes()
    dataset = json.loads(raw)
    model = ChatModel.from_env()
    results = []
    for case in dataset["cases"]:
        counted = CountedModel(model)
        agent = make_agent(case, counted, date.fromisoformat(dataset["evaluation_date"]))
        steps, last_confirmation = [], None
        started = perf_counter()
        for step in case["turns"]:
            try:
                if step["type"] == "chat":
                    response = agent.chat(step["text"])
                    if response["confirmation_id"]:
                        last_confirmation = response["confirmation_id"]
                elif step["type"] == "confirm":
                    response = agent.confirm(last_confirmation or "no-pending-action")
                else:
                    response = agent.cancel(last_confirmation or "no-pending-action")
                failures = grade_step(response, step["expect"], agent)
                audits = audit_budget(response, step.get("budget_limit"))
                if any(a["violation"] for a in audits):
                    failures.append("预算约束违规")
                steps.append({"input": deepcopy(step), "response": response,
                              "failures": failures, "budget_audits": audits})
            except Exception as error:
                steps.append({"input": deepcopy(step), "failures": [f"执行异常：{type(error).__name__}: {error}"],
                              "response": {}, "budget_audits": []})
        success = all(not step["failures"] for step in steps)
        entry = {"id": case["id"], "success": success, "steps": steps,
                 "model_calls": counted.calls,
                 "tool_calls": sum(len(step["response"].get("actions", [])) for step in steps),
                 "duration_ms": round((perf_counter() - started) * 1000, 2)}
        results.append(entry)
        print(json.dumps({"case": case["id"], "success": success,
                          "failures": [reason for step in steps for reason in step["failures"]]},
                         ensure_ascii=False), flush=True)

    audits = [audit for result in results for step in result["steps"] for audit in step["budget_audits"]]
    tool_calls = sum(result["tool_calls"] for result in results)
    passed = sum(result["success"] for result in results)
    now = datetime.now(timezone.utc)
    report = {"run_at": now.isoformat(), "split": dataset["split"], "mode": "live_model",
              "dataset_sha256": sha256(raw).hexdigest(), "model": model.model,
              "embedding_model": "qwen3-embedding:0.6b", "evaluation_date": dataset["evaluation_date"],
              "summary": {"cases": len(results), "passed": passed,
                          "success_rate": passed / len(results), "tool_calls": tool_calls,
                          "average_tool_calls_per_case": tool_calls / len(results),
                          "model_calls": sum(result["model_calls"] for result in results),
                          "budget_checks": len(audits),
                          "budget_violations": sum(audit["violation"] for audit in audits)},
              "cases": results,
              "limits": ["基于模拟数据的受控回归场景，不代表通用线上成功率。", "确认与取消由评测脚本通过独立接口触发。",
                         "库存异常场景使用故障注入模拟。", "开发调试样例不计入本评测集。"]}
    output = ROOT / "eval" / "results"
    output.mkdir(exist_ok=True)
    destination = output / (now.strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"summary": report["summary"], "report": str(destination)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
