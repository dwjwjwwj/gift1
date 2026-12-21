"""T06 证据编号生成与逐维度校验（纯标准库，零网络依赖）。"""
import re


PUNCT_PATTERN = re.compile(r"[\s，。、；：！？,.;:!?'\"“”‘’（）()【】\[\]—\-~·]+")

PROFILE_FACT_SOURCES = [
    ("core_interests", "核心兴趣"),
    ("other_interests", "其他兴趣"),
    ("daily_habits", "日常习惯"),
    ("current_needs", "当前需求"),
    ("owned_items", "已有物品"),
    ("dislikes", "一般不喜欢"),
    ("unknown", "待确认信息"),
]
CONTEXT_FACT_SOURCES = [
    ("relationship", "关系"),
    ("occasion", "场合"),
]


def normalize_text(text):
    """去掉空白与标点并统一小写，用于事实原文比对。"""
    return PUNCT_PATTERN.sub("", str(text or "")).lower()


def build_profile_facts(profile, gift_context):
    """为已确认画像事实与关系/场合分配 P01 起编号。"""
    facts = []
    counter = 1
    for field, label in PROFILE_FACT_SOURCES:
        for value in (profile or {}).get(field) or []:
            text = str(value).strip()
            if not text:
                continue
            facts.append({
                "id": f"P{counter:02d}",
                "text": text,
                "source": label,
                "field": field,
            })
            counter += 1

    for field, label in CONTEXT_FACT_SOURCES:
        text = str((gift_context or {}).get(field) or "").strip()
        if text:
            facts.append({
                "id": f"P{counter:02d}",
                "text": text,
                "source": label,
                "field": field,
            })
            counter += 1
    return facts


def build_gift_facts(item):
    """为单件礼物生成特征/场景/类别编号，如 G001-F01。"""
    facts = []

    def add(text, source, prefix):
        value = str(text or "").strip()
        if not value:
            return
        index = sum(1 for fact in facts if fact["source"] == source) + 1
        facts.append({
            "id": f"{item['id']}-{prefix}{index:02d}",
            "text": value,
            "source": source,
        })

    for feature in item.get("features") or []:
        add(feature, "特征", "F")
    for scene in item.get("scenes") or []:
        add(scene, "场景", "S")
    if item.get("category"):
        add(item["category"], "类别", "C")
    return facts


def build_gift_facts_map(gift_items):
    return {item["id"]: build_gift_facts(item) for item in gift_items}


def split_evidence(value):
    """把 "P01: 打游戏" 拆成 (编号, 原文)；格式不符返回 (None, None)。"""
    if not isinstance(value, str):
        return None, None
    text = value.strip()
    if not text:
        return None, None
    for separator in (":", "："):
        if separator in text:
            code, raw = text.split(separator, 1)
            return code.strip(), raw.strip()
    return None, None


def fact_matches(fact_text, quoted_text):
    """事实原文严格匹配：去空白/标点后相等，或引用包含完整事实。

    刻意不做单字/双字公共子串匹配，避免“喜欢画画”与“喜欢打游戏”
    仅因“喜欢”两字相同而被放行。
    """
    fact = normalize_text(fact_text)
    quoted = normalize_text(quoted_text)
    if not fact or not quoted:
        return False
    if len(fact) < 2:
        return False
    return quoted == fact or fact in quoted


def validate_evidence(dim_scores, evidence_entry, profile_facts, gift_facts):
    """逐维度校验证据，返回 {ok, dimensions}。

    dimensions[维度] = {status, score, profile_evidence, gift_evidence, reason}
    任一维度失败只影响该维度记录；整件是否通过由 ok 表示。
    """
    profile_by_id = {fact["id"]: fact for fact in profile_facts}
    gift_by_id = {fact["id"]: fact for fact in gift_facts}
    entry = evidence_entry if isinstance(evidence_entry, dict) else {}

    dimensions = {}
    for dimension, score in dim_scores.items():
        raw = entry.get(dimension)
        record = {
            "status": "通过",
            "score": score,
            "profile_evidence": "",
            "gift_evidence": "",
            "reason": "",
        }
        if not isinstance(raw, dict):
            record["status"] = "未返回证据"
            dimensions[dimension] = record
            continue

        record["profile_evidence"] = str(raw.get("profile_evidence") or "").strip()
        record["gift_evidence"] = str(raw.get("gift_evidence") or "").strip()
        record["reason"] = str(raw.get("reason") or "").strip()

        evidence_score = raw.get("score")
        if evidence_score != score:
            record["status"] = "评分与证据不符"
            dimensions[dimension] = record
            continue

        profile_code, profile_text = split_evidence(record["profile_evidence"])
        if not profile_code or not profile_text:
            record["status"] = "画像证据缺失或格式非法"
        elif profile_code not in profile_by_id:
            record["status"] = "画像编号不存在"
        elif not fact_matches(profile_by_id[profile_code]["text"], profile_text):
            record["status"] = "画像原文不符"
        else:
            gift_code, gift_text = split_evidence(record["gift_evidence"])
            if not gift_code or not gift_text:
                record["status"] = "商品证据缺失或格式非法"
            elif gift_code not in gift_by_id:
                record["status"] = "商品编号不存在"
            elif not fact_matches(gift_by_id[gift_code]["text"], gift_text):
                record["status"] = "商品原文不符"
        dimensions[dimension] = record

    ok = all(item["status"] == "通过" for item in dimensions.values())
    return {"ok": ok, "dimensions": dimensions}
