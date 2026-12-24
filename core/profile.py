"""结构化人物画像：字段定义、校验与序列化。

本模块只依赖标准库，禁止引入 openai 或任何网络调用，
以便 core.engine 在不触碰 LLM 依赖的前提下复用这些工具函数。
"""
import re


# 画像字段：字段名 -> 中文标签
PROFILE_FIELDS = {
    "core_interests": "核心兴趣",
    "other_interests": "其他兴趣",
    "daily_habits": "日常习惯",
    "current_needs": "当前需求",
    "owned_items": "已有物品",
    "dislikes": "一般不喜欢",
    "unknown": "待确认信息",
}

# 本次送礼条件：字段名 -> 中文标签
CONTEXT_FIELDS = {
    "relationship": "关系",
    "occasion": "场合",
    "budget_max": "预算上限",
    "priority": "送礼目标",
    "taboos": "明确禁忌",
}

CONTEXT_TEXT_FIELDS = ("relationship", "occasion", "priority")

# 视为“未记录”的占位值，避免把模型写的“无”当成真实兴趣
_EMPTY_MARKERS = {"", "无", "没有", "none", "null", "未知", "未记录", "未提及"}


def empty_profile():
    """返回全部字段为空数组的画像。空数组表示“目前未记录”，不代表已确认没有。"""
    return {name: [] for name in PROFILE_FIELDS}


def empty_gift_context():
    """返回全部送礼条件为空的结构。"""
    return {
        "relationship": "",
        "occasion": "",
        "budget_max": None,
        "priority": "",
        "taboos": [],
    }


def _is_empty_marker(text):
    return text.strip().lower() in _EMPTY_MARKERS


def _normalize_string_list(field, label, raw_value, notes):
    """校验并规整画像里的字符串数组字段。"""
    if raw_value is None:
        notes.append(f"画像字段【{label}】模型未返回，已置为空（表示未记录），请人工确认。")
        return []

    if isinstance(raw_value, str):
        text = raw_value.strip()
        notes.append(f"画像字段【{label}】返回的是字符串，已按单条记录处理。")
        return [] if _is_empty_marker(text) else [text]

    if not isinstance(raw_value, (list, tuple)):
        raise ValueError(
            f"画像字段【{label}】格式非法：期望字符串数组，实际为 {type(raw_value).__name__}。"
        )

    items = []
    for item in raw_value:
        if not isinstance(item, str):
            raise ValueError(
                f"画像字段【{label}】格式非法：数组元素应为字符串，实际为 {type(item).__name__}。"
            )
        text = item.strip()
        if text and not _is_empty_marker(text):
            items.append(text)
    return items


def normalize_profile(raw_profile):
    """校验模型返回的 profile，返回 (结构化画像, 说明列表)。

    非法格式直接抛出 ValueError，绝不静默编造兴趣。
    """
    notes = []

    if raw_profile is None:
        raise ValueError("模型未返回 profile 字段，无法生成结构化画像，请重试或补充描述。")
    if not isinstance(raw_profile, dict):
        raise ValueError(
            f"画像格式非法：profile 应为对象，实际为 {type(raw_profile).__name__}。"
        )

    unknown_fields = [key for key in raw_profile if key not in PROFILE_FIELDS]
    if unknown_fields:
        notes.append(f"模型返回了未定义的画像字段 {unknown_fields}，已忽略。")

    profile = {}
    for field, label in PROFILE_FIELDS.items():
        profile[field] = _normalize_string_list(field, label, raw_profile.get(field), notes)
    return profile, notes


_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def _parse_chinese_number(text):
    """解析常见中文数字（支持十/百/千/万），无法识别返回 None。"""
    if not text:
        return None
    total = 0
    section = 0
    number = 0
    seen = False
    for char in text:
        if char in _CN_DIGITS:
            number = _CN_DIGITS[char]
            seen = True
        elif char in _CN_UNITS:
            if number == 0:
                number = 1
            section += number * _CN_UNITS[char]
            number = 0
            seen = True
        elif char == "万":
            section += number
            total += section * 10000
            section = 0
            number = 0
            seen = True
        elif char == "亿":
            total = (total + section + number) * 100000000
            section = 0
            number = 0
            seen = True
        else:
            return None
    value = total + section + number
    return value if seen and value > 0 else None


def _normalize_budget_max(raw_value, notes):
    if raw_value is None:
        notes.append("送礼条件【预算上限】模型未返回，请人工填写。")
        return None

    if isinstance(raw_value, bool):
        raise ValueError("送礼条件【预算上限】格式非法：布尔值不能作为预算。")

    if isinstance(raw_value, (int, float)):
        value = int(raw_value)
        if value <= 0:
            notes.append(f"送礼条件【预算上限】返回非正整数 {raw_value}，已按未设置处理。")
            return None
        return value

    if isinstance(raw_value, str):
        text = raw_value.strip()
        match = re.search(r"\d+(?:\.\d+)?", text)
        if match:
            number = float(match.group())
            value = int(number)  # 向下取整，避免把 99.5 抬成 100
            note = f"送礼条件【预算上限】返回字符串 {raw_value!r}，已解析为 {value} 元"
            if number != value:
                note += f"（原值 {number}，小数部分向下取整）"
            notes.append(note + "。")
            return value if value > 0 else None

        chinese_match = re.search(r"[零一二两三四五六七八九十百千万亿]+", text)
        value = _parse_chinese_number(chinese_match.group()) if chinese_match else None
        if value is None:
            raise ValueError(
                f"送礼条件【预算上限】格式非法：无法从 {raw_value!r} 解析数字，"
                "请在校对页使用数字输入。"
            )
        notes.append(f"送礼条件【预算上限】返回中文数字 {raw_value!r}，已解析为 {value} 元。")
        return value if value > 0 else None

    raise ValueError(
        f"送礼条件【预算上限】格式非法：期望整数或 null，实际为 {type(raw_value).__name__}。"
    )


def _normalize_taboos(raw_value, notes):
    if raw_value is None:
        notes.append("送礼条件【明确禁忌】模型未返回，已置空（不代表没有禁忌）。")
        return []

    if isinstance(raw_value, str):
        notes.append("送礼条件【明确禁忌】返回的是字符串，已按分隔符拆分。")
        return split_list_text(raw_value)

    if not isinstance(raw_value, (list, tuple)):
        raise ValueError(
            f"送礼条件【明确禁忌】格式非法：期望字符串数组，实际为 {type(raw_value).__name__}。"
        )

    items = []
    for item in raw_value:
        if not isinstance(item, str):
            raise ValueError(
                f"送礼条件【明确禁忌】格式非法：数组元素应为字符串，实际为 {type(item).__name__}。"
            )
        text = item.strip()
        if text and not _is_empty_marker(text):
            items.append(text)
    return items


def normalize_gift_context(raw_context):
    """校验模型返回的 gift_context，返回 (送礼条件, 说明列表)。"""
    notes = []

    if raw_context is None:
        notes.append("模型未返回 gift_context，关系/场合/预算/送礼目标/禁忌均为未记录。")
        return empty_gift_context(), notes

    if not isinstance(raw_context, dict):
        raise ValueError(
            f"送礼条件格式非法：gift_context 应为对象，实际为 {type(raw_context).__name__}。"
        )

    unknown_fields = [key for key in raw_context if key not in CONTEXT_FIELDS]
    if unknown_fields:
        notes.append(f"模型返回了未定义的送礼条件字段 {unknown_fields}，已忽略。")

    context = {}
    for field in CONTEXT_TEXT_FIELDS:
        label = CONTEXT_FIELDS[field]
        value = raw_context.get(field)
        if value is None:
            context[field] = ""
            notes.append(f"送礼条件【{label}】模型未返回，已置为空。")
        elif isinstance(value, str):
            context[field] = value.strip()
        else:
            raise ValueError(
                f"送礼条件【{label}】格式非法：期望字符串，实际为 {type(value).__name__}。"
            )

    context["budget_max"] = _normalize_budget_max(raw_context.get("budget_max"), notes)
    context["taboos"] = _normalize_taboos(raw_context.get("taboos"), notes)
    return context, notes


def split_lines_to_list(text):
    """多行文本转列表：一行一条，保留行内逗号等标点。"""
    if not text:
        return []
    items = []
    for line in str(text).splitlines():
        value = line.strip().lstrip("-•·").strip()
        if value and not _is_empty_marker(value):
            items.append(value)
    return items


def split_list_text(text):
    """短文本转列表：支持换行、中英文逗号、顿号、分号分隔。"""
    if not text:
        return []
    items = []
    for part in re.split(r"[\n,，、;；]+", str(text)):
        value = part.strip().lstrip("-•·").strip()
        if value and not _is_empty_marker(value):
            items.append(value)
    return items


def _profile_lines(profile):
    lines = []
    for field, label in PROFILE_FIELDS.items():
        values = list(profile.get(field) or [])
        lines.append(f"{label}：{'、'.join(values) if values else '未记录'}")
    return lines


def _context_line(gift_context):
    if not gift_context:
        return ""

    parts = []
    for field in ("relationship", "occasion"):
        value = (gift_context.get(field) or "").strip()
        if value:
            parts.append(f"{CONTEXT_FIELDS[field]}：{value}")

    budget = gift_context.get("budget_max")
    parts.append(f"预算上限：{budget} 元" if budget is not None else "预算上限：未设置")

    priority = (gift_context.get("priority") or "").strip()
    if priority:
        parts.append(f"送礼目标：{priority}")

    taboos = list(gift_context.get("taboos") or [])
    parts.append(f"明确禁忌：{'、'.join(taboos) if taboos else '未记录'}")

    return "送礼条件：" + " ｜ ".join(parts)


def profile_to_prompt_block(profile, gift_context=None):
    """序列化成多行文本，用于拼进评价阶段提示词。"""
    lines = _profile_lines(profile)
    context_line = _context_line(gift_context)
    if context_line:
        lines.append(context_line)
    return "\n".join(lines)


def profile_to_report_line(profile, gift_context=None):
    """序列化成单行文本，用于 Markdown 报告头部与兼容键 raw_profile。"""
    parts = _profile_lines(profile)
    context_line = _context_line(gift_context)
    if context_line:
        parts.append(context_line)
    return "；".join(parts)


def profile_values_text(profile):
    """只拼接画像字段值、不含字段标签，供理由溯源 token 匹配使用。"""
    values = []
    for field in PROFILE_FIELDS:
        values.extend(profile.get(field) or [])
    return " ".join(values)
