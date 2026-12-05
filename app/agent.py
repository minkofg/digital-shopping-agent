"""统一对话编排：模型选择工具，Python校验、执行并呈现业务结果。"""

from copy import deepcopy
import json
from time import perf_counter
from threading import RLock

from app.core.dialogue import recommendation_turn
from app.core.policy_answer import answer_policy
from app.core.refund import cancel_refund, confirm_refund, request_refund
from app.core.state import SessionState
from app.llm.chat import ModelError
from app.tools.business import get_detail
from app.tools.comparison import compare_products
from app.tools.orders import get_order, get_user, list_orders
from app.tools.registry import tool_schemas, validate_action


SYSTEM_PROMPT = """你是模拟商店的数码导购与售后Agent。业务问题必须使用工具，不能凭记忆回答。
推荐缺信息时使用recommend让程序追问；用户补充预算后仍使用recommend继续。
用户只要求查询上限时填写requested_limit；明确更新顾客预算时填写budget。
budget和requested_limit只填写用户本轮提供的金额，或本轮明确要求沿用的金额。
用户只说换品类（例如“换成笔记本电脑吧”）时，只传新的category，不从历史消息、工具结果或旧品类偏好抄入任何价格字段。由程序读取新品类偏好，缺预算时追问。
先获取商品编号再查询详情或对比，不要编造编号。可根据工具结果继续调用工具。
政策问题逐项识别topics，包括未知细则，不能拿保修期限回答屏幕损坏是否免费维修。
订单身份由系统提供，不传user_id。退款只能request_refund，确认必须由用户通过独立入口完成。
工具返回缺信息或需要确认时停止调用并等待用户。工具失败不能声称操作成功。
库存缓存不等于实时库存；未知不能当作有货。只根据实际返回的预算范围与商品回答。"""


def render_result(result):
    if result.get("reply"):
        return result["reply"]
    if "recommendations" in result:
        prefix = f"按{result['actual_max_price']}元以内查询："
        rows = result["recommendations"]
    elif "products" in result:
        prefix, rows = "商品对比：", result["products"]
    elif "orders" in result:
        return "\n".join(f"订单{o['id']}：{o['amount']}元，状态{o['status']}" for o in result["orders"]) or "没有找到你的订单。"
    elif "order" in result:
        order = result["order"]
        return f"订单{order['id']}：{order['amount']}元，状态{order['status']}"
    elif "product" in result:
        prefix, rows = "商品详情：", [result["product"]]
    else:
        return "暂时无法完成这个请求。"
    if not rows:
        return prefix + "没有符合条件的商品。"
    lines = [prefix]
    for row in rows:
        quantity = row["stock"]
        stock = "库存未知" if quantity is None else f"库存{quantity}台"
        lines.append(f"{row['name']}（{row['id']}）：{row['price']}元，{stock}。")
        if row.get("stock_warning"):
            lines.append(row["stock_warning"])
        if "specs" in row:
            lines.extend(f"{key}：{value if value is not None else '未知'}" for key, value in row["specs"].items())
    lines.extend(result.get("notes", []))
    return "\n".join(lines)


class ShoppingAgent:
    def __init__(self, *, user_id, users, products, orders, model, retriever,
                 inventory, today=None, order_lock=None):
        user = get_user(users, user_id)
        if user is None:
            raise ValueError("用户不存在")
        self.user_id, self.products, self.orders = user_id, products, orders
        self.model, self.retriever, self.inventory = model, retriever, inventory
        self.today = today
        self.order_lock = order_lock if order_lock is not None else RLock()
        self.state = SessionState()
        self.profile = user["preferences"]
        self.reset()

    def reset(self):
        self.state.reset()
        self.state.facts.set("profile", self.profile, "profile")
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    def execute(self, name, arguments):
        validate_action(name, arguments)
        if name == "recommend":
            return recommendation_turn(self.state, self.products, **arguments, inventory=self.inventory)
        if name == "compare":
            return compare_products(self.products, arguments["product_ids"], inventory=self.inventory)
        if name == "policy":
            return answer_policy(arguments["question"], self.retriever, topics=arguments["topics"])
        if name == "list_orders":
            with self.order_lock:
                return {"kind": "answer", "orders": list_orders(self.orders, self.user_id)}
        if name == "order_detail":
            with self.order_lock:
                order = get_order(self.orders, self.user_id, arguments["order_id"])
            return {"kind": "answer", "order": order} if order else {"kind": "blocked", "reply": "未找到你的这笔订单。"}
        if name == "request_refund":
            with self.order_lock:
                return request_refund(self.state, self.orders, self.user_id, arguments["order_id"], today=self.today)
        product = get_detail(self.products, arguments["product_id"])
        if product is None:
            return {"kind": "blocked", "reply": "未找到这件商品。"}
        observation = self.inventory.query(product["id"])
        return {"kind": "answer", "product": {
            **deepcopy(product), "stock": observation["quantity"],
            "stock_source": observation["source"], "stock_warning": observation["warning"],
            "stock_observed_at": observation["observed_at"],
        }}

    def confirm(self, confirmation_id):
        with self.order_lock:
            return self._record_user_action(confirm_refund(
                self.state, self.orders, self.user_id, confirmation_id, today=self.today
            ), "确认退款")

    def cancel(self, confirmation_id):
        return self._record_user_action(cancel_refund(
            self.state, self.user_id, confirmation_id
        ), "取消退款")

    def _record_user_action(self, result, label):
        self.messages.extend([{"role": "user", "content": label},
                              {"role": "assistant", "content": result["reply"]}])
        return result

    def chat(self, text, *, max_rounds=4, on_event=None, raise_model_errors=False):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("问题不能为空")
        emit = on_event or (lambda event_type, **payload: None)
        self.messages.append({"role": "user", "content": text.strip()})
        actions = []
        notice = ""
        for round_index in range(max_rounds):
            emit("status", stage="thinking", round=round_index + 1, message="正在理解需求与选择工具…")
            try:
                message = self.model.complete(deepcopy(self.messages), tool_schemas())
            except ModelError as error:
                if raise_model_errors:
                    raise
                notice = str(error)
                break
            calls = message.get("tool_calls") or []
            if not calls:
                # 业务事实只能来自已校验的工具返回，模型未调用工具时的文本不作为事实依据。
                break
            self.messages.append(message)
            stop = False
            for call in calls:
                if stop:
                    # 按对话协议为每个 tool_call 补齐对应的 tool 消息，即便该次调用未执行。
                    self.messages.append({"role": "tool", "tool_call_id": call["id"],
                                          "content": json.dumps({"kind": "skipped",
                                                                 "reason": "waiting_for_user"})})
                    continue
                started = perf_counter()
                name = call["function"]["name"]
                arguments = None
                emit("tool_start", name=name)
                try:
                    arguments = json.loads(call["function"]["arguments"])
                    result = self.execute(name, arguments)
                except (ValueError, TypeError) as error:
                    result = {"kind": "error", "reply": f"工具参数有误：{error}"}
                action = {"name": name, "arguments": arguments, "result": result,
                          "duration_ms": round((perf_counter() - started) * 1000, 3)}
                actions.append(action)
                emit("tool_result", **action)
                self.messages.append({"role": "tool", "tool_call_id": call["id"],
                                      "content": json.dumps(result, ensure_ascii=False)})
                stop = result.get("kind") in {"ask", "confirmation_required"}
            if stop:
                break
        else:
            notice = "已达到本轮工具调用轮数上限，请确认已有结果后继续。"
        # 政策、库存和操作结果直接由已核验的工具数据呈现，避免改写丢失限定条件。
        reply = "\n\n".join(render_result(action["result"]) for action in actions)
        if notice:
            reply = "\n".join(filter(None, (reply, notice)))
        if not reply:
            reply = ("本轮未能核验结果。你可以提供商品或订单编号，"
                     "或使用「挑选商品」「政策与售后」「我的订单」重新查询。")
        self.messages.append({"role": "assistant", "content": reply})
        return {"reply": reply, "actions": actions,
                "confirmation_id": (self.state.pending_refund.confirmation_id
                                    if self.state.pending_refund else None)}
