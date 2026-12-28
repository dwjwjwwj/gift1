"""实验 C：固定 A1 画像与礼物池，真实接口重复 5 次。

用法：
    python scripts/experiment_c.py

已设 temperature=0、seed=42，但仍可能波动；5 次仅小规模观察。
真实接口不可用时如实记录失败，不用 mock 冒充。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import evaluator  # noqa: E402
import experiment_common as common  # noqa: E402
from experiment_ab import A_SPECS  # noqa: E402


def main():
    profile = A_SPECS["A1"]["profile"]
    context = common.base_context()
    items = common.load_base_items()
    extracted = common.make_extracted(profile, context, items)

    runs = []
    for attempt in range(1, 6):
        try:
            raw = evaluator.evaluate_gifts(extracted)
            summary = common.summarize(common.run_engine(extracted, raw))
            runs.append({
                "run": attempt,
                "mode": "真实接口",
                "top": [
                    {"rank": row["rank"], "id": row["id"], "name": row["name"],
                     "total": row["total"], "core": row["core"]}
                    for row in summary["top"]
                ],
                "error": "",
            })
            top = summary["top"]
            names = " / ".join(f"{row['name']}({row['total']})" for row in top)
            print(f"第 {attempt} 次：{names}")
        except Exception as exc:
            runs.append({"run": attempt, "mode": "真实接口失败",
                         "top": [], "error": str(exc)})
            print(f"第 {attempt} 次失败：{exc}")

    payload = {
        "profile": profile,
        "gift_ids": [item["id"] for item in items],
        "priority": context["priority"],
        "temperature": 0.0,
        "seed": 42,
        "note": "5 次仅小规模观察，不能证明任意输入稳定。",
        "runs": runs,
    }
    out = os.path.join(common.ROOT, "experiments", "C_results.json")
    common.write_json(out, payload)
    print(f"\n结果已写入 {out}")


if __name__ == "__main__":
    main()
