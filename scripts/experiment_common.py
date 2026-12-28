"""实验 A/B/C 共用构造与运行工具（只读调用 core，不修改业务逻辑）。"""
import json
import os

from core import catalog, engine, evidence

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIMS = ["兴趣匹配", "当前需求匹配", "日常实用性", "送礼场合匹配"]


def load_items():
    data_path = os.path.join(ROOT, "data", "gifts.json")
    return catalog.load_catalog(data_path)


def load_base_items():
    """实验 A/B/C 固定使用扩库前的 G001–G005，保证历史记录可复现。"""
    base_ids = {f"G{i:03d}" for i in range(1, 6)}
    return [item for item in load_items() if item["id"] in base_ids]


def make_extracted(profile, context, items):
    names = [item["name"] for item in items]
    budget_max = context.get("budget_max")
    taboo_list = list(context.get("taboos") or [])
    return {
        "raw_gifts": "，".join(names),
        "gift_list": names,
        "gift_items": items,
        "gift_ids": [item["id"] for item in items],
        "unmatched_gifts": [],
        "profile": profile,
        "gift_context": context,
        "profile_notes": [],
        "raw_profile": "",
        "raw_budget": str(budget_max) if budget_max is not None else "无",
        "raw_taboo": "，".join(taboo_list) if taboo_list else "无",
        "budget_min": 0 if budget_max is not None else None,
        "budget_max": budget_max,
        "taboo_list": taboo_list,
    }


def empty_profile():
    return {field: [] for field in (
        "core_interests", "other_interests", "daily_habits", "current_needs",
        "owned_items", "dislikes", "unknown")}


def base_context(**overrides):
    context = {
        "relationship": "同学",
        "occasion": "生日",
        "budget_max": 300,
        "priority": "实用优先",
        "taboos": [],
    }
    context.update(overrides)
    return context


def mock_raw(profile, context, items, score_map):
    """按四维固定分构造带证据的 raw_llm_data（离线模拟，非真实接口）。"""
    profile_facts = evidence.build_profile_facts(profile, context)
    gift_facts = evidence.build_gift_facts_map(items)
    by_field = {}
    for fact in profile_facts:
        by_field.setdefault(fact["field"], fact)
    field_by_dim = {
        "兴趣匹配": "core_interests",
        "当前需求匹配": "current_needs",
        "日常实用性": "daily_habits",
        "送礼场合匹配": "relationship",
    }

    def profile_evidence(dimension):
        fact = by_field.get(field_by_dim[dimension]) or next(iter(by_field.values()))
        return f"{fact['id']}: {fact['text']}"

    scores, reasons, evidence_map = {}, {}, {}
    for item in items:
        gift_id = item["id"]
        dims = score_map[gift_id]
        scores[gift_id] = dict(dims)
        reasons[gift_id] = "根据画像与商品资料，该礼物在核心维度上较匹配。"
        gift_fact = gift_facts[gift_id][0]
        evidence_map[gift_id] = {
            dimension: {
                "score": dims[dimension],
                "profile_evidence": profile_evidence(dimension),
                "gift_evidence": f"{gift_fact['id']}: {gift_fact['text']}",
                "reason": "离线模拟证据",
            }
            for dimension in DIMS
        }
    return {"scores": scores, "reasons": reasons, "evidence": evidence_map}


def run_engine(extracted, raw):
    return engine.process_ranking(extracted, raw)


def summarize(result, limit=3):
    rows = []
    for rank, item in enumerate(result["results"][:limit], start=1):
        dims = (result.get("evidence_status") or {}).get(item["id"], {}).get("dimensions", {})
        rows.append({
            "rank": rank,
            "id": item["id"],
            "name": item["gift"],
            "total": item["total"],
            "core": item["core_score"],
            "price": item["price"],
            "scores": {dim: detail["score"] for dim, detail in dims.items()},
        })
    return {
        "top": rows,
        "removed": list(result["removed"]),
        "reasons": dict(result.get("interception_reasons") or {}),
        "price_unknown": [item["id"] for item in result["price_unknown_recommendations"]],
        "info": [record["id"] for record in result.get("info_insufficient", [])],
        "invalid": [record["id"] for record in result.get("invalid_scoring", [])],
        "evidence_bad": [record["id"] for record in result.get("evidence_unverified", [])],
        "no_ranked_reason": result.get("no_ranked_reason"),
        "weight_profile": result.get("weight_profile"),
        "weights": result.get("weights"),
    }


def write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
