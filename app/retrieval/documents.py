"""构造带稳定编号、类型与来源的检索资料，动态价格库存由业务工具查询。"""

from app.tools.business import load_products
from app.tools.policies import load_policies, policy_text


def build_knowledge_documents(products=None, policies=None):
    products = load_products() if products is None else products
    policies = load_policies() if policies is None else policies
    documents = []
    for product in products:
        specs = "；".join(
            f"{key}：{value if value is not None else '未知'}"
            for key, value in product.get("specs", {}).items()
        )
        documents.append({
            "id": f"product:{product['id']}", "kind": "product", "title": product["name"],
            "text": (f"商品编号：{product['id']}；名称：{product['name']}；"
                     f"品类：{product['category']}。"
                     f"商品参数：{specs if specs else '资料未提供'}。"
                     "价格和当前库存须调用商品及库存工具查询。"),
            "source": {"path": "data/products.json", "record_id": product["id"]},
            "category": product["category"],
        })
    for policy in policies:
        documents.append({
            "id": f"policy:{policy['id']}", "kind": "policy", "title": policy["title"],
            "text": policy_text(policy),
            "source": {"path": "data/policies.json", "record_id": policy["id"]},
        })
    return documents
