"""第二次 LLM 调用：维度拆解与满足度打分（价格由资料库提供）。"""
from .extractor import call_llm, create_llm_client
from .profile import profile_to_prompt_block


# ============================================================================
# 任务提示词 —— 绝对禁止 Markdown，只输出纯 JSON
#    T02：移除价格估算，禁止输出价格字段；scores/reasons 按礼物 ID 关联
# ============================================================================
task = (
    "你是一名礼物挑选助手。请严格依据用户提供的【礼物清单】和【收礼人画像】，"
    "完成维度拆解和满足度打分。加权计算、排序、拦截、价格、渲染全部由程序完成，"
    "你只负责输出 JSON。\n"
    "\n"
    "【维度拆解规则】根据收礼人画像拆解出 3-4 个需求维度，权重固定："
    "核心爱好 40、次要爱好 30、生活场景 20、其他 10（总和必须 100）。\n"
    "\n"
    "【满足度打分规则】每个礼物对每个维度的满足度只能取以下档位之一："
    "100（完全满足）、80（高度满足）、60（一般满足）、40（低度满足）、0（不满足）。\n"
    "\n"
    "【价格规则】价格由程序从礼物资料库读取，你不得估算、修改或输出任何价格。"
    "输出中禁止出现 prices 字段；如果出现，程序会直接忽略。\n"
    "\n"
    "【推荐理由溯源规则】reasons 字段必须严格使用以下句式格式："
    "因为 TA [画像中的某个具体特征]，这款 [礼物名] 能 [带来什么具体价值/体验/帮助]。"
    "示例：\"因为 TA 喜欢玩原神，这款机械键盘能让 TA 在游戏中获得更爽快的敲击手感。\""
    "绝对禁止写空泛的\"这款礼物很不错\"之类无溯源的理由。\n"
    "\n"
    "【画像使用规则】用户提供的结构化画像是已确认信息，只能作为推荐依据：\n"
    "- 空数组表示“未记录”，不代表“没有相关偏好”，不得据此补写兴趣；\n"
    "- 不得根据专业、性别、年龄、职业推断爱好；\n"
    "- owned_items 中的物品对方已经拥有，除非有明确更换需求，不要重复推荐同类礼物；\n"
    "- dislikes 只降低推荐倾向，不等于禁忌；\n"
    "- unknown 中的信息尚未确认，不得当作事实使用。\n"
    "\n"
    "【输出格式 —— 必须严格遵守，否则程序会报错】\n"
    "你必须且只能输出纯 JSON 字符串。不要输出任何表格、不要输出任何 Markdown 代码块"
    "（如 ```json）、不要输出任何解释性文字、不要输出换行以外的多余字符。\n"
    "\n"
    "JSON 结构必须为：\n"
    "{\n"
    '  "dimensions": [\n'
    '    {"name": "维度名", "weight": 40, "category": "核心爱好|次要爱好|生活场景|其他"},\n'
    '    ...\n'
    '  ],\n'
    '  "scores": {\n'
    '    "G001": {"维度1": 100, "维度2": 0, ...},\n'
    '    "G002": {...},\n'
    '    ... （必须以礼物 ID 为键，覆盖清单中的每一个 ID，禁止遗漏）\n'
    '  },\n'
    '  "reasons": {\n'
    '    "G001": "因为 TA [画像特征]，这款 [礼物] 能 [价值]",\n'
    '    ... （必须以礼物 ID 为键，覆盖每一个 ID）\n'
    '  },\n'
    '  "greeting": "送给收礼人的祝福（50字以内）",\n'
    '  "advice": "送礼场景建议（100字左右：怎么送、什么时机送、搭配什么小物件等）"\n'
    "}\n"
    "\n"
    "硬性约束：\n"
    "- dimensions 中所有 weight 之和必须等于 100\n"
    "- scores 与 reasons 必须使用礼物 ID（如 G001）作为键，禁止使用礼物名称作为键\n"
    "- scores 必须覆盖礼物清单中的每一个 ID，且每个 ID 必须包含所有维度的分数\n"
    "- reasons 必须覆盖每一个 ID，且严格遵守\"因为 TA ... 这款 ... 能 ...\"的溯源句式\n"
    "- 每个满足度只能是 0/40/60/80/100 之一\n"
    "- 禁止输出 prices 或任何价格信息\n"
)


def evaluate_gifts(extracted_data: dict) -> dict:
    """执行第二次 LLM 调用，返回模型原始 JSON（scores/reasons 按礼物 ID）。"""
    llm_client, llm_model = create_llm_client()

    gift_items = extracted_data["gift_items"]
    profile = extracted_data["profile"]
    gift_context = extracted_data.get("gift_context") or {}
    budget_min = extracted_data["budget_min"]
    budget_max = extracted_data["budget_max"]
    taboo_list = extracted_data["taboo_list"]

    profile_block = profile_to_prompt_block(profile, gift_context)

    gift_text_lines = ["【礼物清单（按 ID 评价，禁止输出价格）】"]
    for index, item in enumerate(gift_items, start=1):
        features = "、".join(item.get("features") or []) or "无"
        scenes = "、".join(item.get("scenes") or []) or "无"
        gift_text_lines.append(
            f"{index}. ID={item['id']} ｜ 名称：{item['name']} ｜ 类别：{item.get('category') or '未记录'} "
            f"｜ 特点：{features} ｜ 适用场景：{scenes}"
        )

    extra_blocks = ""
    if budget_min is not None or budget_max is not None:
        extra_blocks += f"\n\n【预算范围】{budget_min or 0} - {budget_max or '不限'} 元"
    if taboo_list:
        extra_blocks += f"\n\n【禁忌/不喜欢】{', '.join(taboo_list)}（礼物名包含即一票否决）"

    input_text = (
        "\n".join(gift_text_lines)
        + "\n\n【收礼人画像（用户已确认）】\n" + profile_block
        + extra_blocks
    )

    success, result = call_llm(
        llm_client, llm_model,
        [
            {"role": "system", "content": task},
            {"role": "user", "content": input_text},
        ],
        temperature=0.0,
        seed=42,
    )
    if not success:
        raise ValueError(f"【打分阶段】{result}")

    data = result
    required_keys = {"dimensions", "scores", "reasons"}
    missing_keys = required_keys - set(data.keys())
    if missing_keys:
        raise ValueError(f"JSON 缺少必要字段：{missing_keys}")

    # T02：scores / reasons 必须以礼物 ID 为键，键不符直接报错，避免串分或落入补分
    expected_ids = [item["id"] for item in gift_items]
    for field_name in ("scores", "reasons"):
        payload = data[field_name]
        if not isinstance(payload, dict):
            raise ValueError(f"模型未按礼物 ID 返回评分：{field_name} 应为以礼物 ID 为键的对象。")
        actual_ids = list(payload.keys())
        invalid_ids = sorted(set(actual_ids) - set(expected_ids))
        absent_ids = [gift_id for gift_id in expected_ids if gift_id not in payload]
        if invalid_ids or absent_ids:
            raise ValueError(
                "模型未按礼物 ID 返回评分："
                f"{field_name} 应覆盖 {expected_ids}，实际为 {actual_ids}。"
            )

    return data
