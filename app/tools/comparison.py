"""基于已有商品资料和库存接口进行结构化对比。"""

from copy import deepcopy

from app.tools.business import get_detail
from app.tools.inventory import InventoryService


def compare_products(products, product_ids, *, inventory=None):
    ids = list(dict.fromkeys(product_ids))
    if not 2 <= len(ids) <= 4:
        return {"kind": "ask", "code": "comparison_count",
                "reply": "请选择2至4款不同的商品进行对比。"}
    found = [get_detail(products, product_id) for product_id in ids]
    missing = [product_id for product_id, product in zip(ids, found) if product is None]
    if missing:
        return {"kind": "incomplete", "code": "product_not_found", "missing_ids": missing,
                "reply": "部分商品不存在，请重新选择。"}
    if len({product["category"] for product in found}) != 1:
        return {"kind": "ask", "code": "category_mismatch",
                "reply": "请选择同一品类的商品进行对比。"}

    service = inventory if inventory is not None else InventoryService(
        lambda product_id: get_detail(products, product_id)["stock"]
    )
    fields = sorted({key for product in found for key in product.get("specs", {})})
    rows = []
    for product in found:
        observation = service.query(product["id"])
        rows.append({
            "id": product["id"], "name": product["name"], "price": product["price"],
            "specs": {key: deepcopy(product.get("specs", {}).get(key)) for key in fields},
            "stock": observation["quantity"], "stock_source": observation["source"],
            "stock_observed_at": observation["observed_at"],
            "stock_warning": observation["warning"],
            "source": {"path": "data/products.json", "record_id": product["id"]},
        })
    lowest = min(row["price"] for row in rows)
    return {"kind": "answer", "products": rows, "spec_fields": fields,
            "lowest_price_ids": [row["id"] for row in rows if row["price"] == lowest],
            "price_difference": max(row["price"] for row in rows) - lowest,
            "degraded": any(row["stock_source"] != "live" for row in rows),
            "notes": ["参数未提供时显示未知；价格最低不代表性能最好。"]}
