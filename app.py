"""礼物挑选助手 Streamlit 网页版。"""
import streamlit as st

from core import catalog, engine, evaluator, extractor, rubric
from core import profile as profile_core


st.set_page_config(page_title="礼物挑选助手", layout="wide")

st.markdown(
    """
    <style>
    .stApp { background: #f4f6f8; }
    .block-container { max-width: 1100px; padding-top: 1.6rem; padding-bottom: 2.5rem; }
    h1 { font-size: 26px !important; color: #1f2937; }
    h2 { font-size: 20px !important; color: #1f2937; }
    h3 { font-size: 16px !important; color: #1f2937; font-weight: 600; }
    [data-testid="stCaptionContainer"] p { color: #6b7280; font-size: 12px; }
    .stButton > button[kind="primary"] {
        background: #2f5d6b; border: 1px solid #2f5d6b; color: #ffffff;
        font-weight: 600; border-radius: 8px; min-height: 42px;
    }
    .stButton > button[kind="primary"]:hover {
        background: #264c58; border-color: #264c58; color: #ffffff;
    }
    .stButton > button[kind="secondary"] {
        background: #ffffff; border: 1px solid #2f5d6b; color: #2f5d6b;
        font-weight: 500; border-radius: 8px;
    }
    .st-key-card_gift, .st-key-card_profile, .st-key-card_condition {
        background: #ffffff; border: 1px solid #e5e7eb; border-radius: 12px;
        padding: 20px 22px; margin-bottom: 14px;
    }
    .pill {
        display: inline-block; background: #eef2f4; color: #2f5d6b;
        border-radius: 999px; padding: 2px 10px; font-size: 12px; font-weight: 600;
    }
    section[data-testid="stSidebar"] {
        background: #2f5d6b; width: 220px !important; min-width: 220px !important;
    }
    section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
        display: flex; flex-direction: column; min-height: calc(100vh - 4rem);
        padding-top: 1.2rem;
    }
    .st-key-sidebar_nav .stButton > button {
        justify-content: flex-start; text-align: left; border-radius: 8px;
        padding-left: 12px; min-height: 38px;
    }
    .st-key-sidebar_nav .stButton > button[kind="primary"] {
        background: #ffffff; border-color: #ffffff; color: #2f5d6b; font-weight: 700;
    }
    .st-key-sidebar_nav .stButton > button[kind="secondary"] {
        background: transparent; border-color: transparent;
        color: rgba(255, 255, 255, 0.72); font-weight: 500;
    }
    .st-key-sidebar_nav .stButton > button[kind="secondary"]:hover {
        background: rgba(255, 255, 255, 0.08); color: #ffffff;
    }
    .st-key-sidebar_status {
        margin-top: auto; border-top: 1px solid rgba(255, 255, 255, 0.18);
        padding-top: 10px; color: rgba(255, 255, 255, 0.78); font-size: 12px;
        line-height: 1.8;
    }
    [data-testid="stSidebarCollapseButton"] button { color: #ffffff; }
    [data-testid="stMetricValue"] { font-size: 1.6rem; color: #1f2937; }
    </style>
    """,
    unsafe_allow_html=True,
)



STATUS_LABELS = {
    "ok": "可推荐",
    "price_unknown": "价格待确认",
    "budget_exceed": "预算超支",
    "taboo_unknown": "禁忌待确认",
    "taboo": "禁忌拦截",
    "invalid_scoring": "评分无效",
    "info_insufficient": "信息不足",
    "evidence_unverified": "证据待核对",
    "unknown": "未知",
}
PROFILE_HELP = {
    "core_interests": "主要兴趣，用于兴趣匹配；一行一条，留空表示未记录。",
    "other_interests": "次要兴趣，用于补充匹配。",
    "daily_habits": "日常习惯，用于判断使用场景。",
    "current_needs": "当前明确需求，用于判断是否解决实际问题。",
    "owned_items": "已有且满意的物品，避免重复推荐。",
    "dislikes": "一般不喜欢，降低推荐倾向，不等于禁忌。",
    "unknown": "待确认信息，不让 AI 自行猜测。",
}

# 维度 → 建议补充字段：键使用 rubric 的四维度名，避免残留旧维度名
DIMENSION_FIELD_MAP = {
    "兴趣匹配": ["核心兴趣", "其他兴趣"],
    "当前需求匹配": ["当前需求", "已有物品"],
    "日常实用性": ["日常习惯"],
    "送礼场合匹配": ["关系", "场合"],
}
# 维度 → 可跳转的输入控件 key（兴趣匹配置信优先核心兴趣）
DIMENSION_FIELD_KEYS = {
    "兴趣匹配": ["core_interests", "other_interests"],
    "当前需求匹配": ["current_needs", "owned_items"],
    "日常实用性": ["daily_habits"],
    "送礼场合匹配": ["relationship", "occasion"],
}
PROFILE_PLACEHOLDERS = {
    "core_interests": "如：打游戏、手绘",
    "other_interests": "如：看展、露营",
    "daily_habits": "如：每天泡图书馆",
    "current_needs": "如：电脑包太小",
    "owned_items": "如：已有满意键盘",
    "dislikes": "如：不喜欢太花哨",
    "unknown": "如：是否喜欢佩戴饰品",
}

try:
    CATALOG = catalog.load_catalog()
    CATALOG_ERROR = ""
except Exception as exc:  # 资料库缺失或格式错误时页面提示，不崩溃
    CATALOG = []
    CATALOG_ERROR = f"礼物资料库加载失败：{exc}"
CATALOG_BY_ID = {item["id"]: item for item in CATALOG}


st.session_state.setdefault("parse_succeeded", False)
st.session_state.setdefault("extracted_data", None)
st.session_state.setdefault("ranking_result", None)
st.session_state.setdefault("conditions_modified", False)
st.session_state.setdefault("parse_notes", [])
st.session_state.setdefault("unmatched_gifts", [])
st.session_state.setdefault("ambiguous_gifts", {})
st.session_state.setdefault("active_page", "输入需求")
st.session_state.setdefault("focus_field", "")


def invalidate_recommendations():
    """人工条件发生变化时，立即作废旧推荐结果。"""
    st.session_state.ranking_result = None
    st.session_state.conditions_modified = True


def go_to(page):
    st.session_state.active_page = page


def go_fill(field):
    """空态按钮：切回校对页并标记建议补充字段。"""
    st.session_state.focus_field = field
    st.session_state.active_page = "校对条件"


def format_gift_option(gift_id):
    item = CATALOG_BY_ID.get(gift_id)
    return catalog.format_option(item) if item else gift_id


def is_profile_field_empty(field):
    values = profile_core.split_list_text(st.session_state.get(f"pi_{field}", ""))
    return not values


def fields_for_dimensions(dimensions):
    """把缺失维度映射为建议补充的画像/条件字段（去重保序）。"""
    fields = []
    for dimension in dimensions:
        for label in DIMENSION_FIELD_MAP.get(dimension, []):
            if label not in fields:
                fields.append(label)
    return fields


def build_extracted_data(gift_ids, profile_data, gift_context):
    """把人工确认的礼物 ID、结构化画像与送礼条件转换为 core 输入结构。"""
    gift_ids = list(gift_ids or [])
    if len(gift_ids) < 2:
        raise ValueError("至少需要选择 2 个礼物（来自资料库）。")

    gift_items = catalog.get_items_by_ids(gift_ids, CATALOG)
    if len(gift_items) < 2:
        raise ValueError("至少需要选择 2 个礼物（来自资料库）。")

    profile = {}
    for field, label in profile_core.PROFILE_FIELDS.items():
        values = profile_data.get(field) or []
        if not isinstance(values, (list, tuple)):
            raise ValueError(f"画像字段【{label}】应为列表，当前为 {type(values).__name__}。")
        cleaned = []
        for item in values:
            text = str(item).strip()
            if text:
                cleaned.append(text)
        profile[field] = cleaned

    budget_raw = gift_context.get("budget_max")
    if budget_raw in (None, ""):
        budget_max = None
    else:
        try:
            budget_max = int(budget_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"预算上限格式非法：{budget_raw!r}，请填写整数。") from exc
        if budget_max < 0:
            raise ValueError(f"预算上限不能为负数：{budget_max}。")
        if budget_max == 0:
            budget_max = None

    budget_min = 0 if budget_max is not None else None

    taboos_raw = gift_context.get("taboos") or []
    if isinstance(taboos_raw, str):
        taboos_raw = profile_core.split_list_text(taboos_raw)
    taboo_list = []
    for item in taboos_raw:
        text = str(item).strip()
        if text:
            taboo_list.append(text)

    context = {
        "relationship": str(gift_context.get("relationship") or "").strip(),
        "occasion": str(gift_context.get("occasion") or "").strip(),
        "budget_max": budget_max,
        "priority": str(gift_context.get("priority") or "").strip(),
        "taboos": taboo_list,
    }

    names = [item["name"] for item in gift_items]
    return {
        "raw_gifts": "，".join(names),
        "gift_list": names,
        "gift_items": gift_items,
        "gift_ids": [item["id"] for item in gift_items],
        "unmatched_gifts": list(st.session_state.unmatched_gifts),
        "profile": profile,
        "gift_context": context,
        "profile_notes": [],
        # 兼容键：仅用于兜底展示，评价端与引擎端读取结构化 profile
        "raw_profile": profile_core.profile_to_report_line(profile, context),
        "raw_budget": str(budget_max) if budget_max is not None else "无",
        "raw_taboo": "，".join(taboo_list) if taboo_list else "无",
        "budget_min": budget_min,
        "budget_max": budget_max,
        "taboo_list": taboo_list,
    }


def price_display(price):
    return "待确认" if price is None else f"{price} 元"


def render_gift_card(item, result, rank=None):
    gift_id = item["id"]
    gift = item["gift"]
    title = (
        f"第 {rank + 1} 名｜{gift}（{gift_id}）" if rank is not None
        else f"{gift}（{gift_id}）"
    )
    with st.container(border=True):
        st.subheader(title)
        columns = st.columns(3)
        columns[0].metric("综合推荐评分", f"{item['total']:g}/100")
        columns[1].metric("核心分（兴趣匹配）", item["core_score"])
        columns[2].metric("预估价格", price_display(item["price"]))

        st.markdown(f"**推荐理由**：{result['reasons'].get(gift_id, '（模型未提供理由）')}")

        with st.expander("查看维度得分与依据"):
            evidence_record = (result.get("evidence_status") or {}).get(gift_id)
            if evidence_record:
                st.dataframe(
                    [
                        {
                            "维度": dimension,
                            "分数": detail["score"],
                            "画像依据": detail["profile_evidence"] or "无",
                            "商品依据": detail["gift_evidence"] or "无",
                        }
                        for dimension, detail in evidence_record["dimensions"].items()
                    ],
                    width="stretch",
                    hide_index=True,
                )
                st.caption(
                    "编号与原文匹配无法识别否定语义，请人工核对理由是否合理。"
                )
            st.markdown(f"**计算推导**：`{item['formula']}`")
            st.caption(
                "价格来自资料库，AI 只打分；核心分=兴趣匹配原始分，不随送礼目标权重变化。"
            )


def render_price_unknown_card(item, result):
    with st.expander(f"{item['gift']}（{item['id']}）｜价格待确认", expanded=False):
        columns = st.columns(2)
        columns[0].metric("综合推荐评分", f"{item['total']:g}/100")
        columns[1].metric("核心分（兴趣匹配）", item["core_score"])
        st.markdown(
            f"**推荐理由**：{result['reasons'].get(item['id'], '（模型未提供理由）')}"
        )


def render_warnings(result):
    """按分组展示异常与警告，默认收起，避免大段警告堆叠。"""
    name_by_id = result.get("name_by_id", {})
    taboo_unknown = set(result.get("taboo_unknown_ids") or [])
    reasons = result.get("interception_reasons", {})

    intercepted = [
        f"礼物【{name_by_id.get(gift_id, gift_id)}（{gift_id}）】："
        f"{reasons.get(gift_id, '具体原因缺失，请重新评估')}"
        for gift_id in result["removed"]
        if gift_id not in taboo_unknown
    ]
    taboo_pending = [
        f"礼物【{name_by_id.get(gift_id, gift_id)}（{gift_id}）】："
        f"{reasons.get(gift_id, '资料不足')}；补齐材质/成分后可重新评估"
        for gift_id in result["removed"]
        if gift_id in taboo_unknown
    ]
    price_lines = result.get("price_warning_details") or [
        f"礼物【{gift}】价格待确认，未进行预算拦截。"
        for gift in result["price_warnings"]
    ]
    info_lines = []
    for record in result.get("info_insufficient", []):
        known_text = "、".join(
            f"{dim} {score}" for dim, score in record["known_scores"].items()
        ) or "无"
        info_lines.append(
            f"礼物【{record['name']}（{record['id']}）】缺少维度"
            f"【{'、'.join(record['unknown_dimensions'])}】评分；已知维度：{known_text}。"
            f"请补充画像后重新评估。"
        )
    evidence_lines = []
    for record in result.get("evidence_unverified", []):
        failed = "、".join(
            f"{dim}（{detail['status']}）"
            for dim, detail in record["dimensions"].items()
            if detail["status"] != "通过"
        )
        evidence_lines.append(
            f"礼物【{record['name']}（{record['id']}）】：{failed}；请人工核对或补评。"
        )
    score_lines = []
    for gift, dimension, reason in result["score_warnings"]:
        dimension_text = f"维度【{dimension}】" if dimension != "整件" else "整件"
        score_lines.append(
            f"礼物【{gift}】{dimension_text}：{reason}（不补分，不参与排名）。"
        )
    for record in result.get("invalid_scoring", []):
        score_lines.append(
            f"礼物【{record['name']}（{record['id']}）】："
            + "；".join(record["reasons"])
            + "（整件不参与排名）"
        )
    for gift, reason in result["reason_warnings"]:
        score_lines.append(f"礼物【{gift}】推荐理由：{reason}")

    groups = [
        ("拦截", intercepted),
        ("价格待确认", price_lines),
        ("信息不足", info_lines),
        ("评分无效", score_lines),
        ("证据待核对", evidence_lines),
        ("禁忌待确认", taboo_pending),
    ]
    total = sum(len(lines) for _, lines in groups)
    st.markdown(f"**异常与警告（{total} 条）**")
    if total == 0:
        st.success("未发现异常或警告。")
        return
    for label, lines in groups:
        if not lines:
            continue
        with st.expander(f"{label}（{len(lines)} 条）", expanded=False):
            for line in lines:
                st.markdown(f"- {line}")


def build_detail_rows(result):
    rows = []
    for rank, item in enumerate(result["results"], start=1):
        rows.append({
            "排名": str(rank),
            "ID": item["id"],
            "礼物名称": item["gift"],
            "预估价格": price_display(item["price"]),
            "状态": STATUS_LABELS.get(item["status"], item["status"]),
            "综合推荐评分": f"{item['total']:g}/100",
            "核心分（兴趣匹配）": str(item["core_score"]),
            "备注": "",
        })

    for item in result["price_unknown_recommendations"]:
        remark_parts = ["价格待确认，不参与排名"]
        rows.append({
            "排名": "-",
            "ID": item["id"],
            "礼物名称": item["gift"],
            "预估价格": "待确认",
            "状态": STATUS_LABELS.get(item["status"], item["status"]),
            "综合推荐评分": f"{item['total']:g}/100",
            "核心分（兴趣匹配）": str(item["core_score"]),
            "备注": "；".join(remark_parts),
        })

    for record in result.get("info_insufficient", []):
        known_text = "、".join(
            f"{dim} {score}" for dim, score in record["known_scores"].items()
        ) or "无"
        rows.append({
            "排名": "-",
            "ID": record["id"],
            "礼物名称": record["name"],
            "预估价格": price_display(result["prices"].get(record["id"])),
            "状态": STATUS_LABELS["info_insufficient"],
            "综合推荐评分": "-",
            "核心分（兴趣匹配）": "-",
            "备注": (
                f"未评分维度：{'、'.join(record['unknown_dimensions'])}"
                f"；已知维度：{known_text}（请补充画像后重新评估）"
            ),
        })

    for record in result.get("evidence_unverified", []):
        failed = "、".join(
            f"{dim}（{detail['status']}）"
            for dim, detail in record["dimensions"].items()
            if detail["status"] != "通过"
        )
        rows.append({
            "排名": "-",
            "ID": record["id"],
            "礼物名称": record["name"],
            "预估价格": price_display(result["prices"].get(record["id"])),
            "状态": STATUS_LABELS["evidence_unverified"],
            "综合推荐评分": "-",
            "核心分（兴趣匹配）": "-",
            "备注": f"证据待核对：{failed}（不参与排名）",
        })

    for record in result.get("invalid_scoring", []):
        rows.append({
            "排名": "-",
            "ID": record["id"],
            "礼物名称": record["name"],
            "预估价格": price_display(result["prices"].get(record["id"])),
            "状态": STATUS_LABELS["invalid_scoring"],
            "综合推荐评分": "-",
            "核心分（兴趣匹配）": "-",
            "备注": "；".join(record["reasons"]) + "（不补分，不参与排名）",
        })

    name_by_id = result.get("name_by_id", {})
    for gift_id in result["removed"]:
        status = result["status_map"].get(gift_id, "unknown")
        remark = result.get("interception_reasons", {}).get(gift_id, "具体原因缺失，请重新评估")
        if status == "taboo_unknown":
            remark += "；补齐材质/成分后可重新评估"
        rows.append({
            "排名": "-",
            "ID": gift_id,
            "礼物名称": name_by_id.get(gift_id, gift_id),
            "预估价格": price_display(result["prices"].get(gift_id)),
            "状态": STATUS_LABELS.get(status, status),
            "综合推荐评分": "-",
            "核心分（兴趣匹配）": "-",
            "备注": remark,
        })
    return rows


PAGES = ["输入需求", "校对条件", "推荐结果"]
PROFILE_MAIN_FIELDS = [
    field for field in profile_core.PROFILE_FIELDS if field not in ("dislikes", "unknown")
]

_budget_value = int(st.session_state.get("gc_budget_max", 0) or 0)
_budget_text = f"预算 {_budget_value}" if _budget_value else "预算未设"
_selected_ids = st.session_state.get("gift_ids_input", []) or []
_selected_count = sum(1 for gift_id in _selected_ids if gift_id in CATALOG_BY_ID)
_filled_count = sum(
    1 for field in profile_core.PROFILE_FIELDS if not is_profile_field_empty(field)
)
if st.session_state.ranking_result is not None and not st.session_state.conditions_modified:
    _status_text = "已生成"
elif st.session_state.conditions_modified:
    _status_text = "条件已修改"
elif st.session_state.parse_succeeded:
    _status_text = "待评估"
else:
    _status_text = "尚未解析"

with st.sidebar:
    st.markdown(
        '<div style="color:#ffffff;font-size:22px;font-weight:700;'
        'margin-bottom:18px;">礼物挑选助手</div>',
        unsafe_allow_html=True,
    )
    with st.container(key="sidebar_nav"):
        for page_label in PAGES:
            st.button(
                page_label,
                key=f"nav_{page_label}",
                type="primary" if st.session_state.active_page == page_label else "secondary",
                on_click=go_to,
                args=(page_label,),
                use_container_width=True,
            )
    with st.container(key="sidebar_status"):
        if not st.session_state.parse_succeeded:
            st.markdown("尚未解析")
        else:
            st.markdown(
                f"{_budget_text} · 已选 {_selected_count} 件<br>"
                f"目标 {st.session_state.get('gc_priority', '实用优先')} · 状态 {_status_text}",
                unsafe_allow_html=True,
            )

if CATALOG_ERROR:
    st.error(CATALOG_ERROR)


def profile_field_label(field):
    return profile_core.PROFILE_FIELDS.get(field) or profile_core.CONTEXT_FIELDS.get(field, field)


def missing_profile_labels():
    missing = []
    for field, label in profile_core.PROFILE_FIELDS.items():
        if is_profile_field_empty(field):
            missing.append(label)
    return missing


# 三个页面始终渲染（仅视觉隐藏非当前页），保证切换导航不丢已填输入
_page_keys = {"输入需求": "page_input", "校对条件": "page_review", "推荐结果": "page_result"}
_hide_css = "".join(
    f".st-key-{key} {{ display: none; }}"
    for page, key in _page_keys.items()
    if page != st.session_state.active_page
)
if _hide_css:
    st.markdown(f"<style>{_hide_css}</style>", unsafe_allow_html=True)

with st.container(key="page_input"):
        st.header("输入需求")
        st.text_area(
            "送礼需求",
            key="raw_input",
            height=150,
            placeholder=(
                "例如：送同学生日礼物，喜欢打游戏，已有满意键盘，经常背电脑，"
                "预算 300 元，候选机械键盘、电脑双肩包……"
            ),
        )
        if st.button("解析需求", type="primary"):
            st.session_state.parse_succeeded = False
            st.session_state.extracted_data = None
            st.session_state.ranking_result = None
            st.session_state.conditions_modified = False
            st.session_state.unmatched_gifts = []
            st.session_state.ambiguous_gifts = {}
            st.session_state.focus_field = ""
            if not st.session_state.raw_input.strip():
                st.error("请输入送礼需求后再解析。")
            else:
                try:
                    with st.spinner("正在解析需求……"):
                        extracted = extractor.extract_fields(st.session_state.raw_input)
                except Exception as exc:
                    st.error(f"解析失败：{exc}")
                else:
                    st.session_state.extracted_data = extracted
                    st.session_state.parse_succeeded = True
                    st.session_state.parse_notes = list(extracted.get("profile_notes", []))
                    matched_ids, unmatched, ambiguous = catalog.match_names_to_ids(
                        extracted["gift_list"], CATALOG
                    )
                    st.session_state.gift_ids_input = matched_ids
                    st.session_state.unmatched_gifts = unmatched
                    st.session_state.ambiguous_gifts = ambiguous
                    if "gifts_input" in st.session_state:
                        del st.session_state["gifts_input"]
                    for field in profile_core.PROFILE_FIELDS:
                        st.session_state[f"pi_{field}"] = "\n".join(
                            extracted["profile"].get(field) or []
                        )
                    context = extracted["gift_context"]
                    st.session_state.gc_relationship = context["relationship"]
                    st.session_state.gc_occasion = context["occasion"]
                    st.session_state.gc_budget_max = int(context["budget_max"] or 0)
                    priority_profile, _ = rubric.resolve_profile(context["priority"])
                    st.session_state.gc_priority = priority_profile
                    st.session_state.gc_taboos = "，".join(context["taboos"])
                    st.session_state.active_page = "校对条件"
                    st.rerun()


with st.container(key="page_review"):
        st.header("校对条件")
        if not st.session_state.parse_succeeded:
            st.info("请先在“输入需求”页解析需求。")
            st.button("返回输入需求", type="secondary", on_click=go_to, args=("输入需求",))
        else:
            if st.session_state.parse_notes:
                with st.expander(f"模型字段异常说明（{len(st.session_state.parse_notes)} 条）"):
                    for note in st.session_state.parse_notes:
                        st.warning(note)

            focus_field = st.session_state.get("focus_field", "")
            focus_is_profile = focus_field in profile_core.PROFILE_FIELDS
            focus_is_context = focus_field in profile_core.CONTEXT_FIELDS

            with st.container(key="card_gift"):
                st.markdown("### 礼物选择")
                extracted_data = st.session_state.extracted_data or {}
                if extracted_data.get("raw_gifts"):
                    st.caption(f"解析到的候选：{extracted_data['raw_gifts']}")
                match_notes = []
                if st.session_state.ambiguous_gifts:
                    match_notes.append(
                        "简称匹配到多件，请手动选择："
                        + "；".join(
                            f"{query}（{'、'.join(names)}）"
                            for query, names in st.session_state.ambiguous_gifts.items()
                        )
                    )
                if st.session_state.unmatched_gifts:
                    match_notes.append(
                        "未匹配到资料库：" + "、".join(st.session_state.unmatched_gifts)
                        + "（请手动选择对应礼物）"
                    )
                if match_notes:
                    st.caption("；".join(match_notes))
                st.multiselect(
                    "选择礼物（至少 2 件）",
                    options=[item["id"] for item in CATALOG],
                    format_func=lambda gift_id: format_gift_option(gift_id).replace(" ｜ ", " "),
                    key="gift_ids_input",
                    on_change=invalidate_recommendations,
                    help="只能从资料库选择；价格与 ID 均以资料库为准。",
                )
                selected_ids = st.session_state.gift_ids_input or []
                selected_items = [
                    CATALOG_BY_ID[gift_id] for gift_id in selected_ids if gift_id in CATALOG_BY_ID
                ]
                budget_now = int(st.session_state.get("gc_budget_max", 0) or 0)
                total_price = sum(item["price"] or 0 for item in selected_items)
                if budget_now:
                    evaluable = sum(
                        1 for item in selected_items
                        if item["price"] is not None and item["price"] <= budget_now
                    )
                    st.caption(
                        f"已选 {len(selected_items)} 件｜合计 {total_price} 元｜"
                        f"预算 {budget_now} 内可评估 {evaluable} 件"
                    )
                else:
                    priced = sum(1 for item in selected_items if item["price"] is not None)
                    st.caption(
                        f"已选 {len(selected_items)} 件｜合计 {total_price} 元｜"
                        f"预算未设，价格明确 {priced} 件"
                    )
                if selected_items:
                    with st.expander("查看已选礼物资料"):
                        st.dataframe(
                            [
                                {
                                    "ID": item["id"],
                                    "名称": item["name"],
                                    "价格": price_display(item["price"]),
                                    "类别": item["category"],
                                    "来源": item["source"],
                                }
                                for item in selected_items
                            ],
                            width="stretch",
                            hide_index=True,
                        )

            with st.container(key="card_profile"):
                title_col, pill_col = st.columns([4, 1])
                title_col.markdown("### 人物画像")
                pill_col.markdown(
                    f'<div style="text-align:right;"><span class="pill">画像 {_filled_count}/7</span></div>',
                    unsafe_allow_html=True,
                )
                if focus_is_profile:
                    st.caption(f"建议补充：{profile_field_label(focus_field)}")
                missing_labels = missing_profile_labels()
                with st.expander("缺少字段影响哪些维度"):
                    for dimension, labels in DIMENSION_FIELD_MAP.items():
                        empty_labels = [
                            label for label in labels
                            if label in missing_labels
                        ]
                        if empty_labels:
                            st.markdown(f"- {dimension}：缺 {'、'.join(empty_labels)}")
                    if not any(
                        label in missing_labels
                        for labels in DIMENSION_FIELD_MAP.values()
                        for label in labels
                    ):
                        st.markdown("- 当前缺少的字段不在四维度直接映射内")

                for start in range(0, len(PROFILE_MAIN_FIELDS), 2):
                    columns = st.columns(2)
                    for column, field in zip(columns, PROFILE_MAIN_FIELDS[start:start + 2]):
                        with column:
                            st.text_area(
                                profile_core.PROFILE_FIELDS[field],
                                key=f"pi_{field}",
                                height=68,
                                placeholder=PROFILE_PLACEHOLDERS[field],
                                on_change=invalidate_recommendations,
                            )
                with st.expander("更多画像信息（可选）"):
                    for field in ("dislikes", "unknown"):
                        st.text_area(
                            profile_core.PROFILE_FIELDS[field],
                            key=f"pi_{field}",
                            height=60,
                            placeholder=PROFILE_PLACEHOLDERS[field],
                            on_change=invalidate_recommendations,
                            help=PROFILE_HELP[field],
                        )

            with st.container(key="card_condition"):
                st.markdown("### 送礼条件")
                if focus_is_context:
                    st.caption(f"建议补充：{profile_field_label(focus_field)}")
                row1 = st.columns(3)
                with row1[0]:
                    st.text_input("关系", key="gc_relationship", on_change=invalidate_recommendations)
                with row1[1]:
                    st.text_input("场合", key="gc_occasion", on_change=invalidate_recommendations)
                with row1[2]:
                    st.text_input(
                        "明确禁忌",
                        key="gc_taboos",
                        on_change=invalidate_recommendations,
                        help="逗号分隔；留空表示尚未确认禁忌，不代表没有禁忌。",
                    )
                row2 = st.columns(2)
                with row2[0]:
                    st.number_input(
                        "预算上限（元）",
                        key="gc_budget_max",
                        min_value=0,
                        step=10,
                        on_change=invalidate_recommendations,
                        help="0 表示未设置预算上限。",
                    )
                with row2[1]:
                    st.selectbox(
                        "送礼目标",
                        options=list(rubric.WEIGHT_PROFILES.keys()),
                        key="gc_priority",
                        on_change=invalidate_recommendations,
                    )
                with st.expander("查看当前权重"):
                    active_profile, _ = rubric.resolve_profile(st.session_state.gc_priority)
                    active_weights = rubric.WEIGHT_PROFILES[active_profile]
                    for dimension, weight in active_weights.items():
                        st.markdown(f"- {dimension}：{weight}")
                    st.caption(f"{active_profile}，合计 100；综合推荐评分不是概率。")
                overlap = sorted(
                    set(profile_core.split_list_text(st.session_state.gc_taboos))
                    & set(profile_core.split_list_text(st.session_state.pi_dislikes))
                )
                if overlap:
                    st.caption(
                        "同时出现在一般不喜欢与明确禁忌："
                        + "、".join(overlap)
                        + "，当前按禁忌硬拦截。"
                    )

            if st.session_state.conditions_modified:
                st.warning("条件已修改，请重新评估。")
            if st.button("开始评估打分", type="primary"):
                st.session_state.ranking_result = None
                st.session_state.conditions_modified = False
                try:
                    profile_payload = {
                        field: profile_core.split_lines_to_list(st.session_state[f"pi_{field}"])
                        for field in profile_core.PROFILE_FIELDS
                    }
                    context_payload = {
                        "relationship": st.session_state.gc_relationship,
                        "occasion": st.session_state.gc_occasion,
                        "budget_max": st.session_state.gc_budget_max,
                        "priority": st.session_state.gc_priority,
                        "taboos": profile_core.split_list_text(st.session_state.gc_taboos),
                    }
                    current_data = build_extracted_data(
                        st.session_state.gift_ids_input,
                        profile_payload,
                        context_payload,
                    )
                    with st.spinner("正在评估、校验证据并排序，请稍候……"):
                        raw_llm_data = evaluator.evaluate_gifts(current_data)
                        ranking_result = engine.process_ranking(current_data, raw_llm_data)
                except Exception as exc:
                    st.error(
                        f"本次未完成评估：{exc}；已保留输入，请返回校对修改后重试。"
                    )
                else:
                    st.session_state.extracted_data = current_data
                    st.session_state.ranking_result = ranking_result
                    st.session_state.focus_field = ""
                    st.session_state.active_page = "推荐结果"
                    st.rerun()


with st.container(key="page_result"):
        st.header("推荐结果")
        result = st.session_state.ranking_result
        if result is None or st.session_state.conditions_modified:
            if st.session_state.conditions_modified:
                st.warning("条件已修改，请重新评估。")
            else:
                st.info("暂无评估结果，请先在校对条件页开始评估。")
            st.button("返回校对条件", type="secondary", on_click=go_to, args=("校对条件",))
        else:
            pending_count = (
                len(result["price_unknown_recommendations"])
                + len(result.get("info_insufficient", []))
                + len(result.get("evidence_unverified", []))
            )
            st.markdown(
                f"**可推荐 {len(result['results'])} 件｜待确认 {pending_count} 件｜"
                f"拦截 {len(result['removed'])} 件｜目标："
                f"{result.get('weight_profile', st.session_state.get('gc_priority', '实用优先'))}**"
            )
            action_left, action_mid, action_right = st.columns([1, 1, 4])
            with action_left:
                st.button(
                    "返回校对",
                    type="secondary",
                    on_click=go_to,
                    args=("校对条件",),
                    use_container_width=True,
                )
            with action_mid:
                st.download_button(
                    "下载报告",
                    data=result["md_report"],
                    file_name="礼物推荐报告.md",
                    mime="text/markdown",
                    use_container_width=True,
                )

            top_tab, detail_tab, blocked_tab = st.tabs([
                "推荐",
                "完整明细表",
                "被拦截与待确认",
            ])

            with top_tab:
                if result["top3"]:
                    for rank, item in enumerate(result["top3"]):
                        render_gift_card(item, result, rank)
                elif result.get("no_ranked_gifts"):
                    if result.get("no_ranked_reason") == "info_insufficient":
                        unknown_dimensions = []
                        for record in result.get("info_insufficient", []):
                            for dimension in record["unknown_dimensions"]:
                                if dimension not in unknown_dimensions:
                                    unknown_dimensions.append(dimension)
                        suggested_labels = fields_for_dimensions(unknown_dimensions)
                        st.warning(
                            "关键信息不足，暂不评分。"
                            + (
                                f"建议补充：{'、'.join(suggested_labels)}。"
                                if suggested_labels else ""
                            )
                        )
                        focus_key = next(
                            (
                                field for dimension in unknown_dimensions
                                for field in DIMENSION_FIELD_KEYS.get(dimension, [])
                            ),
                            "",
                        )
                        if focus_key:
                            st.button(
                                f"去补充{profile_field_label(focus_key)}",
                                type="primary",
                                on_click=go_fill,
                                args=(focus_key,),
                            )
                    elif result.get("no_ranked_reason") == "evidence_unverified":
                        st.warning("推荐依据待核对，暂不排名。请人工核对理由，或返回校对后重试。")
                        st.button(
                            "返回校对", type="secondary", on_click=go_to, args=("校对条件",)
                        )
                    else:
                        st.warning("所有候选评分不完整或非法，暂不排名。可返回校对核对条件后重试。")
                        st.button(
                            "返回校对", type="secondary", on_click=go_to, args=("校对条件",)
                        )
                else:
                    st.info("暂无价格明确且通过预算、禁忌筛选的礼物。可返回校对调整预算或禁忌。")

                if result["price_unknown_recommendations"]:
                    st.markdown("#### 待确认价格（不参与排名）")
                    for item in result["price_unknown_recommendations"]:
                        render_price_unknown_card(item, result)

                if result.get("info_insufficient"):
                    st.markdown("#### 信息不足（暂不评分）")
                    for record in result["info_insufficient"]:
                        with st.expander(
                            f"{record['name']}（{record['id']}）｜信息不足", expanded=False
                        ):
                            st.markdown(
                                f"**未评分维度**：{'、'.join(record['unknown_dimensions'])}"
                            )
                            if record["known_scores"]:
                                for dim, score in record["known_scores"].items():
                                    st.markdown(f"- {dim}：{score}")
                            else:
                                st.markdown("**已知维度得分**：无")
                            suggested_fields = fields_for_dimensions(
                                record["unknown_dimensions"]
                            )
                            if suggested_fields:
                                st.caption(
                                    f"可补充【{'】【'.join(suggested_fields)}】后重新评估。"
                                )

                if result.get("evidence_unverified"):
                    st.markdown("#### 证据待核对（未参与排名）")
                    for record in result["evidence_unverified"]:
                        with st.expander(
                            f"{record['name']}（{record['id']}）｜证据待核对", expanded=False
                        ):
                            for dim, detail in record["dimensions"].items():
                                st.markdown(
                                    f"- **{dim}（{detail['score']}）**：{detail['status']} ｜ "
                                    f"画像 `{detail['profile_evidence'] or '无'}` ｜ "
                                    f"商品 `{detail['gift_evidence'] or '无'}`"
                                )

            with detail_tab:
                st.dataframe(build_detail_rows(result), width="stretch", hide_index=True)

            with blocked_tab:
                intercepted_ids = [
                    gift_id for gift_id in result["removed"]
                    if result["status_map"].get(gift_id) != "taboo_unknown"
                ]
                pending_ids = [
                    gift_id for gift_id in result["removed"]
                    if result["status_map"].get(gift_id) == "taboo_unknown"
                ]

                def blocked_row(gift_id):
                    status = result["status_map"].get(gift_id, "unknown")
                    reason = result.get("interception_reasons", {}).get(
                        gift_id, "具体原因缺失，请重新评估"
                    )
                    if status == "taboo_unknown":
                        reason += "；补齐材质/成分后可重新评估"
                    return {
                        "ID": gift_id,
                        "礼物名称": result.get("name_by_id", {}).get(gift_id, gift_id),
                        "状态": STATUS_LABELS.get(status, status),
                        "拦截原因": reason,
                        "预估价格": price_display(result["prices"].get(gift_id)),
                        "模型理由": result["reasons"].get(gift_id, "（模型未提供理由）"),
                    }

                st.markdown("#### 已拦截")
                if intercepted_ids:
                    st.dataframe(
                        [blocked_row(gift_id) for gift_id in intercepted_ids],
                        width="stretch",
                        hide_index=True,
                    )
                else:
                    st.caption("没有被预算或禁忌拦截的礼物。")
                st.markdown("#### 禁忌待确认")
                if pending_ids:
                    st.dataframe(
                        [blocked_row(gift_id) for gift_id in pending_ids],
                        width="stretch",
                        hide_index=True,
                    )
                else:
                    st.caption("没有需要人工确认的禁忌项。")

            render_warnings(result)

            with st.expander("说明"):
                st.markdown(
                    "- 未知信息不等于 0 分；缺少维度时不会参与排名。\n"
                    "- 综合推荐评分不是概率；核心分=兴趣匹配原始分，不随送礼目标权重变化。\n"
                    "- 编号与原文匹配只能证明引用存在，无法识别否定语义，请人工核对理由是否合理。\n"
                    "- 禁忌按关键词命中，请人工复核语义/成分；资料缺材质时需人工确认。\n"
                    "- 资料库价格为模拟教学数据，请以实际购买页为准。"
                )
