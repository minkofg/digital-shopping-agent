import pytest

from app.core.budget import BudgetFact
from app.core.state import SessionState


def make_recommendation_state():
    state = SessionState()
    state.facts.set("profile", {"brand": "OPPO"}, "profile")
    state.set_budget(BudgetFact(3000, "phone", "user", "phone"))
    state.facts.set("candidates", ["P01", "P02"], "tool:search", ["budget"])
    state.facts.set("stock", {"P01": 5, "P02": 0}, "tool:stock", ["candidates"])
    state.facts.set(
        "recommendations", ["P01", "P02"], "planner", ["candidates", "stock"]
    )
    return state


def test_budget_change_invalidates_only_affected_facts():
    state = make_recommendation_state()
    invalidated = state.set_budget(BudgetFact(1500, "phone", "user", "phone"))
    assert set(invalidated) == {"candidates", "stock", "recommendations"}
    assert state.facts.get("profile").value == {"brand": "OPPO"}
    assert state.facts.get("budget").value.max_price == 1500
    assert state.facts.get("recommendations") is None
    assert state.facts.snapshot()["stock"].invalid_reason == "上游事实已更新：budget"


def test_identical_budget_keeps_existing_results():
    state = make_recommendation_state()
    assert state.set_budget(BudgetFact(3000, "phone", "user", "phone")) == []
    assert state.facts.get("recommendations").value == ["P01", "P02"]


def test_upstream_facts_are_ordered_and_not_duplicated():
    state = make_recommendation_state()
    assert state.facts.upstream("recommendations") == ["candidates", "stock", "budget"]


def test_missing_dependency_does_not_write_partial_fact():
    state = SessionState()
    with pytest.raises(ValueError, match="依赖尚未满足"):
        state.facts.set("candidates", ["P01"], "tool:search", ["budget"])
    assert state.facts.snapshot() == {}


def test_cycle_is_rejected_before_existing_state_changes():
    state = make_recommendation_state()
    original = state.facts.snapshot()
    with pytest.raises(ValueError, match="不能形成循环"):
        state.facts.set("budget", 1500, "user", ["recommendations"])
    assert state.facts.snapshot() == original


def test_invalid_dependency_requires_upstream_recomputation():
    state = make_recommendation_state()
    state.set_budget(BudgetFact(1500, "phone", "user", "phone"))
    with pytest.raises(ValueError, match="依赖尚未满足"):
        state.facts.set("recommendations", ["P02"], "planner", ["candidates"])
    state.facts.set("candidates", ["P02"], "tool:search", ["budget"])
    state.facts.set("stock", {"P02": 0}, "tool:stock", ["candidates"])
    state.facts.set("recommendations", ["P02"], "planner", ["stock"])
    assert state.facts.get("recommendations").value == ["P02"]


def test_checkpoint_and_input_values_are_independent_snapshots():
    state = SessionState()
    profile = {"brand": "OPPO"}
    state.facts.set("profile", profile, "profile")
    profile["brand"] = "changed"
    saved = state.checkpoint("profile_loaded")
    saved.facts["profile"].value["brand"] = "changed"
    assert state.facts.get("profile").value["brand"] == "OPPO"
    assert state.checkpoints[0].facts["profile"].value["brand"] == "OPPO"


def test_sessions_and_reset_are_isolated():
    first = make_recommendation_state()
    second = make_recommendation_state()
    first.checkpoint("candidates_ready")
    first.reset()
    assert first.facts.snapshot() == {}
    assert first.checkpoints == []
    assert second.facts.get("recommendations").value == ["P01", "P02"]
