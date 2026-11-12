"""模拟商店政策数据，供资格判断和知识资料共同使用。"""

import json
from pathlib import Path


POLICIES_PATH = Path(__file__).resolve().parents[2] / "data" / "policies.json"


def load_policies(path=None):
    with Path(path or POLICIES_PATH).open(encoding="utf-8") as file:
        return json.load(file)


def policy_passages(policy):
    """每段对应可核验的政策主题，检索正文与回答引用共同复用。"""
    if policy["kind"] == "return":
        categories = {"phone": "手机", "tablet": "平板"}
        restricted = "、".join(categories[c] for c in policy["activation_restricted_categories"])
        conditions = {"intact": "商品完好", "accessories_complete": "配件齐全",
                      "resalable": "不影响二次销售"}
        required = "、".join(conditions[c] for c in policy["required_conditions"])
        return {
            "return_window": (f"本模拟商店支持签收后{policy['return_window_days']}天内无理由退货，"
                              f"按签收后的自然日差0至{policy['return_window_days']}天计算。"),
            "return_conditions": f"须满足{required}。",
            "activation_return": f"激活后的{restricted}不支持无理由退货。",
            "return_procedure": "申请时核验订单归属和状态，用户确认后再次核验并模拟受理。",
            "return_scope": "本条不涵盖质量问题等其他售后类型。",
        }
    if policy["kind"] == "warranty":
        return {"warranty_duration": f"本模拟商店的手机整机保修{policy['whole_device_years']}年。",
                "warranty_scope": "其他细则未提供。"}
    if policy["kind"] == "clause" and isinstance(policy.get("passages"), dict):
        return dict(policy["passages"])
    raise ValueError(f"未支持的政策类型：{policy['kind']}")


def policy_text(policy):
    return "".join(policy_passages(policy).values())
