"""模型可见动作声明与执行前参数校验；身份和确认操作不由模型提供。"""


def string(**kwargs):
    return {"type": "string", **kwargs}


def string_list(**kwargs):
    return {"type": "array", "items": string(), **kwargs}


SPECS = {
    "recommend": ("推荐商品或继续补充预算后的任务。category仅在明确品类时填写。", {
        "category": string(enum=["phone", "tablet", "laptop", "headphones"]),
        "budget": {"type": "integer", "minimum": 1},
        "requested_limit": {"type": "integer", "minimum": 1},
    }, []),
    "compare": ("对比2至4款同品类商品，使用已查询到的商品编号。", {
        "product_ids": string_list(minItems=2, maxItems=4),
    }, ["product_ids"]),
    "product_detail": ("查询商品详情和当前库存。", {"product_id": string()}, ["product_id"]),
    "policy": ("检索政策并附引用。topics逐项列出用户问题，不能漏掉资料未覆盖主题。"
               "已支持warranty_duration/return_window/return_conditions/activation_return/return_procedure/"
               "laptop_warranty/accessory_warranty/exchange_policy/quality_inspection/price_protection/"
               "refund_timeline/delivery_inspection/trade_in/invoice_policy/service_procedure/data_backup_rule；"
               "其他主题用简短英文标记，例如return_shipping_fee或accidental_damage，返回资料不足。", {
        "question": string(), "topics": string_list(minItems=1, maxItems=10),
    }, ["question", "topics"]),
    "list_orders": ("查询当前用户的订单，身份由应用提供。", {}, []),
    "order_detail": ("查询当前用户指定订单。", {"order_id": string()}, ["order_id"]),
    "request_refund": ("核验指定订单并请求用户确认模拟退款，不执行确认或退款。", {
        "order_id": string(),
    }, ["order_id"]),
}


def tool_schemas():
    return [{"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": required, "additionalProperties": False},
    }} for name, (description, properties, required) in SPECS.items()]


def validate_action(name, arguments):
    if name not in SPECS:
        raise ValueError("未开放的动作")
    _, properties, required = SPECS[name]
    if not isinstance(arguments, dict) or set(arguments) - set(properties):
        raise ValueError("动作参数必须是对象，且不能包含未声明字段")
    if set(required) - set(arguments):
        raise ValueError("缺少必填参数")
    for key, value in arguments.items():
        spec = properties[key]
        if spec["type"] == "string":
            valid = isinstance(value, str) and bool(value.strip())
        elif spec["type"] == "integer":
            valid = type(value) is int and value >= spec["minimum"]
            if not valid:
                raise ValueError(f"参数{key}请输入合法的正整数预算")
        else:
            valid = (isinstance(value, list) and
                     spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", 100) and
                     all(isinstance(item, str) and item.strip() for item in value))
        if not valid or ("enum" in spec and value not in spec["enum"]):
            raise ValueError(f"参数{key}的类型或取值有误")
