"""T04/T05 固定评价维度、送礼目标权重与五档评分标准（纯标准库）。"""
import math

UNKNOWN = "unknown"

# 固定四维度基础定义。此处 40/30/20/10 仅为占位，
# 实际权重一律来自 WEIGHT_PROFILES[送礼目标]，本列表不参与计算。
DIMENSIONS = [
    {"name": "兴趣匹配", "weight": 40, "category": "核心爱好"},
    {"name": "当前需求匹配", "weight": 30, "category": "其他"},
    {"name": "日常实用性", "weight": 20, "category": "其他"},
    {"name": "送礼场合匹配", "weight": 10, "category": "其他"},
]

# T05：按送礼目标切换权重（教学配置，合计均为 100）
WEIGHT_PROFILES = {
    "实用优先": {"兴趣匹配": 20, "当前需求匹配": 40, "日常实用性": 30, "送礼场合匹配": 10},
    "兴趣优先": {"兴趣匹配": 50, "当前需求匹配": 20, "日常实用性": 20, "送礼场合匹配": 10},
    "心意优先": {"兴趣匹配": 25, "当前需求匹配": 15, "日常实用性": 15, "送礼场合匹配": 45},
}

DEFAULT_PROFILE = "实用优先"

PROFILE_KEYWORDS = {
    "实用优先": ("实用",),
    "兴趣优先": ("兴趣", "投其所好", "爱好"),
    "心意优先": ("心意", "表达", "纪念", "仪式"),
}


def resolve_profile(priority):
    """把送礼目标文本解析为权重配置名，返回 (配置名, 提示文案)。"""
    text = str(priority or "").strip()
    if text in WEIGHT_PROFILES:
        return text, ""

    for name, keywords in PROFILE_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return name, ""

    if not text:
        return DEFAULT_PROFILE, f"未填写送礼目标，已默认使用“{DEFAULT_PROFILE}”。"
    return DEFAULT_PROFILE, f"送礼目标“{text}”未识别，已默认使用“{DEFAULT_PROFILE}”。"


def validate_dimensions(dimensions):
    """校验维度列表：必须有名称且不重复。"""
    names = [d.get("name") for d in dimensions if isinstance(d, dict)]
    if len(names) != len(dimensions) or any(not name for name in names):
        raise ValueError("评价维度配置非法：每个维度都必须有名称。")
    if len(set(names)) != len(names):
        raise ValueError(f"评价维度重复：{names}")
    return names


def validate_weights(weights):
    """校验权重：维度齐全不重复、非负有限、合计 100；不做自动归一化。"""
    if not isinstance(weights, dict):
        raise ValueError("权重配置格式非法：应为对象。")

    expected = [d["name"] for d in DIMENSIONS]
    unknown_names = sorted(set(weights) - set(expected))
    missing_names = [name for name in expected if name not in weights]
    if unknown_names or missing_names:
        raise ValueError(
            f"权重维度不匹配：未知 {unknown_names}，缺失 {missing_names}。"
        )

    result = {}
    for name in expected:
        value = weights[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"维度【{name}】权重应为数字。")
        if not math.isfinite(value):
            raise ValueError(f"维度【{name}】权重必须为有限数值。")
        if value < 0:
            raise ValueError(f"维度【{name}】权重不能为负数：{value}。")
        result[name] = float(value)

    total = sum(result.values())
    if abs(total - 100.0) > 1e-6:
        raise ValueError(f"权重合计必须为 100，当前为 {total}。")
    return result

SCORE_LEVELS = (100, 80, 60, 40, 0)

# 各维度五档标准（写入提示词，并用于报告口径说明）
LEVEL_STANDARDS = {
    "兴趣匹配": {
        100: "直接对应明确核心兴趣",
        80: "与已知兴趣明显相关",
        60: "对兴趣活动有一定辅助价值",
        40: "仅有间接关联",
        0: "有依据表明不相关或不符合",
        UNKNOWN: "画像中没有任何可用于判断兴趣的信息",
    },
    "当前需求匹配": {
        100: "直接解决明确需求",
        80: "能较大程度改善问题",
        60: "有一定改善作用",
        40: "帮助有限",
        0: "有依据表明不解决需求，或已有同类物品且明确无需更换",
        UNKNOWN: "画像中没有明确需求信息",
    },
    "日常实用性": {
        100: "高频使用场景，几乎每天可用",
        80: "常见场景可用",
        60: "偶尔可用",
        40: "使用机会很少",
        0: "没有已知使用场景或明显不实用",
        UNKNOWN: "画像中没有习惯或场景信息",
    },
    "送礼场合匹配": {
        100: "与关系、场合高度契合",
        80: "比较契合",
        60: "一般",
        40: "略显勉强",
        0: "与关系或场合明显冲突",
        UNKNOWN: "关系或场合信息缺失",
    },
}
