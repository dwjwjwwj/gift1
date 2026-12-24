"""礼物挑选助手 Streamlit 网页版。"""
import streamlit as st

from core import catalog, engine, evaluator, extractor, rubric
from core import profile as profile_core


st.set_page_config(page_title="礼物挑选助手")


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

# T08：待补充问题（不自动填值，只做提示）
SUPPLEMENT_FIELDS = ("core_interests", "current_needs", "owned_items", "daily_habits")
SUPPLEMENT_QUESTIONS = {
    "core_interests": "平时喜欢做什么？",
    "current_needs": "现在有什么实际问题需要解决？",
    "owned_items": "有没有已经拥有、不想再收的东西？",
    "daily_habits": "平时有哪些固定场景或习惯？",
}
CONTEXT_SUPPLEMENT_QUESTIONS = {
    "relationship": "对方和你的关系？",
    "occasion": "这次是什么场合？",
}
# 维度 → 建议补充字段：键使用 rubric 的四维度名，避免残留旧维度名
DIMENSION_FIELD_MAP = {
    "兴趣匹配": ["核心兴趣", "其他兴趣"],
    "当前需求匹配": ["当前需求", "已有物品"],
    "日常实用性": ["日常习惯"],
    "送礼场合匹配": ["关系", "场合"],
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
st.session_state.setdefault("review_expanded", True)


def invalidate_recommendations():
    """人工条件发生变化时，立即作废旧推荐结果。"""
    st.session_state.ranking_result = None
    st.session_state.conditions_modified = True
    st.session_state.review_expanded = True


def toggle_review():
    """展开/收起人工校对区（仅界面状态）。"""
    st.session_state.review_expanded = not st.session_state.review_expanded


def format_gift_option(gift_id):
    item = CATALOG_BY_ID.get(gift_id)
    return catalog.format_option(item) if item else gift_id


def is_profile_field_empty(field):
    values = profile_core.split_list_text(st.session_state.get(f"pi_{field}", ""))
    return not values


def collect_supplement_hints():
    """按固定顺序收集空字段的补充建议，最多返回 2 条。"""
    hints = []
    for field in SUPPLEMENT_FIELDS:
        if is_profile_field_empty(field):
            label = profile_core.PROFILE_FIELDS[field]
            hints.append((label, SUPPLEMENT_QUESTIONS[field]))
    for field, question in CONTEXT_SUPPLEMENT_QUESTIONS.items():
        if not str(st.session_state.get(f"gc_{field}", "") or "").strip():
            label = profile_core.CONTEXT_FIELDS[field]
            hints.append((label, question))
    return hints[:2]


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


st.title("礼物挑选助手")
st.caption("先生成结构化画像并人工确认，再从资料库选择礼物开始评估。")

# 步骤条占位符放在顶部，解析/评估完成后再填充，保证当前步骤即时高亮
step_placeholder = st.empty()


def render_stepbar():
    current_step = 3 if (
        st.session_state.ranking_result is not None
        and not st.session_state.conditions_modified
    ) else (2 if st.session_state.parse_succeeded else 1)
    step_defs = [
        (1, "1 输入与解析"),
        (2, "2 人工校对"),
        (3, "3 评估与展示"),
    ]
    steps_html = "".join(
        f'<span class="step{" current" if number == current_step else ""}">{label}</span>'
        + ('<span class="arrow">→</span>' if number != 3 else "")
        for number, label in step_defs
    )
    step_placeholder.markdown(
        """
        <style>
        .stepbar { display: flex; align-items: center; gap: 6px; margin: 4px 0 14px; flex-wrap: wrap; }
        .stepbar .step { padding: 5px 12px; border: 1px solid #d9d9d9; border-radius: 6px;
                         color: #6b6b6b; font-size: 0.9rem; }
        .stepbar .step.current { background: #eef5ff; border-color: #4a90e2; border-left: 4px solid #4a90e2;
                                 color: #1c4e8a; font-weight: 600; }
        .stepbar .arrow { color: #9a9a9a; font-size: 0.85rem; }
        </style>
        <div class="stepbar">""" + steps_html + "</div>",
        unsafe_allow_html=True,
    )

if CATALOG_ERROR:
    st.error(CATALOG_ERROR)

st.header("1. 输入与解析")
raw_input = st.text_area(
    "送礼需求",
    key="raw_input",
    height=140,
    placeholder="例如：送同事小王，喜欢玩原神，候选机械键盘、电脑双肩包，预算500元以内……",
)

if st.button("解析需求", type="primary"):
    st.session_state.parse_succeeded = False
    st.session_state.extracted_data = None
    st.session_state.ranking_result = None
    st.session_state.conditions_modified = False
    st.session_state.unmatched_gifts = []

    if not raw_input.strip():
        st.error("请输入送礼需求后再解析。")
    else:
        try:
            with st.spinner("正在解析需求……"):
                extracted = extractor.extract_fields(raw_input)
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

            # T02：礼物清单改由资料库多选，旧自由文本 key 一并清理
            if "gifts_input" in st.session_state:
                del st.session_state["gifts_input"]

            profile_data = extracted["profile"]
            for field in profile_core.PROFILE_FIELDS:
                st.session_state[f"pi_{field}"] = "\n".join(profile_data.get(field) or [])

            context = extracted["gift_context"]
            st.session_state.gc_relationship = context["relationship"]
            st.session_state.gc_occasion = context["occasion"]
            st.session_state.gc_budget_max = int(context["budget_max"] or 0)
            priority_profile, _ = rubric.resolve_profile(context["priority"])
            st.session_state.gc_priority = priority_profile
            st.session_state.gc_taboos = "，".join(context["taboos"])
            st.session_state.review_expanded = True
            st.caption("解析成功，请核对下方画像与礼物选择。")

render_stepbar()

if st.session_state.parse_succeeded:
    st.header("2. 人工校对")
    st.caption("空数组表示“目前未记录”，不代表已确认没有；任一项修改后都需要重新评估。")

    st.button(
        "收起校对区" if st.session_state.review_expanded else "展开校对区",
        on_click=toggle_review,
        type="secondary",
    )
    if not st.session_state.review_expanded:
        # 仅视觉隐藏，控件仍保留在页面中，避免收起后丢失人工修改值
        st.markdown(
            "<style>.st-key-review_panel { display: none; }</style>",
            unsafe_allow_html=True,
        )
        st.caption("校对区已收起。点击“展开校对区”可修改画像、礼物选择或送礼条件。")

    with st.container(key="review_panel"):
        parsed_context = (st.session_state.extracted_data or {}).get("gift_context") or {}
        _, priority_note = rubric.resolve_profile(parsed_context.get("priority", ""))
        if priority_note:
            st.caption(priority_note.replace("未填写送礼目标", "送礼目标未填写"))

        if st.session_state.parse_notes:
            with st.expander("模型返回的字段异常说明", expanded=True):
                for note in st.session_state.parse_notes:
                    st.warning(note)

        supplement_hints = collect_supplement_hints()
        top_hint_labels = {label for label, _ in supplement_hints}
        if supplement_hints:
            st.info(
                "建议补充："
                + "；".join(
                    f"{question}（对应：{label}）" for label, question in supplement_hints
                )
            )

        st.subheader("礼物清单（来自资料库）")
        extracted_data = st.session_state.extracted_data or {}
        if extracted_data.get("raw_gifts"):
            st.caption(f"解析得到的候选礼物：{extracted_data['raw_gifts']}")
        match_notes = []
        if st.session_state.ambiguous_gifts:
            match_notes.append(
                "简称匹配到多件礼物，请手动选择："
                + "；".join(
                    f"{query}（匹配：{'、'.join(names)}）"
                    for query, names in st.session_state.ambiguous_gifts.items()
                )
            )
        if st.session_state.unmatched_gifts:
            match_notes.append(
                "以下候选未精确匹配到资料库，未自动选中，请手动选择对应礼物："
                + "、".join(st.session_state.unmatched_gifts)
            )
        if match_notes:
            st.warning("；".join(match_notes))

        st.multiselect(
            "选择礼物（至少 2 件）",
            options=[item["id"] for item in CATALOG],
            format_func=format_gift_option,
            key="gift_ids_input",
            on_change=invalidate_recommendations,
            help="只能从资料库选择；价格与 ID 均以资料库为准。",
        )

        selected_ids = st.session_state.gift_ids_input or []
        selected_items = [CATALOG_BY_ID[gid] for gid in selected_ids if gid in CATALOG_BY_ID]
        if selected_items:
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

        st.subheader("人物画像")
        profile_items = list(profile_core.PROFILE_FIELDS.items())
        for start in range(0, len(profile_items), 2):
            columns = st.columns(2)
            for column, (field, label) in zip(columns, profile_items[start:start + 2]):
                with column:
                    st.text_area(
                        label,
                        key=f"pi_{field}",
                        height=68,
                        on_change=invalidate_recommendations,
                        help=PROFILE_HELP[field],
                    )
                    if (
                        field in SUPPLEMENT_QUESTIONS
                        and is_profile_field_empty(field)
                        and label not in top_hint_labels
                    ):
                        st.caption(f"建议补充：{SUPPLEMENT_QUESTIONS[field]}")

        st.subheader("送礼条件")
        row1 = st.columns(3)
        with row1[0]:
            st.text_input("关系", key="gc_relationship", on_change=invalidate_recommendations)
            if (
                not str(st.session_state.get("gc_relationship", "") or "").strip()
                and "关系" not in top_hint_labels
            ):
                st.caption("建议补充：对方和你的关系？")
        with row1[1]:
            st.text_input("场合", key="gc_occasion", on_change=invalidate_recommendations)
            if (
                not str(st.session_state.get("gc_occasion", "") or "").strip()
                and "场合" not in top_hint_labels
            ):
                st.caption("建议补充：这次是什么场合？")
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
                help="0 表示未设置预算上限；设置后按该上限拦截超预算礼物。",
            )
        with row2[1]:
            st.selectbox(
                "送礼目标",
                options=list(rubric.WEIGHT_PROFILES.keys()),
                key="gc_priority",
                on_change=invalidate_recommendations,
                help="由程序按目标选择权重，AI 不参与心算。",
            )
            active_profile, _ = rubric.resolve_profile(st.session_state.gc_priority)
            active_weights = rubric.WEIGHT_PROFILES[active_profile]
            st.caption(
                f"当前权重（{active_profile}）："
                + " / ".join(f"{name} {weight}" for name, weight in active_weights.items())
                + "（合计 100）"
            )

        overlap = sorted(
            set(profile_core.split_list_text(st.session_state.gc_taboos))
            & set(profile_core.split_list_text(st.session_state.pi_dislikes))
        )
        if overlap:
            st.caption(
                "以下内容同时出现在“一般不喜欢”和“明确禁忌”："
                + "、".join(overlap)
                + "。当前按“明确禁忌”硬拦截，请确认是否要这样处理。"
            )

    if st.session_state.conditions_modified:
        st.warning("条件已修改，请重新点击开始评估")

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
                f"未能完成评估：{exc}；已保留你的输入，可重新点击“开始评估打分”。"
            )
        else:
            st.session_state.extracted_data = current_data
            st.session_state.ranking_result = ranking_result
            st.session_state.review_expanded = False
            # 结果生成后重跑一次，让校对区收起并让结果回到按钮下方
            st.rerun()

render_stepbar()

result = st.session_state.ranking_result
if result is not None and not st.session_state.conditions_modified:
    st.header("3. 评估与展示")
    st.markdown("**评估结果（已生成）**")
    st.divider()

    st.subheader("异常与警告")
    render_warnings(result)

    top_tab, detail_tab, blocked_tab = st.tabs([
        "Top 推荐",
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
                suggested_fields = fields_for_dimensions(unknown_dimensions)
                extra_hint = (
                    f"建议优先补充：{'、'.join(suggested_fields)}。" if suggested_fields else ""
                )
                st.warning(
                    "本次暂无可正式推荐的礼物：关键信息不足，暂不评分。"
                    "未知不等于 0 分，请补充画像后重新评估。" + extra_hint
                )
            elif result.get("no_ranked_reason") == "evidence_unverified":
                st.warning(
                    "本次暂无可正式推荐的礼物：推荐依据待核对或补评。"
                    "编号匹配不等于逻辑正确，请人工核对理由；"
                    "可展开校对区补充画像，或重新点击评估。"
                )
            else:
                st.warning(
                    "本次暂无可正式推荐的礼物：所有候选评分不完整或非法。"
                    "程序不补分、不伪造排名；可重新点击评估，或展开校对区核对条件。"
                )
        else:
            st.info(
                "暂无价格明确且通过预算、禁忌筛选的礼物。"
                "可展开校对区调整预算或禁忌、更换礼物后重新评估。"
            )

        if result["price_unknown_recommendations"]:
            st.subheader("待确认价格推荐（不参与正式排名）")
            st.caption("资料库缺少可靠价格，以下仅展示得分与理由，请人工核实。")
            for item in result["price_unknown_recommendations"]:
                render_price_unknown_card(item, result)

        if result.get("info_insufficient"):
            st.subheader("信息不足（暂不评分，未参与排名）")
            st.caption("未知不等于 0：以下仅展示已确认维度的分析，请补充画像后重新评估。")
            for record in result["info_insufficient"]:
                with st.expander(
                    f"{record['name']}（{record['id']}）｜信息不足", expanded=False
                ):
                    st.markdown(
                        f"**未评分维度**：{'、'.join(record['unknown_dimensions'])}"
                    )
                    if record["known_scores"]:
                        st.markdown("**已知维度得分**：")
                        for dim, score in record["known_scores"].items():
                            st.markdown(f"- {dim}：{score}")
                    else:
                        st.markdown("**已知维度得分**：无")
                    suggested_fields = fields_for_dimensions(record["unknown_dimensions"])
                    if suggested_fields:
                        st.caption(
                            f"可补充【{'】【'.join(suggested_fields)}】后重新评估"
                            f"（对应维度：{'、'.join(record['unknown_dimensions'])}）。"
                        )

        if result.get("evidence_unverified"):
            st.subheader("证据待核对（未参与排名）")
            st.caption(
                "编号与原文匹配只证明引用存在，无法识别否定语义（如“不喜欢打游戏”），"
                "请人工核对理由是否合理；必要时补评。"
            )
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

        st.subheader("已拦截")
        if intercepted_ids:
            st.dataframe(
                [blocked_row(gift_id) for gift_id in intercepted_ids],
                width="stretch",
                hide_index=True,
            )
        else:
            st.caption("没有被预算或禁忌拦截的礼物。")

        st.subheader("禁忌待确认")
        if pending_ids:
            st.dataframe(
                [blocked_row(gift_id) for gift_id in pending_ids],
                width="stretch",
                hide_index=True,
            )
        else:
            st.caption("没有需要人工确认的禁忌项。")

    st.download_button(
        "下载 Markdown 报告",
        data=result["md_report"],
        file_name="礼物推荐报告.md",
        mime="text/markdown",
    )
