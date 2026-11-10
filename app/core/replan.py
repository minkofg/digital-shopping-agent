"""修正预算来源，并沿已有依赖重新执行推荐。"""

from app.core.budget import diagnose_budget_source, resolve_budget
from app.core.planner import recommend


def replan_recommendation(
    state, products, category, requested_limit, explicit_limit=None, *, inventory=None,
    allow_requested_limit=False,
):
    """本轮明确预算优先；错误来源只能由同品类偏好或用户输入替换。"""
    old_budget = state.facts.get("budget")
    issue = (
        diagnose_budget_source(old_budget.value, category)
        if old_budget is not None else None
    )
    upstream = state.facts.upstream("recommendations")
    profile = state.facts.get("profile")
    preferences = profile.value if profile is not None else {}

    if explicit_limit is not None or old_budget is None or issue is not None:
        replacement = resolve_budget(category, explicit_limit, preferences)
    else:
        replacement = old_budget.value

    invalidated = []
    if issue is not None:
        state.checkpoint("before_budget_repair")
        invalidated = state.facts.invalidate("budget", issue["code"])
    if replacement is not None:
        invalidated.extend(state.set_budget(replacement))

    result = recommend(state, products, category, requested_limit,
                       inventory=inventory, allow_requested_limit=allow_requested_limit)
    result["repair"] = {
        "root_cause": issue,
        "root_fact": "budget" if issue is not None else None,
        "upstream": upstream,
        "invalidated": list(dict.fromkeys(invalidated)),
        "budget_source": replacement.source if replacement is not None else None,
    }
    return result
