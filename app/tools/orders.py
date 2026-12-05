"""模拟用户、订单查询及无理由退货资格；不会执行退款。"""

import json
from copy import deepcopy
from datetime import date
from pathlib import Path
from math import isfinite

from app.tools.policies import load_policies


DATA_DIR = Path(__file__).resolve().parents[2] / "data"
REFUND_POLICY = next(policy for policy in load_policies() if policy["kind"] == "return")


def load_users(path=None):
    with Path(path or DATA_DIR / "users.json").open(encoding="utf-8") as file:
        return json.load(file)


def load_orders(path=None):
    with Path(path or DATA_DIR / "orders.json").open(encoding="utf-8") as file:
        return json.load(file)


def get_user(users, user_id):
    return next((deepcopy(user) for user in users if user["id"] == user_id), None)


def list_orders(orders, user_id):
    """user_id 来自应用会话身份，不应由模型指定。"""
    return [deepcopy(order) for order in orders if order["user_id"] == user_id]


def get_order(orders, user_id, order_id):
    """不存在和不属于当前用户都返回 None，不泄露他人订单内容。"""
    return next((deepcopy(order) for order in orders
                 if order["id"] == order_id and order["user_id"] == user_id), None)


def check_refund_eligibility(orders, user_id, order_id, *, today=None):
    """按模拟商店规则检查，不涵盖质量问题等其他售后类型。

    按签收后的自然日差计算，0 至 7 天允许；today 可注入以固定测试日期。
    """
    order = get_order(orders, user_id, order_id)
    result = {"eligible": False, "policy_id": REFUND_POLICY["id"]}
    if order is None:
        return {**result, "code": "order_not_found", "reply": "未找到你的这笔订单。"}
    amount = order.get("amount")
    try:
        valid_amount = type(amount) in (int, float) and amount > 0 and isfinite(amount)
    except OverflowError:
        valid_amount = False
    if not valid_amount:
        return {**result, "code": "invalid_amount", "reply": "订单金额有误，暂时无法申请退款。"}
    if order["status"] != "delivered":
        return {**result, "code": "status_not_eligible", "reply": "当前订单状态不支持此退货申请。"}
    try:
        delivered_on = date.fromisoformat(order["delivered_on"])
    except (KeyError, TypeError, ValueError):
        return {**result, "code": "delivery_date_unavailable", "reply": "签收日期缺失或有误，暂时无法核验。"}
    elapsed = ((today if today is not None else date.today()) - delivered_on).days
    if elapsed < 0:
        return {**result, "code": "delivery_date_unavailable", "reply": "签收日期有误，暂时无法核验。"}
    if elapsed > REFUND_POLICY["return_window_days"]:
        return {**result, "code": "return_window_expired",
                "reply": f"已超出模拟商店的{REFUND_POLICY['return_window_days']}天无理由退货期限。"}
    if order["category"] in REFUND_POLICY["activation_restricted_categories"]:
        if order.get("activated") is not False:
            return {**result, "code": "activation_not_eligible", "reply": "手机或平板须确认未激活，才能申请无理由退货。"}
    if not all(order.get(field) is True for field in REFUND_POLICY["required_conditions"]):
        return {**result, "code": "condition_not_eligible", "reply": "须确认商品完好、配件齐全且不影响二次销售。"}
    return {**result, "eligible": True, "code": "eligible",
            "order_id": order["id"], "amount": order["amount"],
            "reply": "符合模拟商店无理由退货条件，仍需用户确认后才能受理。"}
