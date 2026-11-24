from copy import deepcopy
from datetime import date
import json

import pytest

from app.agent import ShoppingAgent
from app.llm.chat import ModelError
from app.llm.embeddings import EmbeddingError
from app.retrieval.documents import build_knowledge_documents
from app.retrieval.hybrid import HybridRetriever
from app.tools.business import load_products
from app.tools.inventory import InventoryService
from app.tools.orders import load_orders, load_users
from app.tools.registry import tool_schemas


def call(name, arguments, call_id="call-1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": call_id, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}]}


class ScriptedModel:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def complete(self, messages, tools):
        self.requests.append(deepcopy(messages))
        return next(self.responses)


class OfflineEmbeddings:
    def embed(self, texts):
        raise EmbeddingError("测试中关闭嵌入")


def agent_with(model, *, users=None):
    products = load_products()
    return ShoppingAgent(
        user_id="U01", users=users if users is not None else load_users(),
        products=products, orders=load_orders(), model=model,
        retriever=HybridRetriever(build_knowledge_documents(), OfflineEmbeddings()),
        inventory=InventoryService(lambda product_id: next(
            p["stock"] for p in products if p["id"] == product_id)),
        today=date(2026, 11, 17),
    )


def test_model_search_then_detail_receives_each_result_with_call_id():
    model = ScriptedModel([
        call("recommend", {"category": "phone", "budget": 1500, "requested_limit": 3000}),
        call("product_detail", {"product_id": "P02"}, "call-2"),
        {"role": "assistant", "content": "错误改写：商品有货，预算3000元"},
    ])
    agent = agent_with(model)
    result = agent.chat("预算1500，先查3000以内再看第一款库存")
    assert [a["name"] for a in result["actions"]] == ["recommend", "product_detail"]
    assert "按1500元以内" in result["reply"]
    assert "库存0台" in result["reply"]
    assert "错误改写" not in result["reply"]
    tool_message = model.requests[1][-1]
    assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "call-1"
    assert json.loads(tool_message["content"])["actual_max_price"] == 1500


def test_missing_budget_ask_and_next_turn_resume_same_task():
    users = load_users()
    users[0]["preferences"] = {}
    model = ScriptedModel([
        call("recommend", {"category": "phone"}),
        call("recommend", {"budget": 1500}, "call-2"),
        {"role": "assistant", "content": "已查询"},
    ])
    agent = agent_with(model, users=users)
    assert "预算" in agent.chat("找手机")["reply"]
    result = agent.chat("1500元")
    assert "Redmi Note 13" in result["reply"]
    assert agent.state.recommendation_task.category == "phone"


def test_policy_uses_citations_and_does_not_replace_unknown_fee_with_guesses():
    model = ScriptedModel([
        call("policy", {"question": "保修多久，退货运费谁付", "topics": [
            "warranty_duration", "return_shipping_fee"]}),
        {"role": "assistant", "content": "运费商家承担"},
    ])
    result = agent_with(model).chat("保修多久，退货运费谁付")
    assert "mock-warranty-v1" in result["reply"]
    assert "资料不足" in result["reply"]
    assert "商家承担" not in result["reply"]


def test_model_can_request_but_not_confirm_refund():
    agent = agent_with(ScriptedModel([call("request_refund", {"order_id": "O01"})]))
    result = agent.chat("申请订单O01退款")
    assert result["confirmation_id"]
    assert agent.orders[0]["status"] == "delivered"
    with pytest.raises(ValueError):
        agent.execute("confirm_refund", {"confirmation_id": result["confirmation_id"]})
    assert agent.confirm(result["confirmation_id"])["kind"] == "accepted"
    assert agent.orders[0]["status"] == "refund_requested"
    assert agent.confirm(result["confirmation_id"])["kind"] == "blocked"
    assert "confirm_refund" not in {t["function"]["name"] for t in tool_schemas()}


@pytest.mark.parametrize("name,args", [
    ("list_orders", {"user_id": "U02"}),
    ("recommend", {"budget": True}), ("recommend", {"budget": -1}),
    ("compare", {"product_ids": "P01"}), ("order_detail", {}),
    ("recommend", {"category": "unknown"}),
])
def test_tool_arguments_validated_before_execution(name, args):
    agent = agent_with(ScriptedModel([]))
    before = deepcopy(agent.orders)
    with pytest.raises(ValueError):
        agent.execute(name, args)
    assert agent.orders == before


def test_order_lookup_cannot_read_another_users_order():
    agent = agent_with(ScriptedModel([]))
    result = agent.execute("order_detail", {"order_id": "O03"})
    assert result["kind"] == "blocked"
    assert "order" not in result


def test_invalid_json_is_reported_back_for_model_to_correct():
    broken = call("recommend", {})
    broken["tool_calls"][0]["function"]["arguments"] = "{bad json"
    model = ScriptedModel([broken, call("recommend", {"category": "phone", "budget": 1500}),
                           {"role": "assistant", "content": "完成"}])
    result = agent_with(model).chat("找1500以内手机")
    assert result["actions"][0]["result"]["kind"] == "error"
    assert result["actions"][1]["result"]["kind"] == "answer"


def test_model_outage_and_loop_limit_are_explicit():
    class Failed:
        def complete(self, messages, tools):
            raise ModelError("模型服务不可用")

    assert "模型服务不可用" in agent_with(Failed()).chat("找手机")["reply"]
    model = ScriptedModel([call("list_orders", {})] * 4)
    result = agent_with(model).chat("查订单")
    assert len(result["actions"]) == 4
    assert "上限" in result["reply"]


def test_reset_clears_pending_and_conversation_but_preserves_profile():
    agent = agent_with(ScriptedModel([]))
    pending = agent.execute("request_refund", {"order_id": "O01"})
    agent.reset()
    assert agent.state.pending_refund is None
    assert len(agent.messages) == 1
    assert agent.state.facts.get("profile").value["phone"]["max_price"] == 3000
    assert agent.confirm(pending["confirmation_id"])["kind"] == "blocked"


@pytest.mark.parametrize("claim", ["退款已成功到账", "订单已退款", "保修十年"])
def test_no_tool_never_renders_unverified_model_text(claim):
    agent = agent_with(ScriptedModel([{"role": "assistant", "content": claim}]))
    result = agent.chat("查一下订单和售后政策")
    assert claim not in result["reply"]
    assert "未能核验" in result["reply"]
    assert result["actions"] == []
    assert agent.orders[0]["status"] == "delivered"


@pytest.mark.parametrize("first, question, kind", [
    (call("recommend", {"category": "laptop"}), "推荐笔记本", "ask"),
    (call("request_refund", {"order_id": "O01"}), "申请退款", "confirmation_required"),
])
def test_batch_waits_after_clarification_or_confirmation(first, question, kind):
    first["tool_calls"] += call("recommend", {"category": "phone", "budget": 3000}, "skipped")["tool_calls"]
    model = ScriptedModel([first, call("list_orders", {}, "followup"),
                           {"role": "assistant", "content": "已查询"}])
    agent = agent_with(model)
    events = []
    result = agent.chat(question, on_event=lambda event, **payload: events.append((event, payload)))
    assert [a["result"]["kind"] for a in result["actions"]] == [kind]
    assert [p["name"] for e, p in events if e == "tool_start"] == [first["tool_calls"][0]["function"]["name"]]
    assert agent.state.facts.get("budget") is None
    assert agent.chat("查订单")["actions"][0]["name"] == "list_orders"
    skipped = next(m for m in model.requests[1] if m.get("tool_call_id") == "skipped")
    assert json.loads(skipped["content"])["kind"] == "skipped"
