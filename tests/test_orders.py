from copy import deepcopy
from datetime import date

import pytest

from app.tools.orders import (
    check_refund_eligibility, get_order, get_user, list_orders, load_orders, load_users,
)


TODAY = date(2026, 11, 17)


def test_data_loading_is_independent_of_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    users, orders = load_users(), load_orders()
    assert {o["user_id"] for o in orders} <= {u["id"] for u in users}
    assert get_user(users, "U01")["preferences"]["phone"]["max_price"] == 3000
    assert get_user(users, "unknown") is None


def test_order_queries_only_return_current_users_copies():
    orders = load_orders()
    assert [o["id"] for o in list_orders(orders, "U01")] == ["O01", "O02"]
    assert get_order(orders, "U01", "O03") is None
    assert get_order(orders, "U01", "missing") is None
    found = get_order(orders, "U01", "O01")
    found["amount"] = 0
    assert get_order(orders, "U01", "O01")["amount"] == 2999


def test_eligible_check_does_not_refund_or_mutate_orders():
    orders = load_orders()
    before = deepcopy(orders)
    result = check_refund_eligibility(orders, "U01", "O01", today=TODAY)
    assert result["eligible"] is True
    assert result["amount"] == 2999
    assert result["policy_id"] == "mock-return-v1"
    assert orders == before


@pytest.mark.parametrize("order_id", ["O03", "missing"])
def test_unauthorized_and_missing_orders_have_identical_response(order_id):
    result = check_refund_eligibility(load_orders(), "U01", order_id, today=TODAY)
    assert result == {"eligible": False, "policy_id": "mock-return-v1",
                      "code": "order_not_found", "reply": "未找到你的这笔订单。"}


@pytest.mark.parametrize("changes,code", [
    ({"activated": True}, "activation_not_eligible"),
    ({"activated": None}, "activation_not_eligible"),
    ({"intact": False}, "condition_not_eligible"),
    ({"accessories_complete": False}, "condition_not_eligible"),
    ({"resalable": False}, "condition_not_eligible"),
    ({"status": "refund_requested"}, "status_not_eligible"),
    ({"status": "refunded"}, "status_not_eligible"),
    ({"delivered_on": "2026-11-09"}, "return_window_expired"),
    ({"delivered_on": "2026-11-18"}, "delivery_date_unavailable"),
    ({"delivered_on": "bad-date"}, "delivery_date_unavailable"),
])
def test_ineligible_orders_are_blocked(changes, code):
    orders = load_orders()
    orders[0].update(changes)
    result = check_refund_eligibility(orders, "U01", "O01", today=TODAY)
    assert result["eligible"] is False
    assert result["code"] == code


@pytest.mark.parametrize("delivered_on", ["2026-11-10", "2026-11-17"])
def test_seven_day_and_same_day_boundaries_are_eligible(delivered_on):
    orders = load_orders()
    orders[0]["delivered_on"] = delivered_on
    assert check_refund_eligibility(orders, "U01", "O01", today=TODAY)["eligible"]
