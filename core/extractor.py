"""环境配置、LLM 客户端及第一次信息抽取。"""
import json
import os
from pathlib import Path

from dotenv import load_dotenv
import openai
from openai import OpenAI

from .profile import (
    normalize_gift_context,
    normalize_profile,
    profile_to_report_line,
)


# ============================================================================
# 安全配置（.env 仅留本机；已有环境变量优先）
# ============================================================================
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
required = ("COURSE_API_KEY", "COURSE_BASE_URL", "COURSE_MODEL")
missing = [name for name in required if not os.environ.get(name, "").strip()]


# ============================================================================
# 单次输入 + 大模型信息提取的 Prompt
# ============================================================================
EXTRACTOR_PROMPT = (
    "你是一名信息抽取器。请从用户的自由文本中抽取“结构化人物画像”和“本次送礼条件”，"
    "严格按 JSON 格式输出，只输出 JSON，不要解释文字或 Markdown 代码块。\n"
    "\n"
    "【抽取原则 —— 必须严格遵守】\n"
    "1. 只记录原文明确出现的信息；推测、常识补充一律不写入。\n"
    "2. 原文没提或无法确定的字段，数组填空 []，字符串填空 \"\"，数字填 null，禁止编造。\n"
    "3. 不得根据专业、性别、年龄、职业推断兴趣或喜好。"
    "例如“人工智能专业学生”不等于“喜欢打游戏”或“喜欢数码产品”。\n"
    "4. current_needs 只写原文明确说出的问题；“可能需要某物”属于推测，禁止写入。\n"
    "5. 明确事实写入对应字段；拿不准或没提到的信息写入 unknown。\n"
    "\n"
    "【字段说明】\n"
    '- gifts: 礼物清单，英文逗号分隔（如 "机械键盘,口红"）。原文没提则填 "无"\n'
    '- profile.core_interests: 核心兴趣，字符串数组，如 ["打游戏"]\n'
    '- profile.other_interests: 其他次要兴趣，字符串数组\n'
    '- profile.daily_habits: 日常习惯，如 ["经常背电脑上课"]\n'
    '- profile.current_needs: 当前明确需求，如 ["现有电脑包容量不足"]\n'
    '- profile.owned_items: 已有且满意的物品，如 ["满意的机械键盘"]\n'
    '- profile.dislikes: 一般不喜欢的东西（不一定是禁忌）\n'
    '- profile.unknown: 待确认信息，如 ["是否喜欢佩戴饰品"]\n'
    '- gift_context.relationship: 与收礼人的关系（如 "同学"），没提则 ""\n'
    '- gift_context.occasion: 送礼场合（如 "生日"），没提则 ""\n'
    '- gift_context.budget_max: 预算上限，正整数（单位元）；'
    "原文给出区间时取上限；没有明确数字则 null\n"
    '- gift_context.priority: 送礼目标（如 "实用性"），没提则 ""\n'
    '- gift_context.taboos: 原文明确点名的禁忌，字符串数组；没提则 []\n'
    "\n"
    "【输出结构】\n"
    "{\n"
    '  "gifts": "机械键盘,口红",\n'
    '  "profile": {\n'
    '    "core_interests": [],\n'
    '    "other_interests": [],\n'
    '    "daily_habits": [],\n'
    '    "current_needs": [],\n'
    '    "owned_items": [],\n'
    '    "dislikes": [],\n'
    '    "unknown": []\n'
    "  },\n"
    '  "gift_context": {\n'
    '    "relationship": "",\n'
    '    "occasion": "",\n'
    '    "budget_max": null,\n'
    '    "priority": "",\n'
    '    "taboos": []\n'
    "  }\n"
    "}\n"
    "\n"
    "硬性约束：profile 与 gift_context 必须是对象，profile 的 7 个字段必须是字符串数组，"
    "不得新增未定义字段。"
)


def create_llm_client():
    """按原配置创建 LLM 客户端，失败时抛出可捕获异常。"""
    if missing:
        raise ValueError("缺少配置：" + "、".join(missing) + "。请在 .env 中配置 COURSE_API_KEY / COURSE_BASE_URL / COURSE_MODEL。")

    try:
        llm_client = OpenAI(
            api_key=os.environ["COURSE_API_KEY"],
            base_url=os.environ["COURSE_BASE_URL"],
            timeout=120.0,
            max_retries=2,
        )
        llm_model = os.environ["COURSE_MODEL"]
    except Exception as e:
        raise ValueError(f"LLM 客户端初始化失败：{e}") from e

    return llm_client, llm_model


# ============================================================================
# 辅助函数：LLM 调用（统一异常返回）
# ============================================================================
def call_llm(client_obj, model_name, messages_list, temperature=0.0, seed=None):
    """统一的 LLM 调用，捕获常见错误并返回 (success, result_or_error)。"""
    kwargs = dict(model=model_name, messages=messages_list, temperature=temperature)
    if seed is not None:
        kwargs["seed"] = seed
    # 尝试带 response_format
    try:
        kwargs["response_format"] = {"type": "json_object"}
        resp = client_obj.chat.completions.create(**kwargs)
    except openai.APIError as e:
        err_msg = str(e).lower()
        if "response_format" in err_msg or "unsupported" in err_msg or "not support" in err_msg:
            kwargs.pop("response_format", None)
            resp = client_obj.chat.completions.create(**kwargs)
        else:
            return False, f"API 错误：{type(e).__name__}: {e}"
    except openai.APITimeoutError:
        return False, "请求超时：请检查网络或适当调大 timeout。"
    except openai.APIConnectionError as e:
        return False, f"连接失败：{e}"
    except openai.AuthenticationError:
        return False, "认证失败：请检查 COURSE_API_KEY。"
    except openai.RateLimitError:
        return False, "请求被限流，请稍后重试。"
    except Exception as e:
        return False, f"未知错误：{type(e).__name__}: {e}"

    if not getattr(resp, "choices", None):
        return False, "模型未返回有效内容（choices 为空）。"

    first_choice = resp.choices[0]
    output_text = getattr(getattr(first_choice, "message", None), "content", None)
    if not output_text or not output_text.strip():
        return False, f"模型 content 为空（finish_reason={getattr(first_choice, 'finish_reason', '?')}）。"

    # 解析 JSON
    try:
        data = json.loads(output_text)
    except json.JSONDecodeError as e:
        return False, f"模型未返回合法 JSON：{e}\n原始输出：{output_text[:500]}"

    return True, data


def extract_fields(text: str) -> dict:
    """执行第一次信息抽取，返回结构化画像与送礼条件。

    模型漏字段会记录到 profile_notes；格式非法直接抛出 ValueError，不静默造数据。
    """
    llm_client, llm_model = create_llm_client()

    success, result = call_llm(
        llm_client, llm_model,
        [
            {"role": "system", "content": EXTRACTOR_PROMPT},
            {"role": "user", "content": text},
        ],
        temperature=0.0,
    )
    if not success:
        raise ValueError(f"【提取阶段】{result}")
    if not isinstance(result, dict):
        raise ValueError(f"【提取阶段】返回结果不是 JSON 对象：{type(result).__name__}。")

    # --- 结构化画像与送礼条件校验（非法格式在此抛出） ---
    profile, profile_notes = normalize_profile(result.get("profile"))
    gift_context, context_notes = normalize_gift_context(result.get("gift_context"))
    profile_notes.extend(context_notes)

    # --- 礼物清单校验 ---
    raw_gifts = result.get("gifts", "无")
    if not isinstance(raw_gifts, str):
        raise ValueError(f"【提取阶段】gifts 格式非法：期望字符串，实际为 {type(raw_gifts).__name__}。")
    raw_gifts = raw_gifts.strip()
    if not raw_gifts or raw_gifts in ("无", "none", "None", ""):
        raise ValueError("未能提取到礼物清单，请在需求中明确列出备选礼物。")

    gift_list = [g.strip() for g in raw_gifts.replace("，", ",").split(",") if g.strip()]
    if len(gift_list) < 2:
        raise ValueError("至少需要 2 个礼物，请列出更多备选。")

    # --- 预算与禁忌由 gift_context 提供（方案 A：只保留上限） ---
    budget_max = gift_context["budget_max"]
    budget_min = 0 if budget_max is not None else None
    taboo_list = gift_context["taboos"]

    return {
        "raw_gifts": raw_gifts,
        "gift_list": gift_list,
        "profile": profile,
        "gift_context": gift_context,
        "profile_notes": profile_notes,
        # 兼容键：仅用于展示/旧调用兜底，主路径读取结构化 profile
        "raw_profile": profile_to_report_line(profile, gift_context),
        "raw_budget": str(budget_max) if budget_max is not None else "无",
        "raw_taboo": "，".join(taboo_list) if taboo_list else "无",
        "budget_min": budget_min,
        "budget_max": budget_max,
        "taboo_list": taboo_list,
    }
