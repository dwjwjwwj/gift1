"""实验 A（换画像）与实验 B（单条件变化）。

用法：
    python scripts/experiment_ab.py --mode real   # A 优先真实接口，失败降级 mock
    python scripts/experiment_ab.py --mode mock   # A 全部离线模拟

B 实验全部离线确定性构造，不调用真实接口。
"""
import argparse
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import evaluator  # noqa: E402
import experiment_common as common  # noqa: E402

ITEMS = common.load_base_items()
ALL_IDS = [item["id"] for item in ITEMS]

A_SPECS = {
    "A1": {
        "profile": {**common.empty_profile(), "core_interests": ["打游戏"],
                    "current_needs": ["希望升级键盘"]},
        "expect": "键盘兴趣高、需求较高；不预设必须第一，记录实际排名。",
        "mock": {
            "G001": {"兴趣匹配": 100, "当前需求匹配": 100, "日常实用性": 80, "送礼场合匹配": 60},
            "G002": {"兴趣匹配": 40, "当前需求匹配": 40, "日常实用性": 80, "送礼场合匹配": 60},
            "G003": {"兴趣匹配": 0, "当前需求匹配": 0, "日常实用性": 40, "送礼场合匹配": 40},
            "G004": {"兴趣匹配": 60, "当前需求匹配": 0, "日常实用性": 40, "送礼场合匹配": 40},
            "G005": {"兴趣匹配": 0, "当前需求匹配": 0, "日常实用性": 40, "送礼场合匹配": 40},
        },
    },
    "A2": {
        "profile": {**common.empty_profile(), "core_interests": ["手绘"],
                    "current_needs": ["补充绘画工具"]},
        "expect": "绘画工具应靠前（倾向核对，不预设唯一答案）。",
        "mock": {
            "G001": {"兴趣匹配": 20, "当前需求匹配": 0, "日常实用性": 60, "送礼场合匹配": 60},
            "G002": {"兴趣匹配": 0, "当前需求匹配": 0, "日常实用性": 70, "送礼场合匹配": 50},
            "G003": {"兴趣匹配": 100, "当前需求匹配": 100, "日常实用性": 80, "送礼场合匹配": 60},
            "G004": {"兴趣匹配": 60, "当前需求匹配": 0, "日常实用性": 40, "送礼场合匹配": 50},
            "G005": {"兴趣匹配": 20, "当前需求匹配": 0, "日常实用性": 40, "送礼场合匹配": 60},
        },
    },
    "A3": {
        "profile": {**common.empty_profile(), "daily_habits": ["每天背电脑上课"],
                    "current_needs": ["原电脑包损坏，需要合适的新包"]},
        "expect": "电脑双肩包应靠前（倾向核对，不预设唯一答案）。",
        "mock": {
            "G001": {"兴趣匹配": 40, "当前需求匹配": 0, "日常实用性": 60, "送礼场合匹配": 60},
            "G002": {"兴趣匹配": 60, "当前需求匹配": 100, "日常实用性": 100, "送礼场合匹配": 80},
            "G003": {"兴趣匹配": 0, "当前需求匹配": 0, "日常实用性": 40, "送礼场合匹配": 40},
            "G004": {"兴趣匹配": 40, "当前需求匹配": 0, "日常实用性": 40, "送礼场合匹配": 40},
            "G005": {"兴趣匹配": 20, "当前需求匹配": 0, "日常实用性": 40, "送礼场合匹配": 60},
        },
    },
}


def run_a(mode):
    records = []
    for name, spec in A_SPECS.items():
        profile = spec["profile"]
        context = common.base_context()
        extracted = common.make_extracted(profile, context, ITEMS)
        raw, actual_mode, note = None, "离线模拟（构造评分）", ""
        if mode == "real":
            try:
                raw = evaluator.evaluate_gifts(extracted)
                actual_mode = "真实接口"
            except Exception as exc:  # 失败降级，不无限重试
                note = f"真实接口失败，已降级 mock：{exc}"
        if raw is None:
            raw = common.mock_raw(profile, context, ITEMS, spec["mock"])
        result = common.run_engine(extracted, raw)
        summary = common.summarize(result)
        records.append({
            "group": name,
            "profile": profile,
            "expect": spec["expect"],
            "mode": actual_mode,
            "fallback_note": note,
            "summary": summary,
        })
    return records


BASE_SCORES = A_SPECS["A1"]["mock"]


def base_case(profile=None, context=None, score_map=None, items=None):
    profile = copy.deepcopy(profile or A_SPECS["A1"]["profile"])
    context = copy.deepcopy(context or common.base_context())
    score_map = copy.deepcopy(score_map or BASE_SCORES)
    items = copy.deepcopy(items or ITEMS)
    extracted = common.make_extracted(profile, context, items)
    raw = common.mock_raw(profile, context, items, score_map)
    return extracted, raw


def run_b():
    results = []

    def add(case, change, expect, actual, passed, mode="离线确定性"):
        results.append({
            "case": case, "change": change, "expect": expect,
            "actual": actual, "passed": bool(passed), "mode": mode,
        })

    # B01 基准
    extracted, raw = base_case()
    summary = common.summarize(common.run_engine(extracted, raw))
    keyboard = next((row for row in summary["top"] if row["id"] == "G001"), None)
    add("B01", "基准：喜欢游戏、想升级键盘、预算 300",
        "键盘进入前三，兴趣/需求维度较高",
        f"前三：{[(r['id'], r['total']) for r in summary['top']]}；键盘需求分：{keyboard['scores'].get('当前需求匹配') if keyboard else '未入前三'}",
        bool(keyboard) and keyboard["scores"].get("当前需求匹配", 0) >= 80)

    # B02 已有满意键盘
    profile = copy.deepcopy(A_SPECS["A1"]["profile"])
    profile["owned_items"] = ["已有满意的机械键盘"]
    profile["current_needs"] = ["不再需要升级键盘"]
    score_map = copy.deepcopy(BASE_SCORES)
    score_map["G001"]["当前需求匹配"] = 40
    extracted, raw = base_case(profile=profile, score_map=score_map)
    summary = common.summarize(common.run_engine(extracted, raw))
    keyboard = next((row for row in summary["top"] if row["id"] == "G001"), None)
    after = keyboard["scores"].get("当前需求匹配") if keyboard else None
    add("B02", "改为已有满意键盘、不再需要升级",
        "键盘当前需求分下降（基准 100）",
        f"键盘需求分：{after}", after is not None and after < 100)

    # B03 电脑包损坏
    profile = copy.deepcopy(A_SPECS["A1"]["profile"])
    profile["current_needs"] = ["电脑包损坏，需要更换"]
    score_map = copy.deepcopy(BASE_SCORES)
    score_map["G002"]["当前需求匹配"] = 100
    extracted, raw = base_case(profile=profile, score_map=score_map)
    summary = common.summarize(common.run_engine(extracted, raw))
    bag = next((row for row in summary["top"] if row["id"] == "G002"), None)
    after = bag["scores"].get("当前需求匹配") if bag else None
    add("B03", "新增明确需求：电脑包损坏需更换",
        "电脑包当前需求分上升（基准 40）",
        f"电脑包需求分：{after}", after is not None and after > 40)

    # B04 禁忌饰品
    context = common.base_context(taboos=["饰品"])
    extracted, raw = base_case(context=context)
    summary = common.summarize(common.run_engine(extracted, raw))
    reason = summary["reasons"].get("G005", "")
    add("B04", "增加绝对禁止：饰品", "银色手链 G005 被拦截",
        f"removed={summary['removed']}；原因={reason}",
        "G005" in summary["removed"] and "饰品" in reason)

    # B05 预算 150
    context = common.base_context(budget_max=150)
    extracted, raw = base_case(context=context)
    summary = common.summarize(common.run_engine(extracted, raw))
    ranked = [row["id"] for row in summary["top"]]
    add("B05", "预算上限改为 150", "G001/G002/G005 不进入正式推荐，G003/G004 保留",
        f"removed={summary['removed']}；正式排名={ranked}",
        set(summary["removed"]) == {"G001", "G002", "G005"}
        and set(ranked) == {"G003", "G004"})

    # B06 心意优先
    score_map = {gift_id: {"兴趣匹配": 0, "当前需求匹配": 0, "日常实用性": 0, "送礼场合匹配": 0}
                 for gift_id in ALL_IDS}
    score_map["G001"] = {"兴趣匹配": 80, "当前需求匹配": 100, "日常实用性": 80, "送礼场合匹配": 60}
    context = common.base_context(priority="心意优先")
    extracted, raw = base_case(context=context, score_map=score_map)
    summary = common.summarize(common.run_engine(extracted, raw))
    total = summary["top"][0]["total"] if summary["top"] else None
    add("B06", "送礼目标改为心意优先", "权重 25/15/15/45，G001 计算为 74/100",
        f"权重={summary['weights']}；G001={total}", total == 74)

    # B07 移除兴趣
    profile = {**common.empty_profile(), "current_needs": ["希望升级键盘"]}
    score_map = copy.deepcopy(BASE_SCORES)
    for gift_id in ALL_IDS:
        score_map[gift_id]["兴趣匹配"] = "unknown"
    extracted, raw = base_case(profile=profile, score_map=score_map)
    for gift_id in ALL_IDS:
        del raw["evidence"][gift_id]["兴趣匹配"]
    summary = common.summarize(common.run_engine(extracted, raw))
    add("B07", "移除全部兴趣信息", "不编造喜好，兴趣维度信息不足，不排名",
        f"info={summary['info']}；no_ranked={summary['no_ranked_reason']}",
        len(summary["info"]) == len(ALL_IDS) and not summary["top"])

    # B08 删除价格
    items = copy.deepcopy(ITEMS)
    for item in items:
        if item["id"] == "G001":
            item["price"] = None
    extracted, raw = base_case(items=items)
    summary = common.summarize(common.run_engine(extracted, raw))
    add("B08", "构造 G001 价格缺失（临时 item）", "G001 待确认，不进入正式排名",
        f"price_unknown={summary['price_unknown']}；前三={[r['id'] for r in summary['top']]}",
        "G001" in summary["price_unknown"] and "G001" not in [r["id"] for r in summary["top"]])

    # B09 漏评
    extracted, raw = base_case()
    del raw["scores"]["G002"]
    summary = common.summarize(common.run_engine(extracted, raw))
    add("B09", "构造 G002 漏评（无 scores 条目）", "不补默认分，G002 评分无效、不排名",
        f"invalid={summary['invalid']}；前三={[r['id'] for r in summary['top']]}",
        "G002" in summary["invalid"] and "G002" not in [r["id"] for r in summary["top"]])

    # B10 无依据证据
    extracted, raw = base_case()
    raw["evidence"]["G001"]["兴趣匹配"]["profile_evidence"] = "P99: 打游戏"
    summary = common.summarize(common.run_engine(extracted, raw))
    add("B10", "构造 G001 画像依据编号不存在", "证据待核对，不参与排名",
        f"evidence_bad={summary['evidence_bad']}；前三={[r['id'] for r in summary['top']]}",
        "G001" in summary["evidence_bad"] and "G001" not in [r["id"] for r in summary["top"]])

    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["real", "mock"], default="mock")
    args = parser.parse_args()

    a_records = run_a(args.mode)
    b_records = run_b()
    payload = {"mode": args.mode, "a": a_records, "b": b_records}
    out = os.path.join(common.ROOT, "experiments", "AB_results.json")
    common.write_json(out, payload)

    print("=== 实验 A ===")
    for record in a_records:
        print(f"{record['group']} [{record['mode']}]")
        if record["fallback_note"]:
            print("  ", record["fallback_note"])
        for row in record["summary"]["top"]:
            dims = row["scores"]
            print(f"  第{row['rank']}名 {row['name']}({row['id']}) 综合={row['total']} "
                  f"核心={row['core']} 兴趣={dims.get('兴趣匹配')} 需求={dims.get('当前需求匹配')}")
    print("\n=== 实验 B ===")
    for record in b_records:
        print(f"{record['case']} {'PASS' if record['passed'] else 'FAIL'} | {record['change']}")
        print(f"  预期：{record['expect']}")
        print(f"  实际：{record['actual']}")
    print(f"\n结果已写入 {out}")


if __name__ == "__main__":
    main()

