"""预算上限计算，以及预算来源的记录与检查。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class BudgetFact:
    """一条预算事实，金额为正整数，来源品类随记录保留。"""

    max_price: int
    category: str
    source: str
    source_category: str


def choose_search_limit(requested_limit, budget):
    """根据请求上限与可选预算计算最终价格上限，输入均为正整数。"""
    if budget is None:
        return requested_limit
    if requested_limit > budget:
        return budget
    return requested_limit


def resolve_budget(category, explicit_limit, preferences):
    """优先使用本轮明确预算，其次使用本品类偏好，缺失时返回 None。"""
    if explicit_limit is not None:
        return BudgetFact(explicit_limit, category, "user", category)
    preference = preferences.get(category)
    if preference is None:
        return None
    return BudgetFact(
        preference["max_price"], category, "profile", category
    )


def diagnose_budget_source(budget, target_category):
    """检查已有预算事实，返回可追踪的原因，正常时返回 None。"""
    if budget.source_category != target_category:
        return {
            "code": "cross_category_budget",
            "source_category": budget.source_category,
            "target_category": target_category,
            "source": budget.source,
        }
    if budget.category != target_category:
        return {
            "code": "budget_target_mismatch",
            "target_category": target_category,
            "recorded_category": budget.category,
        }
    return None
