"""第二次 LLM 调用：按固定四维度与五档标准打分（价格由资料库提供）。"""
from . import evidence, rubric
from .extractor import call_llm, create_llm_client
from .profile import profile_to_prompt_block


def _build_task():
    """根据固定维度与标准生成任务提示词，避免提示词与校验口径漂移。"""
    lines = [
        "你是一名礼物挑选助手。请严格依据用户提供的【礼物清单】和【收礼人画像】，"
        "对四个固定评价维度逐一打分。加权计算、排序、拦截、价格、渲染全部由程序完成，"
        "你只负责输出 JSON。",
        "",
        "【固定评价维度（不得增删、不得改名）】",
        "1. 兴趣匹配：礼物是否与已知兴趣有关。",
        "2. 当前需求匹配：是否解决明确存在的需求，是否存在重复购买问题。",
        "3. 日常实用性：是否符合已知使用场景，有没有实际使用机会。",
        "4. 送礼场合匹配：是否符合关系、场合以及这次送礼倾向。",
        "",
        "【评分档位与标准】每个维度只能取 100/80/60/40/0，或字符串 \"unknown\"。",
    ]
    for dimension in rubric.DIMENSIONS:
        name = dimension["name"]
        standards = rubric.LEVEL_STANDARDS[name]
        parts = [
            f"{level}=" + standards[level]
            for level in rubric.SCORE_LEVELS
        ]
        parts.append(f"unknown={standards[rubric.UNKNOWN]}")
        lines.append(f"- {name}：" + "；".join(parts) + "。")

    lines.extend([
        "",
        "【未知规则】只有画像缺少该维度所需信息时才允许写 \"unknown\"，"
        "禁止用 unknown 掩盖不匹配；未知不等于 0 分，也不等于 60 分，"
        "不得把未知写成 0、40、60、80、100 中的任何一个。",
        "",
        "【价格规则】价格由程序从礼物资料库读取，你不得估算、修改或输出任何价格。"
        "输出中禁止出现 prices 字段。",
        "",
        "【推荐理由溯源规则】reasons 字段必须严格使用以下句式格式："
        "因为 TA [画像中的某个具体特征]，这款 [礼物名] 能 [带来什么具体价值/体验/帮助]。"
        "示例：\"因为 TA 喜欢玩原神，这款机械键盘能让 TA 在游戏中获得更爽快的敲击手感。\""
        "绝对禁止写空泛的\"这款礼物很不错\"之类无溯源的理由。",
        "",
        "【画像使用规则】用户提供的结构化画像是已确认信息，只能作为推荐依据：",
        "- 空数组表示“未记录”，不代表“没有相关偏好”，也不得据此推断喜好；",
        "- 不得根据专业、性别、年龄、职业推断爱好；",
        "- owned_items 中的物品对方已经拥有，除非有明确更换需求，不要重复推荐同类礼物；",
        "- dislikes 只降低推荐倾向，不等于禁忌；",
        "- unknown 中的信息尚未确认，不得当作事实使用。",
        "",
        "【证据引用规则】每个参与打分的维度都必须给出可核对的证据：",
        "- 画像证据只能引用输入中【画像事实编号】里的编号与事实原文，格式为 \"P01: 事实原文\"；",
        "- 商品证据只能引用该礼物自己的【商品事实编号】，格式为 \"G001-F01: 事实原文\"；",
        "- 禁止编造画像或商品中没有的信息，禁止只写“喜欢”等零散字词；",
        "- evidence 中的 score 必须与 scores 中该礼物该维度的分数完全一致；",
        "- 分数为 \"unknown\" 的维度不需要提供 evidence 条目。",
        "",
        "【输出格式 —— 必须严格遵守，否则程序会报错】",
        "你必须且只能输出纯 JSON 字符串。不要输出 Markdown 代码块、表格或解释性文字。",
        "",
        "JSON 结构必须为：",
        "{",
        '  "scores": {',
        '    "G001": {"兴趣匹配": 100, "当前需求匹配": 0, '
        '"日常实用性": 60, "送礼场合匹配": 80},',
        '    "G002": {"兴趣匹配": "unknown", "当前需求匹配": 80, '
        '"日常实用性": 60, "送礼场合匹配": 60}',
        "  },",
        '  "reasons": {',
        '    "G001": "因为 TA [画像特征]，这款 [礼物] 能 [价值]"',
        "  },",
        '  "evidence": {',
        '    "G001": {',
        '      "兴趣匹配": {"score": 80, "profile_evidence": "P01: 打游戏", '
        '"gift_evidence": "G001-F02: 机械轴", "reason": "..."},',
        '      "当前需求匹配": {"score": 0, "profile_evidence": "P04: 满意的机械键盘", '
        '"gift_evidence": "G001-F01: 有线", "reason": "..."}',
        "    }",
        "  },",
        '  "greeting": "送给收礼人的祝福（50字以内）",',
        '  "advice": "送礼场景建议（100字左右）"',
        "}",
        "",
        "硬性约束：",
        "- scores 与 reasons 必须使用礼物 ID（如 G001）作为键，覆盖清单中的每一个 ID，禁止使用礼物名称作为键",
        "- scores 中每个 ID 必须包含且只包含上述四个固定维度",
        "- 每个维度分值为 100/80/60/40/0 或字符串 \"unknown\"",
        "- evidence 必须覆盖每个礼物每个非 unknown 维度，且 score 与 scores 一致",
        "- 禁止输出 dimensions 字段；禁止输出 prices 或任何价格信息",
    ])
    return "\n".join(lines)


task = _build_task()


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
    profile_facts = evidence.build_profile_facts(profile, gift_context)
    gift_facts_map = evidence.build_gift_facts_map(gift_items)

    fact_lines = ["【画像事实编号（证据只能引用这些编号）】"]
    if profile_facts:
        for fact in profile_facts:
            fact_lines.append(f"{fact['id']} ｜ {fact['source']}：{fact['text']}")
    else:
        fact_lines.append("（无已确认画像事实，相关维度应返回 unknown）")

    gift_text_lines = ["【礼物清单（按 ID 评价，禁止输出价格）】"]
    for index, item in enumerate(gift_items, start=1):
        features = "、".join(item.get("features") or []) or "无"
        scenes = "、".join(item.get("scenes") or []) or "无"
        facts = gift_facts_map[item["id"]]
        fact_text = "；".join(f"{fact['id']}={fact['text']}" for fact in facts) or "无"
        gift_text_lines.append(
            f"{index}. ID={item['id']} ｜ 名称：{item['name']} ｜ 类别：{item.get('category') or '未记录'} "
            f"｜ 特点：{features} ｜ 适用场景：{scenes} ｜ 事实编号：{fact_text}"
        )

    extra_blocks = ""
    if budget_min is not None or budget_max is not None:
        extra_blocks += f"\n\n【预算范围】{budget_min or 0} - {budget_max or '不限'} 元"
    if taboo_list:
        extra_blocks += f"\n\n【禁忌/不喜欢】{', '.join(taboo_list)}（礼物名包含即一票否决）"

    input_text = (
        "\n".join(gift_text_lines)
        + "\n\n【收礼人画像（用户已确认）】\n" + profile_block
        + "\n\n" + "\n".join(fact_lines)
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
    if not isinstance(data, dict):
        raise ValueError("打分结果格式非法：顶层应为 JSON 对象。")

    required_keys = {"scores", "reasons"}
    missing_keys = required_keys - set(data.keys())
    if missing_keys:
        raise ValueError(f"JSON 缺少必要字段：{missing_keys}")

    # scores / reasons 必须以礼物 ID 为键，键不符直接报错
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

    # 模型若返回 dimensions，这里仅提示忽略，不影响计算（引擎固定使用 rubric）
    if "dimensions" in data:
        data = {key: value for key, value in data.items() if key != "dimensions"}

    return data
