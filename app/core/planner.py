"""按预算和已有事实执行推荐步骤，并记录执行或复用结果。"""

from app.core.budget import choose_search_limit, diagnose_budget_source
from app.tools.business import get_detail, search
from app.tools.inventory import InventoryService


def recommend(state, products, category, requested_limit, *, inventory=None,
              allow_requested_limit=False):
    """返回推荐结果和本次步骤记录；缺预算时交回追问要求。"""
    budget_fact = state.facts.get("budget")
    if budget_fact is None and not allow_requested_limit:
        return {
            "kind": "ask",
            "reply": "请告诉我你的预算上限。",
            "recommendations": [],
            "steps": [],
        }

    budget = budget_fact.value if budget_fact is not None else None
    issue = diagnose_budget_source(budget, category) if budget is not None else None
    if issue is not None:
        return {
            "kind": "replan_required",
            "reason": issue,
            "recommendations": [],
            "steps": [{"name": "validate_budget", "status": "failed"}],
        }

    actual_limit = choose_search_limit(requested_limit, budget.max_price if budget is not None else None)
    state.facts.set("catalog", products, "tool:catalog")
    state.facts.set(
        "search_constraints",
        {"category": category, "max_price": actual_limit},
        "planner",
        ["budget"] if budget is not None else [],
    )
    steps = [{"name": "validate_budget", "status": "passed"}]

    candidates = state.facts.get("candidates")
    if candidates is None:
        found = search(products, category, actual_limit)
        state.facts.set(
            "candidates", found, "tool:search", ["search_constraints", "catalog"]
        )
        state.checkpoint("candidates_ready")
        candidates = state.facts.get("candidates")
        steps.append({"name": "search_products", "status": "executed"})
    else:
        steps.append({"name": "search_products", "status": "reused"})

    stock = state.facts.get("stock")
    # 外部库存服务每轮重新查询；默认模拟商品快照仍可按事实依赖复用。
    if stock is None or inventory is not None:
        service = inventory if inventory is not None else InventoryService(
            lambda product_id: get_detail(products, product_id)["stock"]
        )
        quantities = {}
        for product in candidates.value:
            quantities[product["id"]] = service.query(product["id"])
        state.facts.set("stock", quantities, "tool:stock", ["candidates"])
        stock = state.facts.get("stock")
        degraded = any(item["source"] != "live" for item in quantities.values())
        steps.append({"name": "check_stock",
                      "status": "degraded" if degraded else "executed",
                      "observations": quantities})
    else:
        steps.append({"name": "check_stock", "status": "reused",
                      "observations": stock.value})

    recommendations = state.facts.get("recommendations")
    if recommendations is None:
        enriched = [
            {**product,
             "stock": stock.value[product["id"]]["quantity"],
             "stock_source": stock.value[product["id"]]["source"],
             "stock_observed_at": stock.value[product["id"]]["observed_at"],
             "stock_warning": stock.value[product["id"]]["warning"]}
            for product in candidates.value
        ]
        ranked = sorted(
            enriched,
            key=lambda product: (
                1 if product["stock"] is None else (2 if product["stock"] == 0 else 0),
                product["price"],
            ),
        )
        state.facts.set(
            "recommendations", ranked, "planner", ["candidates", "stock"]
        )
        state.checkpoint("recommendations_ready")
        recommendations = state.facts.get("recommendations")
        steps.append({"name": "rank_products", "status": "executed"})
    else:
        steps.append({"name": "rank_products", "status": "reused"})

    return {
        "kind": "answer",
        "actual_max_price": actual_limit,
        "recommendations": recommendations.value,
        "degraded": any(p["stock_source"] != "live" for p in recommendations.value),
        "steps": steps,
    }
