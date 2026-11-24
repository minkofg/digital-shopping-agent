from app.core.budget import BudgetFact
from app.core.planner import recommend
from app.core.state import SessionState
from app.tools.business import load_products


def session_with_budget(limit=3000):
    state = SessionState()
    state.facts.set("profile", {"brand": "OPPO"}, "profile")
    state.set_budget(BudgetFact(limit, "phone", "user", "phone"))
    return state


def test_recommendation_executes_dependent_steps_and_keeps_out_of_stock():
    state = session_with_budget()
    result = recommend(state, load_products(), "phone", 3000)
    assert [p["id"] for p in result["recommendations"]] == ["P01", "P02"]
    assert result["recommendations"][1]["stock"] == 0
    assert [step["status"] for step in result["steps"]] == [
        "passed", "executed", "executed", "executed"
    ]
    assert [cp.name for cp in state.checkpoints] == [
        "candidates_ready", "recommendations_ready"
    ]


def test_unchanged_request_reuses_results_without_new_checkpoints():
    state = session_with_budget()
    products = load_products()
    recommend(state, products, "phone", 3000)
    result = recommend(state, products, "phone", 3000)
    assert [step["status"] for step in result["steps"][1:]] == ["reused"] * 3
    assert len(state.checkpoints) == 2


def test_lower_budget_recomputes_downstream_and_preserves_profile():
    state = session_with_budget()
    products = load_products()
    recommend(state, products, "phone", 3000)
    state.set_budget(BudgetFact(1500, "phone", "user", "phone"))
    result = recommend(state, products, "phone", 3000)
    assert result["actual_max_price"] == 1500
    assert [p["id"] for p in result["recommendations"]] == ["P02"]
    assert state.facts.get("profile").value == {"brand": "OPPO"}
    assert [step["status"] for step in result["steps"][1:]] == ["executed"] * 3


def test_changed_request_and_catalog_refresh_derived_results():
    state = session_with_budget()
    products = load_products()
    recommend(state, products, "phone", 3000)
    assert recommend(state, products, "phone", 1000)["recommendations"] == []
    products[1]["stock"] = 10
    result = recommend(state, products, "phone", 3000)
    assert [p["id"] for p in result["recommendations"]] == ["P02", "P01"]
    assert result["recommendations"][0]["stock"] == 10


def test_missing_budget_requests_information_without_searching():
    state = SessionState()
    result = recommend(state, load_products(), "phone", 3000)
    assert result["kind"] == "ask"
    assert state.facts.get("candidates") is None


def test_wrong_budget_source_stops_before_product_search():
    state = SessionState()
    state.set_budget(BudgetFact(8000, "phone", "profile", "laptop"))
    result = recommend(state, load_products(), "phone", 8000)
    assert result["kind"] == "replan_required"
    assert result["reason"]["source_category"] == "laptop"
    assert state.facts.get("candidates") is None
