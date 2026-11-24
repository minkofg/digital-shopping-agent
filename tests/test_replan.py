from app.core.budget import BudgetFact
from app.core.planner import recommend
from app.core.replan import replan_recommendation
from app.core.state import SessionState
from app.tools.business import load_products


def legacy_session():
    """构造跨品类错误来源的预算事实，用于验证重规划修正流程。"""
    state = SessionState()
    state.facts.set("profile", {
        "phone": {"max_price": 1500},
        "laptop": {"max_price": 8000},
    }, "profile")
    state.set_budget(BudgetFact(8000, "phone", "profile", "laptop"))
    state.facts.set("search_constraints", {
        "category": "phone", "max_price": 8000
    }, "legacy", ["budget"])
    state.facts.set("candidates", load_products(), "legacy", ["search_constraints"])
    state.facts.set("stock", {"P01": 5, "P02": 0}, "legacy", ["candidates"])
    state.facts.set("recommendations", load_products(), "legacy", ["candidates", "stock"])
    return state


def test_cross_category_root_is_repaired_and_only_dependents_recomputed():
    state = legacy_session()
    profile_before = state.facts.get("profile")
    result = replan_recommendation(state, load_products(), "phone", 8000)
    assert result["actual_max_price"] == 1500
    assert [p["id"] for p in result["recommendations"]] == ["P02"]
    assert result["repair"]["root_cause"]["code"] == "cross_category_budget"
    assert "budget" in result["repair"]["upstream"]
    assert set(result["repair"]["invalidated"]) == {
        "budget", "search_constraints", "candidates", "stock", "recommendations"
    }
    assert state.facts.get("profile") == profile_before
    assert [s["status"] for s in result["steps"][1:]] == ["executed"] * 3
    checkpoint = state.checkpoints[0]
    assert checkpoint.name == "before_budget_repair"
    assert checkpoint.facts["budget"].value.source_category == "laptop"
    assert len(checkpoint.facts["recommendations"].value) == len(load_products())


def test_missing_category_preference_invalidates_old_results_and_asks():
    state = legacy_session()
    state.facts.set("profile", {"laptop": {"max_price": 8000}}, "profile")
    result = replan_recommendation(state, load_products(), "phone", 8000)
    assert result["kind"] == "ask"
    assert state.facts.get("budget") is None
    assert state.facts.get("recommendations") is None
    assert state.facts.snapshot()["recommendations"].invalid_reason == "cross_category_budget"
    result = replan_recommendation(state, load_products(), "phone", 8000, 3000)
    assert result["kind"] == "answer"
    assert result["actual_max_price"] == 3000
    assert result["repair"]["budget_source"] == "user"


def test_explicit_budget_overrides_profile_without_changing_it():
    state = legacy_session()
    result = replan_recommendation(state, load_products(), "phone", 8000, 1000)
    assert result["actual_max_price"] == 1000
    assert result["recommendations"] == []
    assert state.facts.get("profile").value["phone"]["max_price"] == 1500


def test_valid_existing_user_budget_is_kept_and_results_reused():
    state = SessionState()
    state.facts.set("profile", {"phone": {"max_price": 1500}}, "profile")
    state.set_budget(BudgetFact(3000, "phone", "user", "phone"))
    products = load_products()
    recommend(state, products, "phone", 3000)
    result = replan_recommendation(state, products, "phone", 3000)
    assert result["actual_max_price"] == 3000
    assert result["repair"]["invalidated"] == []
    assert [s["status"] for s in result["steps"][1:]] == ["reused"] * 3


def test_lower_explicit_budget_recomputes_existing_recommendations():
    state = SessionState()
    state.set_budget(BudgetFact(3000, "phone", "user", "phone"))
    products = load_products()
    recommend(state, products, "phone", 3000)
    result = replan_recommendation(state, products, "phone", 3000, 1500)
    assert [p["id"] for p in result["recommendations"]] == ["P02"]
    assert set(result["repair"]["invalidated"]) == {
        "search_constraints", "candidates", "stock", "recommendations"
    }
