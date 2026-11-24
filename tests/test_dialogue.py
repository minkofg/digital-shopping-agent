import pytest

from app.core.dialogue import recommendation_turn
from app.core.state import SessionState
from app.tools.business import load_products


def test_budget_answer_continues_pending_category():
    state = SessionState()
    products = load_products()
    first = recommendation_turn(state, products, category="phone")
    assert first["missing"] == "budget"
    assert state.facts.get("candidates") is None
    second = recommendation_turn(state, products, budget=1500)
    assert second["actual_max_price"] == 1500
    assert [p["id"] for p in second["recommendations"]] == ["P02"]


def test_category_answer_keeps_budget_already_given():
    state = SessionState()
    products = load_products()
    assert recommendation_turn(state, products, budget=3000)["missing"] == "category"
    result = recommendation_turn(state, products, category="phone")
    assert result["actual_max_price"] == 3000
    assert len(result["recommendations"]) == 2


def test_category_switch_asks_instead_of_reusing_phone_budget():
    state = SessionState()
    products = load_products()
    recommendation_turn(state, products, category="phone", budget=1500)
    result = recommendation_turn(state, products, category="laptop")
    assert result["missing"] == "budget"
    assert state.facts.get("budget") is None
    assert state.facts.get("recommendations") is None
    result = recommendation_turn(state, products, budget=8000)
    assert result["kind"] == "answer"
    assert state.facts.get("search_constraints").value["category"] == "laptop"
    assert [p["id"] for p in result["recommendations"]] == ["P06", "P07", "P08"]
    assert all(p["category"] == "laptop" and p["price"] <= 8000 for p in result["recommendations"])


def test_category_switch_uses_category_specific_profile():
    state = SessionState()
    state.facts.set("profile", {"phone": {"max_price": 1500},
                                "laptop": {"max_price": 8000}}, "profile")
    products = load_products()
    recommendation_turn(state, products, category="phone")
    result = recommendation_turn(state, products, category="laptop")
    assert result["actual_max_price"] == 8000
    assert state.facts.get("budget").value.source_category == "laptop"


def test_budget_raise_and_lower_refresh_results_and_repeat_reuses():
    state = SessionState()
    products = load_products()
    recommendation_turn(state, products, category="phone", budget=1500)
    result = recommendation_turn(state, products, budget=3000)
    assert len(result["recommendations"]) == 2
    assert result["actual_max_price"] == 3000
    assert recommendation_turn(state, products, budget=1000)["recommendations"] == []
    result = recommendation_turn(state, products)
    assert [s["status"] for s in result["steps"][1:]] == ["reused"] * 3


def test_requested_search_range_still_cannot_exceed_budget():
    state = SessionState()
    result = recommendation_turn(state, load_products(), category="phone",
                                 budget=1500, requested_limit=3000)
    assert result["actual_max_price"] == 1500


def test_reset_and_other_session_do_not_inherit_pending_task():
    state = SessionState()
    products = load_products()
    recommendation_turn(state, products, category="phone")
    assert recommendation_turn(SessionState(), products, budget=1500)["missing"] == "category"
    state.reset()
    assert recommendation_turn(state, products, budget=1500)["missing"] == "category"


def test_invalid_budget_does_not_change_pending_task():
    state = SessionState()
    products = load_products()
    recommendation_turn(state, products, category="phone")
    for value in (0, -1, True, "1500"):
        with pytest.raises(ValueError):
            recommendation_turn(state, products, budget=value)
    assert state.recommendation_task.category == "phone"
    assert state.recommendation_task.budget is None


def test_search_limit_without_saved_budget_is_temporary_and_category_scoped():
    state = SessionState()
    products = load_products()
    assert recommendation_turn(state, products, requested_limit=4500)["missing"] == "category"
    result = recommendation_turn(state, products, category="laptop")
    assert result["kind"] == "answer"
    assert result["actual_max_price"] == 4500
    assert [p["id"] for p in result["recommendations"]] == ["P06"]
    assert state.facts.get("budget") is None
    assert recommendation_turn(state, products, category="laptop")["missing"] == "budget"
    result = recommendation_turn(state, products, category="laptop", requested_limit=8000)
    assert result["actual_max_price"] == 8000


def test_temporary_search_limit_does_not_override_stored_budget():
    state = SessionState()
    products = load_products()
    state.facts.set("profile", {"phone": {"max_price": 3000}}, "profile")
    assert recommendation_turn(state, products, category="phone", requested_limit=5000)["actual_max_price"] == 3000
    assert recommendation_turn(state, products, category="phone", requested_limit=1500)["actual_max_price"] == 1500
    assert recommendation_turn(state, products, category="phone")["actual_max_price"] == 3000
