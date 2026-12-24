"""纯 Python 礼物评估、拦截、排序与 Markdown 报告生成。"""
import re
from datetime import datetime

from . import evidence, rubric
from .profile import profile_to_report_line

# T07：禁忌匹配字段与“成分/材质类”禁忌关键词
TABOO_MATERIAL_HINTS = (
    "香水", "香精", "香料", "酒精", "海鲜", "坚果", "花生", "牛奶", "乳制品",
    "蛋", "麸质", "过敏", "成分", "材质", "皮革", "羊毛", "羽绒", "金属",
    "镍", "食品", "零食", "饮料", "酒", "染料", "荧光剂",
)
_NEGATION_PATTERN = re.compile(r"(无|不含|没有|未含|零)(添加|使用|含)?$")


def _taboo_field_hit(text, taboo):
    """字段内判断命中；紧跟“无/不含/没有”等否定词时视为不含，不拦截。"""
    normalized = str(text or "").strip().lower()
    target = str(taboo or "").strip().lower()
    if not normalized or not target or target not in normalized:
        return False
    index = normalized.find(target)
    prefix = normalized[max(0, index - 6):index]
    return not bool(_NEGATION_PATTERN.search(prefix))


def _is_material_taboo(taboo):
    return any(hint in taboo for hint in TABOO_MATERIAL_HINTS)


def process_ranking(extracted_data, raw_llm_data) -> dict:
    """根据人工确认的礼物资料、画像与模型评分完成本地计算，返回最终结果。"""
    raw_gifts = extracted_data["raw_gifts"]
    raw_budget = extracted_data["raw_budget"]
    raw_taboo = extracted_data["raw_taboo"]
    budget_min = extracted_data["budget_min"]
    budget_max = extracted_data["budget_max"]
    taboo_list = extracted_data["taboo_list"]

    # T02：礼物以资料库 ID 为主键；缺少资料时显式报错，不按名称静默回退
    gift_items = extracted_data.get("gift_items")
    if not gift_items:
        raise ValueError("缺少 gift_items，请先匹配资料库后再评估。")
    gift_ids = [item["id"] for item in gift_items]
    gift_names = {item["id"]: item["name"] for item in gift_items}

    # 主路径一律读取结构化画像；仅在没有结构化画像时回退旧的整段字符串
    structured_profile = extracted_data.get("profile")
    gift_context = extracted_data.get("gift_context") or {}
    if structured_profile is None:
        raw_profile = str(extracted_data.get("raw_profile") or "").strip() or "无特殊描述"
        profile_report_text = raw_profile
    else:
        profile_report_text = profile_to_report_line(structured_profile, gift_context)

    data = raw_llm_data
    if not isinstance(data, dict):
        raise ValueError("评分结果无法解析：顶层应为 JSON 对象。")

    # T05：维度固定；权重按送礼目标选择并严格校验（模型返回的 dimensions 一律忽略）
    priority = gift_context.get("priority", "")
    weight_profile, priority_note = rubric.resolve_profile(priority)
    weights = rubric.validate_weights(rubric.WEIGHT_PROFILES[weight_profile])
    rubric.validate_dimensions(rubric.DIMENSIONS)
    dimensions = [
        {"name": dim["name"], "weight": weights[dim["name"]], "category": dim["category"]}
        for dim in rubric.DIMENSIONS
    ]

    scores_raw = data.get("scores")
    if not isinstance(scores_raw, dict):
        raise ValueError("评分结果无法解析：scores 应为以礼物 ID 为键的对象。")

    reasons_raw = data.get("reasons")
    if not isinstance(reasons_raw, dict):
        raise ValueError("评分结果无法解析：reasons 应为以礼物 ID 为键的对象。")

    if len(set(gift_ids)) != len(gift_ids):
        duplicated = sorted({gid for gid in gift_ids if gift_ids.count(gid) > 1})
        raise ValueError(f"礼物 ID 重复：{duplicated}")

    greeting = data.get("greeting", "愿这份礼物，让 TA 感受到你的用心。")
    advice = data.get("advice", "用心挑选的礼物，在对方最放松的时刻呈上，就是最好的时机。")

    # ========================================================================
    # 价格来源：只读取资料库；资料库缺价 → 价格待确认
    # ========================================================================
    prices = {}        # gift_id -> int 或 None("待确认")
    price_warnings = []  # 价格待确认的礼物名列表
    price_warning_details = []  # 展示层直接使用的完整价格警告
    item_by_id = {item["id"]: item for item in gift_items}

    for item in gift_items:
        gift_id = item["id"]
        price = item.get("price")
        if price is None:
            prices[gift_id] = None
            price_warnings.append(item["name"])
            price_warning_details.append(
                f"礼物【{item['name']}（{gift_id}）】在资料库中没有可靠价格，"
                f"已标记为价格待确认，不参与正式排名。"
            )
        else:
            prices[gift_id] = int(price)

    # ========================================================================
    # T04：固定四维度评分校验（未知先识别，不转 0/60）
    #   - null / 类型非法 / 非档位值 → 评分无效
    #   - 维度缺失（未评分）→ 评分无效，不视为未知
    #   - 非法值优先于未知：同件既有 unknown 又有非法值 → 判评分无效
    #   - 无非法值但存在 "unknown" → 整件信息不足，保留 known_scores 供展示
    # ========================================================================
    dimension_names = [d["name"] for d in dimensions]
    scores = {}          # gift_id -> {dim_name: score}，仅保存四维度完整合法的礼物
    score_warnings = []   # [(gift_name, dim_name, reason)]
    invalid_scoring = []  # [{"id", "name", "reasons"}]
    invalid_names = set()  # 评分无效的礼物名
    info_insufficient = []  # [{"id", "name", "unknown_dimensions", "known_scores"}]
    info_names = set()      # 信息不足的礼物名
    allowed_scores = rubric.SCORE_LEVELS

    for gift_id in gift_ids:
        gift_name = gift_names[gift_id]
        gift_scores = {}
        unknown_dimensions = []
        problems = []  # [(dim_name 或 "整件", 原因)]

        raw_gift_scores = scores_raw.get(gift_id)
        if not isinstance(raw_gift_scores, dict):
            problems.append(("整件", "scores 条目缺失或格式错误，整件礼物没有评分"))
        else:
            for dn in dimension_names:
                if dn not in raw_gift_scores:
                    problems.append((dn, "未评分"))
                    continue
                raw_dim_score = raw_gift_scores[dn]
                if isinstance(raw_dim_score, str) and raw_dim_score.strip().lower() == rubric.UNKNOWN:
                    unknown_dimensions.append(dn)
                    continue
                if raw_dim_score is None:
                    problems.append((dn, "分值为 null"))
                elif isinstance(raw_dim_score, bool) or not isinstance(raw_dim_score, (int, float)):
                    problems.append((dn, f"分值类型非法（{type(raw_dim_score).__name__}）"))
                elif raw_dim_score not in allowed_scores:
                    problems.append(
                        (dn, f"分值 {raw_dim_score} 非法，仅允许 0/40/60/80/100 或 unknown")
                    )
                else:
                    gift_scores[dn] = int(raw_dim_score)

        if problems:
            invalid_names.add(gift_name)
            invalid_scoring.append({
                "id": gift_id,
                "name": gift_name,
                "reasons": [
                    f"维度【{dn}】{message}" if dn != "整件" else message
                    for dn, message in problems
                ],
            })
            for dn, message in problems:
                score_warnings.append((gift_name, dn, message))
            continue

        if unknown_dimensions:
            info_names.add(gift_name)
            info_insufficient.append({
                "id": gift_id,
                "name": gift_name,
                "unknown_dimensions": unknown_dimensions,
                "known_scores": {
                    dn: gift_scores[dn] for dn in dimension_names if dn in gift_scores
                },
            })
            continue

        scores[gift_id] = gift_scores

    # ========================================================================
    # 推荐理由溯源检查
    # ========================================================================
    reasons = {}       # gift_id -> 理由文本
    reason_warnings = []

    for gift_id in gift_ids:
        gift_name = gift_names[gift_id]
        raw_reason = reasons_raw.get(gift_id)
        if raw_reason is None or not isinstance(raw_reason, str) or not raw_reason.strip():
            reasons[gift_id] = "（模型未提供理由）"
            reason_warnings.append((gift_name, "理由缺失或为空"))
        else:
            reasons[gift_id] = raw_reason.strip()
            # 关键词检查：应包含 "因为" 和至少一个溯源相关词
            reason_text = reasons[gift_id]
            has_yinwei = "因为" in reason_text
            has_someone = any(k in reason_text for k in ["TA", "他", "她"])
            has_wupin = "这款" in reason_text or "这个" in reason_text
            has_jiazhi = any(k in reason_text for k in ["能", "可以", "带来", "让"])
            if not (has_yinwei and has_someone and (has_wupin or has_jiazhi)):
                reason_warnings.append((gift_name, "理由未采用溯源格式"))

    # ========================================================================
    # T06：逐维度证据校验（编号 + 原文，不做共同汉字匹配）
    #   - 仅对评分完整合法的礼物校验；unknown 维度已进入信息不足，不在此校验
    #   - 任一维度失败 → 整件“证据待核对”，不参与排名；保留逐维度通过/失败
    # ========================================================================
    profile_facts = evidence.build_profile_facts(structured_profile or {}, gift_context)
    gift_facts_map = evidence.build_gift_facts_map(gift_items)
    raw_evidence = data.get("evidence")
    evidence_map = raw_evidence if isinstance(raw_evidence, dict) else {}

    evidence_status = {}
    evidence_unverified = []
    for gift_id in gift_ids:
        if gift_id not in scores:
            continue
        record = evidence.validate_evidence(
            scores[gift_id],
            evidence_map.get(gift_id),
            profile_facts,
            gift_facts_map[gift_id],
        )
        evidence_status[gift_id] = record
        if not record["ok"]:
            evidence_unverified.append({
                "id": gift_id,
                "name": gift_names[gift_id],
                "dimensions": record["dimensions"],
            })
    evidence_failed_ids = {record["id"] for record in evidence_unverified}

    # ========================================================================
    # A. 一票否决（T07：名称/类别/特点/材质匹配，支持“无/不含”否定写法）
    #    资料缺材质且禁忌涉及成分/材质 → 禁忌待确认，不排名
    # ========================================================================
    status_map = {}  # gift_id -> "ok" / "budget_exceed" / "taboo" / "taboo_unknown" / "price_unknown"
    removed = []
    interception_reasons = {}  # gift_id -> 具体拦截原因
    taboo_unknown_ids = []

    for gift_id in gift_ids:
        item = item_by_id[gift_id]
        fields = [
            ("名称", item.get("name") or ""),
            ("类别", item.get("category") or ""),
            ("特点", "，".join(item.get("features") or [])),
            ("材质", "，".join(item.get("materials") or [])),
        ]
        hits = {}  # taboo -> [field labels]
        for raw_taboo in taboo_list:
            taboo = str(raw_taboo).strip()
            if not taboo:
                continue
            labels = [
                label for label, text in fields if _taboo_field_hit(text, taboo)
            ]
            if labels:
                hits[taboo] = labels

        if hits:
            status_map[gift_id] = "taboo"
            removed.append(gift_id)
            parts = [
                f"{'、'.join(labels)}包含禁忌词‘{taboo}’"
                for taboo, labels in hits.items()
            ]
            interception_reasons[gift_id] = (
                "因为" + "；".join(parts) + "被拦截（按关键词命中，请人工复核语义/成分）"
            )
            continue

        missing_materials = not (item.get("materials") or [])
        material_taboos = [
            str(taboo).strip() for taboo in taboo_list
            if str(taboo).strip() and _is_material_taboo(str(taboo))
        ]
        if missing_materials and material_taboos:
            status_map[gift_id] = "taboo_unknown"
            removed.append(gift_id)
            taboo_unknown_ids.append(gift_id)
            taboo_text = "、".join(f"‘{t}’" for t in material_taboos)
            interception_reasons[gift_id] = (
                f"资料未提供材质/成分，无法确认是否含禁忌词{taboo_text}，请人工确认"
            )

    # ========================================================================
    # B. 预算拦截（价格为 None 的礼物跳过预算拦截，标记待确认）
    #    price > budget_max 排除；等号允许进入评价（沿用原规则）
    # ========================================================================
    for gift_id in gift_ids:
        if gift_id in removed:
            continue
        price = prices[gift_id]
        if price is None:
            status_map[gift_id] = "price_unknown"
            continue

        out_of_budget = False
        interception_details = []
        if budget_min is not None and price < budget_min:
            out_of_budget = True
            interception_details.append(f"价格 {price} 元低于下限 {budget_min} 元")
        if budget_max is not None and price > budget_max:
            out_of_budget = True
            interception_details.append(f"价格 {price} 元超出上限 {budget_max} 元")
        if out_of_budget:
            status_map[gift_id] = "budget_exceed"
            removed.append(gift_id)
            interception_reasons[gift_id] = "；".join(interception_details)

    # ========================================================================
    # 权重：已按送礼目标校验为合计 100，不再做自动归一化
    # ========================================================================
    total_weight = sum(d["weight"] for d in dimensions)

    core_dimensions = [d for d in dimensions if d.get("category") == "核心爱好"]
    core_total_weight = sum(float(d["weight"]) for d in core_dimensions)

    # ========================================================================
    # Python 端计算加权总分
    #   ranked_ids：评分完整合法、未拦截、价格明确 → 正式排名
    #   unknown_price_ids：评分完整合法、价格待确认 → 仅展示，不排名
    #   评分无效的礼物既不入排名，也不入价格待确认区
    # ========================================================================
    active_ids = [gid for gid in gift_ids if gid not in removed]
    if not active_ids:
        raise ValueError("所有礼物都被预算、禁忌拦截或需人工确认，无法生成推荐。请调整预算、禁忌或补充资料。")

    ranked_ids = [
        gid for gid in active_ids
        if gid in scores and gid not in evidence_failed_ids and prices[gid] is not None
    ]
    unknown_price_ids = [
        gid for gid in active_ids
        if gid in scores and gid not in evidence_failed_ids and prices[gid] is None
    ]
    no_ranked_gifts = not ranked_ids and not unknown_price_ids
    if not no_ranked_gifts:
        no_ranked_reason = None
    elif info_insufficient:
        no_ranked_reason = "info_insufficient"
    elif evidence_unverified:
        no_ranked_reason = "evidence_unverified"
    else:
        no_ranked_reason = "invalid_scoring"

    def build_metric(gift_id):
        dim_scores = scores[gift_id]
        total = 0.0
        formula_parts = []
        for dim in dimensions:
            w = dim["weight"]
            s = dim_scores[dim["name"]]
            total += w * s
            formula_parts.append(f"{dim['name']}({w}%)×{s}")
        total = round(total / 100.0, 2)
        if core_total_weight > 0:
            core_score = sum(
                float(dim["weight"]) * dim_scores[dim["name"]]
                for dim in core_dimensions
            ) / core_total_weight
            core_score = round(core_score, 2)
        else:
            # 没有可用的核心爱好权重时，以总分作为同分排序依据
            core_score = total
        return {
            "id": gift_id,
            "gift": gift_names[gift_id],
            "total": total,
            "core_score": core_score,
            "formula": " + ".join(formula_parts) + f" = {total}%",
            "price": prices[gift_id],
            "status": status_map.get(gift_id, "ok"),
            "incomplete": False,
        }

    # 同分排序：总分 → 核心分 → 礼物 ID 升序（固定口径，避免 T05 改权重后顺序漂移）
    results = sorted(
        (build_metric(gid) for gid in ranked_ids),
        key=lambda x: (-x["total"], -x["core_score"], x["id"]),
    )
    price_unknown_recommendations = sorted(
        (build_metric(gid) for gid in unknown_price_ids),
        key=lambda x: (x["total"], x["core_score"]),
        reverse=True,
    )

    # ========================================================================
    # 生成 Markdown 报告
    # ========================================================================
    top3 = results[:3]
    rank_emojis = ["🥇", "🥈", "🥉"]

    # 明细表：正式排名 -> 待确认价格 -> 被拦截
    all_for_table = []
    for r in results:
        all_for_table.append({**r, "rankable": True})
    for r in price_unknown_recommendations:
        all_for_table.append({**r, "rankable": False})
    for record in info_insufficient:
        known_text = "、".join(
            f"{dim} {score}" for dim, score in record["known_scores"].items()
        ) or "无"
        all_for_table.append({
            "id": record["id"],
            "gift": record["name"],
            "total": "-",
            "core_score": 0,
            "formula": "-",
            "price": prices.get(record["id"]),
            "status": "info_insufficient",
            "incomplete": False,
            "info_reason": (
                f"未评分维度：{'、'.join(record['unknown_dimensions'])}"
                f"；已知维度：{known_text}"
            ),
            "rankable": False,
        })
    for record in evidence_unverified:
        failed = "、".join(
            f"{dn}（{detail['status']}）"
            for dn, detail in record["dimensions"].items()
            if detail["status"] != "通过"
        )
        all_for_table.append({
            "id": record["id"],
            "gift": record["name"],
            "total": "-",
            "core_score": 0,
            "formula": "-",
            "price": prices.get(record["id"]),
            "status": "evidence_unverified",
            "incomplete": False,
            "evidence_reason": f"证据待核对：{failed}",
            "rankable": False,
        })
    for record in invalid_scoring:
        all_for_table.append({
            "id": record["id"],
            "gift": record["name"],
            "total": "-",
            "core_score": 0,
            "formula": "-",
            "price": prices.get(record["id"]),
            "status": "invalid_scoring",
            "incomplete": False,
            "invalid_reason": "；".join(record["reasons"]),
            "rankable": False,
        })
    for gift_id in removed:
        all_for_table.append({
            "id": gift_id,
            "gift": gift_names[gift_id],
            "total": "-",
            "core_score": 0,
            "formula": "-",
            "price": prices.get(gift_id),
            "status": status_map.get(gift_id, "unknown"),
            "incomplete": False,
            "intercept_reason": interception_reasons.get(gift_id, ""),
            "rankable": False,
        })

    status_icon = {
        "ok": "✅",
        "price_unknown": "⚠️ 价格待确认",
        "budget_exceed": "⚠️ 预算超支",
        "taboo": "⛔ 避雷",
        "taboo_unknown": "❓ 禁忌待确认",
        "invalid_scoring": "⚠️ 评分无效",
        "info_insufficient": "⚠️ 信息不足",
        "evidence_unverified": "⚠️ 证据待核对",
        "unknown": "❓",
    }

    lines = []
    lines.append("# 🎁 礼物推荐报告")
    lines.append("")
    lines.append(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"> 收礼人画像：{profile_report_text}")
    budget_str = f"{budget_min or 0} - {budget_max}" if (budget_min is not None or budget_max is not None) else "无限制"
    lines.append(f"> 预算范围：{budget_str} 元")
    if taboo_list:
        lines.append(f"> 禁忌词：{', '.join(taboo_list)}")
    weight_text = (
        f"兴趣{weights['兴趣匹配']:g} / 当前需求{weights['当前需求匹配']:g} / "
        f"日常实用{weights['日常实用性']:g} / 送礼场合{weights['送礼场合匹配']:g}"
    )
    lines.append(f"> 送礼目标：{weight_profile}（权重 {weight_text}，合计 100）")
    if priority_note:
        lines.append(f"> 送礼目标说明：{priority_note}")
    lines.append(f"> 权重合计校验：{round(total_weight, 2):g}（由程序校验，不自动归一化）")
    lines.append(f"> 价格来源：礼物资料库 data/gifts.json（AI 不参与估价）")
    lines.append(
        f"> 通过筛选礼物数：{len(ranked_ids)} / {len(gift_ids)}"
        f"（价格待确认 {len(unknown_price_ids)} 件，"
        f"信息不足 {len(info_insufficient)} 件，证据待核对 {len(evidence_unverified)} 件，"
        f"评分无效 {len(invalid_scoring)} 件）"
    )

    # 汇总提示
    if price_warnings:
        lines.append(f"> ⚠️ 价格待确认礼物：{', '.join(price_warnings)}（不参与正式排名）")
    if info_insufficient:
        lines.append(
            f"> ⚠️ 信息不足礼物：{', '.join(sorted(info_names))}"
            f"（暂不评分，请补充画像后重新评估）"
        )
    if evidence_unverified:
        lines.append(
            f"> ⚠️ 证据待核对礼物：{', '.join(sorted(r['name'] for r in evidence_unverified))}"
            f"（未参与排名，请人工核对或补评）"
        )
    if taboo_unknown_ids:
        lines.append(
            f"> ❓ 禁忌待确认礼物：{', '.join(gift_names[gid] for gid in taboo_unknown_ids)}"
            f"（资料缺材质/成分，请人工确认）"
        )
    if invalid_scoring:
        lines.append(
            f"> ⚠️ 评分无效礼物：{', '.join(sorted(invalid_names))}"
            f"（不补分，不参与排名；可重新评估或人工核对）"
        )
    lines.append("")
    lines.append("---")
    lines.append("")

    # === 计算与校验说明 ===
    lines.append("### 📝 计算与校验说明")
    lines.append("")
    lines.append(f"- **送礼目标权重（{weight_profile}）**：{weight_text}（合计 100，由程序校验，不自动归一化）。")
    lines.append("- **综合评分公式**：综合推荐评分 = Σ(维度分 × 对应权重) / 100；满分 100，不是概率值。")
    lines.append("- **核心分口径**：核心分 = 兴趣匹配原始分，不随送礼目标权重变化；排序依次按综合评分、核心分降序，再按礼物 ID 升序。")
    lines.append("- **排序规则**：仅评分完整合法且价格明确的礼物进入正式排名；信息不足、评分无效、价格待确认均不排名。")
    lines.append("- **价格来源**：全部取自 data/gifts.json，AI 只打分、不估价。")
    lines.append("- **评分校验**：每维度只能是 0/40/60/80/100 或 unknown；null、维度缺失、非法值一律不补分。")
    lines.append("- **未知规则**：unknown 表示信息不足，不等于 0 或 60 分；任一维度未知时整件暂不评分，仅展示已知维度分析。")
    lines.append("- **证据校验**：每个维度必须引用画像编号与商品编号并附原文；任一维度失败则整件待核对、不排名。")
    lines.append("- **证据局限**：编号与原文匹配只证明引用存在，不证明推荐逻辑正确（也无法识别“不喜欢…”这类否定改写）；请人工核对理由是否合理。")
    lines.append("- **禁忌匹配**：检查名称、类别、特点、材质，支持“无/不含/没有+禁忌词”的否定写法；资料缺材质且禁忌涉及成分/材质时标记待确认、不排名。")
    lines.append("- **禁忌局限**：关键词匹配无法完全理解语义（如“香水柠檬茶”可能误判），请人工复核。")
    lines.append("")
    lines.append("---")
    lines.append("")

    # === Top 3 ===
    lines.append("## 🏆 Top 3 推荐（含详细推导）")
    lines.append("")
    if not top3:
        if no_ranked_gifts:
            if no_ranked_reason == "info_insufficient":
                lines.append("**本次暂无可正式推荐的礼物：关键信息不足，暂不评分。**")
                lines.append("")
                lines.append("> 未知不等于 0 分；请补充画像后重新评估。")
            else:
                lines.append("**本次暂无可正式推荐的礼物：所有候选评分不完整或非法。**")
                lines.append("")
                lines.append("> 不补分、不伪造排名；可重新点击评估，或人工核对评分数据后重试。")
        else:
            lines.append("暂无价格明确且通过预算、禁忌筛选的礼物。")
        lines.append("")

    for i, item in enumerate(top3):
        emoji = rank_emojis[i]
        gift_id = item["id"]
        gift = item["gift"]
        score = item["total"]
        price = item["price"]
        reason = reasons.get(gift_id, "（模型未提供理由）")
        formula = item["formula"]
        price_display = "待确认" if price is None else f"{price} 元"
        lines.append(f"### {emoji} {gift}（{gift_id}）")
        lines.append("")
        lines.append(f"- **排名**：第 {i + 1} 名")
        lines.append(f"- **礼物 ID**：{gift_id}")
        lines.append(f"- **综合推荐评分**：**{score:g}/100**")
        lines.append(f"- **核心分（兴趣匹配）**：**{item['core_score']}**")
        lines.append(f"- **预估价格**：{price_display}")
        lines.append(f"- **计算推导**：`{formula}`")
        lines.append(f"- **推荐理由**：{reason}")
        evidence_record = evidence_status.get(gift_id)
        if evidence_record:
            lines.append("- **维度依据**：")
            for dn, detail in evidence_record["dimensions"].items():
                lines.append(
                    f"  - {dn}（{detail['score']}）：画像 `{detail['profile_evidence'] or '无'}`"
                    f" ｜ 商品 `{detail['gift_evidence'] or '无'}`"
                )
        lines.append("")

    # === 价格待确认：展示但不参与排名 ===
    if price_unknown_recommendations:
        lines.append("### ⚠️ 待确认价格推荐 (不参与正式排名)")
        lines.append("")
        lines.append("> 资料库缺少可靠价格，以下仅展示得分与理由，请人工核实价格后再决策。")
        lines.append("")
        for item in price_unknown_recommendations:
            gift_id = item["id"]
            gift = item["gift"]
            reason = reasons.get(gift_id, "（模型未提供理由）")
            lines.append(f"#### {gift}（{gift_id}）")
            lines.append("")
            lines.append(f"- **礼物 ID**：{gift_id}")
            lines.append(f"- **综合推荐评分**：**{item['total']:g}/100**")
            lines.append(f"- **核心分（兴趣匹配）**：**{item['core_score']}**")
            lines.append(f"- **推荐理由**：{reason}")
            lines.append("")

    # === 信息不足：暂不评分，展示已知维度 ===
    if info_insufficient:
        lines.append("### ⚠️ 信息不足（暂不评分，未参与排名）")
        lines.append("")
        lines.append("> 未知不等于 0 分。以下仅展示已确认维度的分析，请补充画像后重新评估。")
        lines.append("")
        for record in info_insufficient:
            lines.append(f"#### {record['name']}（{record['id']}）")
            lines.append("")
            lines.append(f"- **未评分维度**：{'、'.join(record['unknown_dimensions'])}")
            lines.append("- **已知维度得分**：")
            if record["known_scores"]:
                for dim, score in record["known_scores"].items():
                    lines.append(f"  - {dim}：{score}")
            else:
                lines.append("  - 无")
            lines.append("")
            lines.append("> 请补充收礼人画像后重新评估。")
            lines.append("")

    # === 证据待核对：不排名，逐维度展示 ===
    if evidence_unverified:
        lines.append("### ⚠️ 证据待核对（未参与排名）")
        lines.append("")
        lines.append("> 编号与原文匹配只能证明引用存在，不能证明推荐逻辑正确；请人工核对理由是否合理，必要时补评。")
        lines.append("")
        for record in evidence_unverified:
            lines.append(f"#### {record['name']}（{record['id']}）")
            lines.append("")
            for dn, detail in record["dimensions"].items():
                lines.append(
                    f"- **{dn}**（{detail['score']}）：{detail['status']}"
                    f" ｜ 画像 `{detail['profile_evidence'] or '无'}`"
                    f" ｜ 商品 `{detail['gift_evidence'] or '无'}`"
                )
            lines.append("")

    # === 评分无效：不补分、不排名 ===
    if invalid_scoring:
        lines.append("### ⚠️ 评分无效（未参与排名）")
        lines.append("")
        lines.append("> 以下礼物的评分缺失或非法，程序不做补分。可重新点击评估，或人工核对评分数据。")
        lines.append("")
        for record in invalid_scoring:
            lines.append(f"#### {record['name']}（{record['id']}）")
            lines.append("")
            for reason in record["reasons"]:
                lines.append(f"- {reason}")
            lines.append("")

    lines.append("---")
    lines.append("")

    # === 完整明细表（含 ID 列） ===
    lines.append("## 📋 完整礼物评估明细表")
    lines.append("")
    lines.append("| 排名 | ID | 礼物名称 | 预估价格 | 状态 | 综合推荐评分 | 备注 |")
    lines.append("|------|----|----------|----------|------|----------|------|")
    rank = 1
    for r in all_for_table:
        status_txt = status_icon.get(r["status"], r["status"])
        score_txt = f"{r['total']:g}/100" if isinstance(r["total"], (int, float)) else "-"
        rank_txt = rank if r.get("rankable") else "-"
        price_display = "待确认" if r["price"] is None else f"{r['price']} 元"
        remark_parts = []
        if r["status"] == "price_unknown":
            remark_parts.append("价格待确认，不参与排名")
        if r.get("info_reason"):
            remark_parts.append(r["info_reason"])
        if r.get("evidence_reason"):
            remark_parts.append(r["evidence_reason"])
        if r.get("invalid_reason"):
            remark_parts.append(r["invalid_reason"])
        if r.get("intercept_reason"):
            remark_parts.append(r["intercept_reason"])
        remark = "；".join(remark_parts)
        lines.append(
            f"| {rank_txt} | {r['id']} | {r['gift']} | {price_display} | {status_txt} | {score_txt} | {remark} |"
        )
        if r.get("rankable"):
            rank += 1
    lines.append("")

    # === 维度权重表 ===
    lines.append(f"## ⚖️ 当前送礼目标下的维度权重（{weight_profile}）")
    lines.append("")
    lines.append("| 评价维度 | 权重 | 归类 |")
    lines.append("|----------|------|------|")
    for d in dimensions:
        lines.append(f"| {d['name']} | {d['weight']}% | {d.get('category', '-')} |")
    lines.append("")

    # === 送礼建议 ===
    lines.append("---")
    lines.append("")
    lines.append("## 💝 送礼场景建议")
    lines.append("")
    lines.append(f"{advice}")
    lines.append("")

    lines.append("## 💌 送给 TA 的一句话")
    lines.append("")
    lines.append(f"> {greeting}")
    lines.append("")

    # === 异常与警告汇总 ===
    lines.append("### 🚨 异常与警告汇总")
    lines.append("")
    warning_groups = [
        (
            "拦截原因（interception_reasons）",
            [
                f"礼物【{gift_names[gid]}（{gid}）】：{interception_reasons[gid]}"
                for gid in removed
            ],
        ),
        (
            "价格待确认（price_warnings）",
            price_warning_details,
        ),
        (
            "漏评分与类型异常（score_warnings）",
            [f"礼物【{g}】维度【{dn}】：{reason}" for g, dn, reason in score_warnings],
        ),
        (
            "信息不足（info_insufficient）",
            [
                f"礼物【{r['name']}（{r['id']}）】：未评分维度 "
                + "、".join(r["unknown_dimensions"])
                + "；已知维度："
                + ("、".join(f"{k} {v}" for k, v in r["known_scores"].items()) or "无")
                for r in info_insufficient
            ],
        ),
        (
            "证据待核对（evidence_unverified）",
            [
                f"礼物【{r['name']}（{r['id']}）】："
                + "；".join(
                    f"{dn} {detail['status']}"
                    for dn, detail in r["dimensions"].items()
                    if detail["status"] != "通过"
                )
                for r in evidence_unverified
            ],
        ),
        (
            "评分校验失败（score_warnings）",
            [
                f"礼物【{g}】{('维度【' + dn + '】') if dn != '整件' else '整件'}：{reason}"
                for g, dn, reason in score_warnings
            ],
        ),
    ]
    for warning_title, warning_entries in warning_groups:
        lines.append(f"#### {warning_title}（{len(warning_entries)} 条）")
        lines.append("")
        if warning_entries:
            for entry in warning_entries:
                lines.append(f"- {entry}")
        else:
            lines.append("- 无")
        lines.append("")

    md_report = "\n".join(lines)

    # ========================================================================
    # 组装返回结果
    # ========================================================================
    result_dict = {
        # 提取与人工确认的字段
        "raw_gifts": raw_gifts,
        "raw_profile": profile_report_text,
        "profile": structured_profile,
        "gift_context": gift_context,
        "raw_budget": raw_budget,
        "raw_taboo": raw_taboo,
        "gift_list": [gift_names[gid] for gid in gift_ids],
        "gift_items": gift_items,
        "gift_ids": gift_ids,
        "name_by_id": gift_names,
        "unmatched_gifts": extracted_data.get("unmatched_gifts", []),
        "budget_min": budget_min,
        "budget_max": budget_max,
        "taboo_list": taboo_list,
        # 维度
        "dimensions": dimensions,
        "weight_profile": weight_profile,
        "weights": weights,
        "priority_note": priority_note,
        # 计算结果
        "results": results,
        "top3": top3,
        "price_unknown_recommendations": price_unknown_recommendations,
        "removed": removed,
        "taboo_unknown_ids": taboo_unknown_ids,
        "interception_reasons": interception_reasons,
        "status_map": status_map,
        "active_gifts": [gift_names[gid] for gid in ranked_ids + unknown_price_ids],
        "ranked_ids": ranked_ids,
        # 价格（按礼物 ID）
        "prices": prices,
        "price_warnings": price_warnings,
        "price_warning_details": price_warning_details,
        # 分数（按礼物 ID）
        "scores": scores,
        "score_warnings": score_warnings,
        "invalid_scoring": invalid_scoring,
        "incomplete_gifts": invalid_names,
        "info_insufficient": info_insufficient,
        "info_names": info_names,
        "evidence_status": evidence_status,
        "evidence_unverified": evidence_unverified,
        "profile_facts": profile_facts,
        "gift_facts": gift_facts_map,
        "no_ranked_reason": no_ranked_reason,
        "no_ranked_gifts": no_ranked_gifts,
        # 理由（按礼物 ID）
        "reasons": reasons,
        "reason_warnings": reason_warnings,
        # 附加
        "greeting": greeting,
        "advice": advice,
        "total_weight": total_weight,
        # Markdown 报告
        "md_report": md_report,
    }

    return result_dict
