"""隔离的演示运行时：固定模拟日期并使用独立的内存订单数据。"""

from datetime import date
from decimal import Decimal
import json
import re

from app.llm.embeddings import EmbeddingError
from app.retrieval.documents import build_knowledge_documents
from app.retrieval.hybrid import HybridRetriever
from app.runtime import Runtime
from app.tools.business import load_products


DEMO_DATE = date(2026, 11, 17)


def call(name, arguments):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": "demo_" + name, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments, ensure_ascii=False),
        }},
    ]}


def answer(content):
    return {"role": "assistant", "content": content}


class ScriptedDemoModel:
    def __init__(self):
        self.products = load_products()

    def _product_ids(self, text):
        compact = re.sub(r"\s+", "", text).casefold()
        matches = [(match.start(), match.group().upper())
                   for match in re.finditer(r"p\d{2}(?!\d)", compact)]
        aliases = {}
        for product in self.products:
            words = product["name"].split()
            for length in range(2, len(words) + 1):
                alias = "".join(words[:length]).casefold()
                aliases.setdefault(alias, set()).add(product["id"])
        for alias, ids in aliases.items():
            if len(ids) == 1 and alias in compact:
                matches.append((compact.index(alias), next(iter(ids))))
        # 单词商品名（如 WH-1000XM5）也支持完整匹配。
        for product in self.products:
            name = re.sub(r"\s+", "", product["name"]).casefold()
            if name in compact:
                matches.append((compact.index(name), product["id"]))
        return list(dict.fromkeys(product_id for _, product_id in sorted(matches)))

    def complete(self, messages, tools):
        text = next(item["content"] for item in reversed(messages) if item["role"] == "user")
        last = messages[-1]
        if last["role"] == "tool":
            if last.get("tool_call_id") == "demo_recommend" and "对比" in text:
                result = json.loads(last["content"])
                ids = [p["id"] for p in result.get("recommendations", [])][:2]
                if len(ids) == 2:
                    return call("compare", {"product_ids": ids})
            return answer("已完成演示查询。")
        ids = self._product_ids(text)
        if "退款" in text:
            order = re.search(r"O\d{2}(?!\d)", text.upper())
            if order and "申请" in text:
                return call("request_refund", {"order_id": order.group()})
            return answer("请先查看模拟订单，再点击对应订单的「申请模拟退款」。")
        if "订单" in text:
            return call("list_orders", {})
        if "对比" in text and len(ids) >= 2:
            return call("compare", {"product_ids": ids})
        if ids and ("详情" in text or "库存" in text):
            return call("product_detail", {"product_id": ids[0]})
        topics = []
        if "保修" in text:
            topics.append("warranty_duration")
        if "激活" in text:
            topics.append("activation_return")
        if "退货" in text and "条件" in text:
            topics.append("return_conditions")
        if "退货" in text and ("几天" in text or "期限" in text and "保修" not in text):
            topics.append("return_window")
        if "运费" in text:
            topics.append("return_shipping_fee")
        if topics:
            return call("policy", {"question": text, "topics": topics})
        categories = {"手机": "phone", "笔记本": "laptop", "平板": "tablet", "耳机": "headphones"}
        category = next((value for name, value in categories.items() if name in text), None)
        if category and any(word in text for word in ("推荐", "挑", "选", "找", "搜索")):
            amount = re.search(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*(万?)元", text)
            args = {"category": category}
            if amount:
                raw, unit = amount.groups()
                valid = re.fullmatch(r"\+?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", raw)
                value = Decimal(raw.replace(",", "")) * (10000 if unit else 1)
                if valid and value > 0 and value == value.to_integral_value() and (unit or "." not in raw):
                    value = int(value)
                else:
                    # 保留非法原始输入，让统一参数校验明确拒绝，不能回退到画像预算。
                    value = amount.group()
                args["budget" if "预算" in text else "requested_limit"] = value
            return call("recommend", args)
        return answer("离线演示只支持预设场景。可试「找1500元以内的手机」、"
                      "「手机激活后还能无理由退货吗？」或「查看我的订单」。")


class OfflineEmbeddings:
    def embed(self, texts):
        raise EmbeddingError("离线演示使用 BM25，不连接 Ollama。")


def make_demo_runtime(*, offline=True):
    if not offline:
        # 隔离日期与写入状态，不影响普通模式的持久化数据。
        return Runtime(today=DEMO_DATE)
    return Runtime(
        model_factory=ScriptedDemoModel,
        retriever_factory=lambda: HybridRetriever(
            build_knowledge_documents(load_products()), OfflineEmbeddings()
        ),
        today=DEMO_DATE,
    )
