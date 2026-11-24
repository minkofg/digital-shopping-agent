from app.core.budget import (
    BudgetFact,
    choose_search_limit,
    diagnose_budget_source,
    resolve_budget,
)
from app.tools.business import load_products, search


def test_explicit_budget_overrides_profile():
    budget = resolve_budget("phone", 1500, {"phone": {"max_price": 4000}})
    assert budget.max_price == 1500
    assert budget.source == "user"
    assert diagnose_budget_source(budget, "phone") is None


def test_phone_does_not_inherit_laptop_budget():
    preferences = {"laptop": {"max_price": 8000}}
    assert resolve_budget("phone", None, preferences) is None
    assert preferences == {"laptop": {"max_price": 8000}}


def test_same_category_profile_retains_source():
    budget = resolve_budget("phone", None, {"phone": {"max_price": 3000}})
    assert budget == BudgetFact(3000, "phone", "profile", "phone")


def test_diagnosis_identifies_wrong_source_category():
    wrong_budget = BudgetFact(8000, "phone", "profile", "laptop")
    assert diagnose_budget_source(wrong_budget, "phone") == {
        "code": "cross_category_budget",
        "source_category": "laptop",
        "target_category": "phone",
        "source": "profile",
    }


def test_diagnosis_rejects_budget_for_another_target():
    budget = BudgetFact(3000, "laptop", "profile", "phone")
    assert diagnose_budget_source(budget, "phone")["code"] == "budget_target_mismatch"


def test_search_limit_never_expands_a_lower_request():
    assert choose_search_limit(1000, 1500) == 1000
    assert choose_search_limit(1500, 1500) == 1500
    assert choose_search_limit(3000, None) == 3000


def test_budget_rule_limits_actual_product_search():
    limit = choose_search_limit(3000, 1500)
    result = search(load_products(), "phone", limit)
    assert [product["id"] for product in result] == ["P02"]
