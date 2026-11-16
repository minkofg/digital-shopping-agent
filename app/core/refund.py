"""用户明确确认后，受理模拟订单退款申请。"""

from datetime import date
from uuid import uuid4

from app.core.state import PendingRefund
from app.tools.orders import check_refund_eligibility, get_order


def request_refund(state, orders, user_id, order_id, *, today=None):
    # 新申请取代旧申请，包括新申请未通过的情况。
    state.pending_refund = None
    eligibility = check_refund_eligibility(orders, user_id, order_id, today=today)
    if not eligibility["eligible"]:
        return {**eligibility, "kind": "blocked"}
    pending = PendingRefund(uuid4().hex, user_id, get_order(orders, user_id, order_id))
    state.pending_refund = pending
    return {
        "kind": "confirmation_required",
        "confirmation_id": pending.confirmation_id,
        "order_id": order_id,
        "amount": pending.order["amount"],
        "reply": f"是否确认申请订单 {order_id} 的模拟退款，金额 {pending.order['amount']} 元？",
    }


def _matching_pending(state, user_id, confirmation_id):
    pending = state.pending_refund
    if pending is None or pending.user_id != user_id:
        return None
    if pending.confirmation_id != confirmation_id:
        return None
    return pending


def confirm_refund(state, orders, user_id, confirmation_id, *, today=None):
    """只由用户确认入口调用；不得根据模型生成的确认文本自动执行。"""
    pending = _matching_pending(state, user_id, confirmation_id)
    if pending is None:
        return {"kind": "blocked", "code": "no_matching_confirmation",
                "reply": "没有匹配的待确认退款申请。"}
    eligibility = check_refund_eligibility(
        orders, user_id, pending.order["id"], today=today
    )
    if not eligibility["eligible"]:
        state.pending_refund = None
        return {**eligibility, "kind": "blocked"}
    current = get_order(orders, user_id, pending.order["id"])
    if current != pending.order:
        state.pending_refund = None
        return {"kind": "blocked", "code": "order_changed",
                "reply": "订单信息已变化，请重新申请并确认。"}

    order = next(o for o in orders
                 if o["id"] == current["id"] and o["user_id"] == user_id)
    order["status"] = "refund_requested"
    order["refund"] = {
        "request_id": pending.confirmation_id,
        "amount": current["amount"],
        "requested_on": (today if today is not None else date.today()).isoformat(),
    }
    state.pending_refund = None
    return {"kind": "accepted", "order_id": order["id"],
            "request_id": confirmation_id, "amount": current["amount"],
            "reply": "模拟退款申请已受理，订单状态已更新为退款申请中。"}


def cancel_refund(state, user_id, confirmation_id):
    if _matching_pending(state, user_id, confirmation_id) is None:
        return {"kind": "blocked", "code": "no_matching_confirmation",
                "reply": "没有匹配的待确认退款申请。"}
    state.pending_refund = None
    return {"kind": "cancelled", "reply": "已取消这笔退款申请。"}
