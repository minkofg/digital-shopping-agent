from copy import deepcopy
from datetime import date

import pytest

from app.core.dialogue import recommendation_turn
from app.core.refund import cancel_refund, confirm_refund, request_refund
from app.core.state import SessionState
from app.tools.business import load_products
from app.tools.orders import load_orders


TODAY = date(2026, 11, 17)


def apply(state, orders, order_id="O01"):
    return request_refund(state, orders, "U01", order_id, today=TODAY)


def test_request_does_not_mutate_order_and_confirmation_accepts_once():
    state, orders = SessionState(), load_orders()
    before = deepcopy(orders)
    pending = apply(state, orders)
    assert pending["kind"] == "confirmation_required"
    assert pending["amount"] == 2999
    assert orders == before
    result = confirm_refund(state, orders, "U01", pending["confirmation_id"], today=TODAY)
    assert result["kind"] == "accepted"
    assert orders[0]["status"] == "refund_requested"
    assert orders[0]["refund"]["amount"] == 2999
    assert orders[1:] == before[1:]
    assert confirm_refund(state, orders, "U01", pending["confirmation_id"], today=TODAY)["kind"] == "blocked"
    assert apply(SessionState(), orders)["code"] == "status_not_eligible"


def test_cancel_and_reset_clear_pending_without_changing_order():
    state, orders = SessionState(), load_orders()
    before = deepcopy(orders)
    pending = apply(state, orders)
    assert cancel_refund(state, "U01", pending["confirmation_id"])["kind"] == "cancelled"
    assert confirm_refund(state, orders, "U01", pending["confirmation_id"])["kind"] == "blocked"
    pending = apply(state, orders)
    state.reset()
    assert confirm_refund(state, orders, "U01", pending["confirmation_id"])["kind"] == "blocked"
    assert orders == before


@pytest.mark.parametrize("user_id,token", [("U02", None), ("U01", "old-token")])
def test_wrong_identity_or_token_cannot_confirm_or_cancel(user_id, token):
    state, orders = SessionState(), load_orders()
    pending = apply(state, orders)
    token = pending["confirmation_id"] if token is None else token
    assert confirm_refund(state, orders, user_id, token, today=TODAY)["kind"] == "blocked"
    assert cancel_refund(state, user_id, token)["kind"] == "blocked"
    assert state.pending_refund is not None
    assert orders[0]["status"] == "delivered"


@pytest.mark.parametrize("changes,day,code", [
    ({"activated": True}, TODAY, "activation_not_eligible"),
    ({"status": "refunded"}, TODAY, "status_not_eligible"),
    ({}, date(2026, 11, 23), "return_window_expired"),
    ({"amount": 1999}, TODAY, "order_changed"),
    ({"user_id": "U02"}, TODAY, "order_not_found"),
])
def test_confirmation_rechecks_current_order(changes, day, code):
    state, orders = SessionState(), load_orders()
    pending = apply(state, orders)
    orders[0].update(changes)
    before = deepcopy(orders)
    result = confirm_refund(state, orders, "U01", pending["confirmation_id"], today=day)
    assert result["code"] == code
    assert state.pending_refund is None
    assert orders == before


def test_new_request_replaces_old_token_and_blocked_request_clears_it():
    state, orders = SessionState(), load_orders()
    first, second = apply(state, orders), apply(state, orders)
    assert first["confirmation_id"] != second["confirmation_id"]
    assert confirm_refund(state, orders, "U01", first["confirmation_id"], today=TODAY)["kind"] == "blocked"
    assert state.pending_refund.confirmation_id == second["confirmation_id"]
    assert apply(state, orders, "O02")["kind"] == "blocked"
    assert state.pending_refund is None


def test_shopping_does_not_clear_pending_and_sessions_do_not_share_it():
    state, orders = SessionState(), load_orders()
    pending = apply(state, orders)
    recommendation_turn(state, load_products(), category="phone", budget=1500)
    assert confirm_refund(SessionState(), orders, "U01", pending["confirmation_id"], today=TODAY)["kind"] == "blocked"
    result = confirm_refund(state, orders, "U01", pending["confirmation_id"], today=TODAY)
    assert result["kind"] == "accepted"
    assert state.facts.get("budget").value.max_price == 1500
