"""接收已识别的推荐槽位，保存任务并衔接追问后的执行。"""

from app.core.budget import diagnose_budget_source, resolve_budget
from app.core.replan import replan_recommendation
from app.core.state import RecommendationTask


def recommendation_turn(
    state, products, *, category=None, budget=None, requested_limit=None, inventory=None
):
    """参数由调用方提取；None 表示本轮没有补充该信息。"""
    for name, value in (("budget", budget), ("requested_limit", requested_limit)):
        if value is not None and (type(value) is not int or value <= 0):
            raise ValueError(f"{name} 必须是正整数")

    task = state.recommendation_task
    if task is None or (category is not None and category != task.category):
        # 从缺品类的追问继续时保留已提供的预算；真正换品类时清空。
        if task is None or task.category is not None:
            task = RecommendationTask()
        state.recommendation_task = task
    if category is not None:
        previous = state.facts.get("budget")
        if previous is not None and diagnose_budget_source(previous.value, category):
            state.facts.invalidate("budget", "用户切换了商品品类")
        task.category = category
    if budget is not None:
        task.budget = budget
        # 新预算也更新默认搜索范围，避免提高预算后仍被旧请求上限限制。
        task.requested_limit = budget
    if requested_limit is not None:
        task.requested_limit = requested_limit

    if task.category is None:
        return {"kind": "ask", "missing": "category", "reply": "你想找哪类数码商品？",
                "recommendations": [], "steps": []}

    current = state.facts.get("budget")
    profile = state.facts.get("profile")
    resolved = resolve_budget(task.category, task.budget, profile.value if profile else {})
    if resolved is None and current is not None:
        if diagnose_budget_source(current.value, task.category) is None:
            resolved = current.value
    if resolved is None and task.requested_limit is None:
        return {"kind": "ask", "missing": "budget", "reply": "你的预算上限是多少元？",
                "recommendations": [], "steps": []}

    limit = task.requested_limit if task.requested_limit is not None else resolved.max_price
    result = replan_recommendation(
        state, products, task.category, limit, task.budget,
        inventory=inventory, allow_requested_limit=resolved is None,
    )
    if result["kind"] == "answer":
        # 追问品类期间保留本轮价格上限，但不将单次查询上限写入长期预算偏好。
        task.requested_limit = None
    return result
