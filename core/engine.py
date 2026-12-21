"""纯 Python 礼物评估、拦截、排序与 Markdown 报告生成。"""
import re
from datetime import datetime

from .profile import profile_to_report_line, profile_values_text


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
        profile_text_source = raw_profile
        profile_report_text = raw_profile
    else:
        profile_text_source = profile_values_text(structured_profile)
        profile_report_text = profile_to_report_line(structured_profile, gift_context)

    data = raw_llm_data
    dimensions = data["dimensions"]
    scores_raw = data["scores"]
    reasons_raw = data["reasons"]
    greeting = data.get("greeting", "愿这份礼物，让 TA 感受到你的用心。")
    advice = data.get("advice", "用心挑选的礼物，在对方最放松的时刻呈上，就是最好的时机。")

    # ========================================================================
    # 价格来源：只读取资料库；资料库缺价 → 价格待确认
    # ========================================================================
    prices = {}        # gift_id -> int 或 None("待确认")
    price_warnings = []  # 价格待确认的礼物名列表
    price_warning_details = []  # 展示层直接使用的完整价格警告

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
    # 漏评分检查 + 打分档位强制纠正
    #   - 显式检查每个礼物、每个维度的分数是否存在
    #   - 缺失或类型异常先补 50，再按统一规则纠正到合法档位
    #   - 所有非 0/40/60/80/100 的数字均强制纠正并记录
    # ========================================================================
    dimension_names = [d["name"] for d in dimensions]
    scores = {}          # gift_id -> {dim_name: score}
    score_warnings = []   # [(gift_name, dim_name, reason)]
    score_clamp_warnings = []  # [(gift_name, dim_name, original, clamped)]
    incomplete_gifts = set()  # 评价不完整的礼物名
    allowed_scores = (0, 40, 60, 80, 100)

    for gift_id in gift_ids:
        gift_name = gift_names[gift_id]
        gift_scores = {}
        raw_gift_scores = scores_raw.get(gift_id)

        # 整个礼物被遗漏
        if raw_gift_scores is None or not isinstance(raw_gift_scores, dict):
            incomplete_gifts.add(gift_name)
            for dn in dimension_names:
                score_warnings.append((gift_name, dn, "整个礼物的 scores 条目缺失"))
                gift_scores[dn] = 50  # 先补中位分，后续统一纠档
        else:
            for dn in dimension_names:
                raw_dim_score = raw_gift_scores.get(dn)
                if raw_dim_score is None:
                    # 维度分数缺失
                    incomplete_gifts.add(gift_name)
                    score_warnings.append((gift_name, dn, f"维度【{dn}】漏评"))
                    gift_scores[dn] = 50  # 先补中位分，后续统一纠档
                elif not isinstance(raw_dim_score, (int, float)):
                    # 类型不对
                    incomplete_gifts.add(gift_name)
                    score_warnings.append(
                        (gift_name, dn, f"维度【{dn}】分数类型异常：{type(raw_dim_score).__name__}")
                    )
                    gift_scores[dn] = 50
                else:
                    # 保留原始数值，避免 40.5 等非档位值被 int() 静默吞掉
                    gift_scores[dn] = raw_dim_score

        # 严格限制最终档位；分界线：<20→0，20~49→40，50~69→60，70~89→80，>=90→100
        for dn in dimension_names:
            original_score = gift_scores[dn]
            if original_score in allowed_scores:
                gift_scores[dn] = int(original_score)
                continue

            if original_score < 20:
                clamped_score = 0
            elif original_score < 50:
                clamped_score = 40
            elif original_score < 70:
                clamped_score = 60
            elif original_score < 90:
                clamped_score = 80
            else:
                clamped_score = 100

            gift_scores[dn] = clamped_score
            score_clamp_warnings.append((gift_name, dn, original_score, clamped_score))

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
    # 理由反向安检：高分维度的理由必须能溯源到已确认画像
    #   - 从结构化画像的字段值（不含字段标签）提取英文/数字词及单个汉字
    #   - 高分但毫无画像依据时，该维度强制降 20 分，最低为 0
    # ========================================================================
    reason_penalty_warnings = []  # [(gift_name, dim_name, original, penalized)]
    profile_tokens = {
        token.lower()
        for token in re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", profile_text_source)
    }

    for gift_id in gift_ids:
        gift_name = gift_names[gift_id]
        reason_text = reasons.get(gift_id, "").lower()
        has_profile_reference = any(token in reason_text for token in profile_tokens)
        if has_profile_reference:
            continue

        for dn in dimension_names:
            original_score = scores[gift_id][dn]
            if original_score < 80:
                continue
            penalized_score = max(0, original_score - 20)
            scores[gift_id][dn] = penalized_score
            reason_penalty_warnings.append((gift_name, dn, original_score, penalized_score))

    # ========================================================================
    # A. 一票否决（禁忌，按名称包含判断，T07 范围不变）
    # ========================================================================
    status_map = {}  # gift_id -> "ok" / "budget_exceed" / "taboo" / "price_unknown"
    removed = []
    interception_reasons = {}  # gift_id -> 具体拦截原因

    for gift_id in gift_ids:
        gift_name = gift_names[gift_id]
        matched_taboos = [t for t in taboo_list if t in gift_name] if taboo_list else []
        if matched_taboos:
            status_map[gift_id] = "taboo"
            removed.append(gift_id)
            taboo_text = "、".join(f"‘{t}’" for t in matched_taboos)
            interception_reasons[gift_id] = f"因为包含禁忌词{taboo_text}被拦截"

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
    # 权重归一化
    # ========================================================================
    total_weight = sum(float(d.get("weight", 0)) for d in dimensions)
    if abs(total_weight - 100.0) > 0.01:
        if total_weight > 0:
            scale = 100.0 / total_weight
            for d in dimensions:
                d["weight"] = round(float(d["weight"]) * scale, 2)
            total_weight = sum(d["weight"] for d in dimensions)
        else:
            raise ValueError("所有维度权重为 0，无法计算。")

    core_dimensions = [d for d in dimensions if d.get("category") == "核心爱好"]
    core_total_weight = sum(float(d["weight"]) for d in core_dimensions)

    # ========================================================================
    # Python 端计算加权总分
    #   ranked_ids：未拦截且价格明确，进入正式排名
    #   unknown_price_ids：价格待确认，仅展示、不参与排名
    # ========================================================================
    ranked_ids = [gid for gid in gift_ids if gid not in removed and prices[gid] is not None]
    unknown_price_ids = [gid for gid in gift_ids if gid not in removed and prices[gid] is None]
    if not ranked_ids and not unknown_price_ids:
        raise ValueError("所有礼物都被预算或禁忌拦截，无法生成推荐。请调整预算或清单。")

    def build_metric(gift_id):
        dim_scores = scores[gift_id]
        total = 0.0
        formula_parts = []
        for dim in dimensions:
            w = dim["weight"]
            s = dim_scores.get(dim["name"], 50)
            total += w * s
            formula_parts.append(f"{dim['name']}({w}%)×{s}")
        total = round(total / 100.0, 2)
        if core_total_weight > 0:
            core_score = sum(
                float(dim["weight"]) * dim_scores.get(dim["name"], 50)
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
            "incomplete": gift_names[gift_id] in incomplete_gifts,
        }

    results = sorted(
        (build_metric(gid) for gid in ranked_ids),
        key=lambda x: (x["total"], x["core_score"]),
        reverse=True,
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
    lines.append(f"> 权重总和校验：{round(total_weight, 2)}%（计算由 Python 完成）")
    lines.append(f"> 价格来源：礼物资料库 data/gifts.json（AI 不参与估价）")
    lines.append(f"> 通过筛选礼物数：{len(ranked_ids)} / {len(gift_ids)}（不含价格待确认 {len(unknown_price_ids)} 件）")

    # 汇总提示
    if price_warnings:
        lines.append(f"> ⚠️ 价格待确认礼物：{', '.join(price_warnings)}（不参与正式排名）")
    if incomplete_gifts:
        lines.append(f"> ⚠️ 评价不完整礼物：{', '.join(sorted(incomplete_gifts))}（缺失维度先补 50，再按档位纠正为 60）")
    lines.append("")
    lines.append("---")
    lines.append("")

    # === 计算与校验说明 ===
    lines.append("### 📝 计算与校验说明")
    lines.append("")
    lines.append("- **总分公式**：总分 = Σ(维度权重 × 维度得分) / 100")
    lines.append("- **核心分公式**：核心分 = Σ(核心爱好权重 × 得分) / Σ(核心爱好权重)（用于同分排序；核心爱好总权重为 0 时取总分）。")
    lines.append("- **排序规则**：按（总分、核心分）降序排列；仅价格明确的礼物进入正式排名。")
    lines.append("- **价格来源**：全部取自 data/gifts.json，AI 只打分、不估价。")
    lines.append("- **打分校验**：非 0/40/60/80/100 的分数会按分界线强制纠正并记录。")
    lines.append("- **理由安检**：高分维度的理由若无法溯源到收礼人画像，该维度降 20 分。")
    lines.append("")
    lines.append("---")
    lines.append("")

    # === Top 3 ===
    lines.append("## 🏆 Top 3 推荐（含详细推导）")
    lines.append("")
    if not top3:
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
        tag = "  ⚠️ 评价不完整" if item["incomplete"] else ""
        lines.append(f"### {emoji} {gift}（{gift_id}）{tag}")
        lines.append("")
        lines.append(f"- **排名**：第 {i + 1} 名")
        lines.append(f"- **礼物 ID**：{gift_id}")
        lines.append(f"- **匹配度**：**{score}%**")
        lines.append(f"- **核心分**：**{item['core_score']}**")
        lines.append(f"- **预估价格**：{price_display}")
        lines.append(f"- **计算推导**：`{formula}`")
        lines.append(f"- **推荐理由**：{reason}")
        if item["incomplete"]:
            lines.append("- ⚠️ 该礼物存在漏评分，缺失维度先补 50，再按档位纠正为 60")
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
            tag = "  ⚠️ 评价不完整" if item["incomplete"] else ""
            lines.append(f"#### {gift}（{gift_id}）{tag}")
            lines.append("")
            lines.append(f"- **礼物 ID**：{gift_id}")
            lines.append(f"- **匹配度**：**{item['total']}%**")
            lines.append(f"- **核心分**：**{item['core_score']}**")
            lines.append(f"- **推荐理由**：{reason}")
            if item["incomplete"]:
                lines.append("- ⚠️ 该礼物存在漏评分，缺失维度先补 50，再按档位纠正为 60")
            lines.append("")

    lines.append("---")
    lines.append("")

    # === 完整明细表（含 ID 列） ===
    lines.append("## 📋 完整礼物评估明细表")
    lines.append("")
    lines.append("| 排名 | ID | 礼物名称 | 预估价格 | 状态 | 最终得分 | 备注 |")
    lines.append("|------|----|----------|----------|------|----------|------|")
    rank = 1
    for r in all_for_table:
        status_txt = status_icon.get(r["status"], r["status"])
        score_txt = f"{r['total']}%" if isinstance(r["total"], (int, float)) else "-"
        rank_txt = rank if r.get("rankable") else "-"
        price_display = "待确认" if r["price"] is None else f"{r['price']} 元"
        remark_parts = []
        if r.get("incomplete"):
            remark_parts.append("评价不完整")
        if r["status"] == "price_unknown":
            remark_parts.append("价格待确认，不参与排名")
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
    lines.append("## ⚖️ 维度权重分布")
    lines.append("")
    lines.append("| 需求维度 | 权重 | 归类 |")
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
            "打分档位纠正（score_clamp_warnings）",
            [
                f"礼物【{g}】维度【{dn}】：{original} → {clamped}"
                for g, dn, original, clamped in score_clamp_warnings
            ],
        ),
        (
            "理由反向安检降分（reason_penalty_warnings）",
            [
                f"礼物【{g}】维度【{dn}】：理由未匹配画像，{original} → {penalized}"
                for g, dn, original, penalized in reason_penalty_warnings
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
        # 计算结果
        "results": results,
        "top3": top3,
        "price_unknown_recommendations": price_unknown_recommendations,
        "removed": removed,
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
        "score_clamp_warnings": score_clamp_warnings,
        "incomplete_gifts": incomplete_gifts,
        # 理由（按礼物 ID）
        "reasons": reasons,
        "reason_warnings": reason_warnings,
        "reason_penalty_warnings": reason_penalty_warnings,
        # 附加
        "greeting": greeting,
        "advice": advice,
        "total_weight": total_weight,
        # Markdown 报告
        "md_report": md_report,
    }

    return result_dict
