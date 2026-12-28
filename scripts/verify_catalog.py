"""扩库后资料库与简称/预算/禁忌/缺价/引擎回归验证（纯本地，不调真实接口）。

用法：python scripts/verify_catalog.py
结果：experiments/catalog_verify.json
"""
import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import catalog  # noqa: E402
import experiment_common as common  # noqa: E402

PROFILE = copy.deepcopy(common.empty_profile())
PROFILE["core_interests"] = ["打游戏"]
PROFILE["current_needs"] = ["希望升级键盘"]

results = []


def check(name, ok, detail):
    results.append({"name": name, "passed": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name} | {detail}")


def run(items, context, score_map=None, corrupt=None):
    extracted = common.make_extracted(PROFILE, context, items)
    if score_map is None:
        score_map = {
            item["id"]: {d: 80 for d in common.DIMS} for item in items
        }
    raw = common.mock_raw(PROFILE, context, items, score_map)
    if corrupt:
        corrupt(raw)
    return common.run_engine(extracted, raw)


CATALOG = catalog.load_catalog()
BY_ID = {item["id"]: item for item in CATALOG}

# ---------------------------------------------------------------- 1. 加载
check("1.1 数量 30 件", len(CATALOG) == 30, f"实际 {len(CATALOG)}")
ids = [item["id"] for item in CATALOG]
check("1.2 ID 唯一且 G001-G030 连续",
      len(set(ids)) == len(ids) and ids == [f"G{i:03d}" for i in range(1, 31)],
      f"{ids[0]}..{ids[-1]}")
required = ("id", "name", "price", "category", "features", "materials", "scenes", "source")
field_ok = all(all(k in item for k in required) for item in CATALOG)
price_ok = all(
    item["price"] is None or (isinstance(item["price"], int) and item["price"] > 0)
    for item in CATALOG
)
mat_ok = all(
    isinstance(item["materials"], list) and all(isinstance(x, str) for x in item["materials"])
    and 1 <= len(item["materials"]) <= 3 or item["id"] == "G011"
    for item in CATALOG
)
names = [item["name"] for item in CATALOG]
check("1.3 字段齐全/价格合法/materials 合法（G011 允许空）",
      field_ok and price_ok and mat_ok and len(set(names)) == len(names),
      f"字段={field_ok} 价格={price_ok} materials={mat_ok} 名称唯一={len(set(names)) == len(names)}")
null_prices = sorted(item["id"] for item in CATALOG if item["price"] is None)
check("1.4 缺价商品不超过 2 件", null_prices == ["G022", "G027"], f"null={null_prices}")

# ---------------------------------------------------------------- 2. 原 5 件不变
expected_first5 = {
    "G001": ("机械键盘 A", 249, "数码"),
    "G002": ("电脑双肩包 B", 159, "箱包"),
    "G003": ("绘画工具套装 C", 89, "文具"),
    "G004": ("动漫摆件 D", 129, "摆件"),
    "G005": ("银色手链 E", 199, "饰品"),
}
unchanged = all(
    BY_ID[gid]["name"] == name and BY_ID[gid]["price"] == price
    and BY_ID[gid]["category"] == category
    for gid, (name, price, category) in expected_first5.items()
)
check("2. G001-G005 名称/价格/类别未变", unchanged,
      json.dumps({g: [BY_ID[g]["name"], BY_ID[g]["price"]] for g in expected_first5},
                 ensure_ascii=False))

# ---------------------------------------------------------------- 3. 简称匹配
m1, u1, a1 = catalog.match_names_to_ids(["机械键盘"], CATALOG)
check("3.1 “机械键盘”歧义 G001+G030",
      m1 == [] and set(a1.get("机械键盘", [])) == {"机械键盘 A", "机械键盘 B"},
      f"matched={m1} ambiguous={a1}")
m2, u2, a2 = catalog.match_names_to_ids(["香薰"], CATALOG)
check("3.2 “香薰”歧义 G016+G023",
      m2 == [] and set(a2.get("香薰", [])) == {"香薰蜡烛", "香薰礼盒"},
      f"matched={m2} ambiguous={a2}")
m3, _, _ = catalog.match_names_to_ids(["电脑双肩包"], CATALOG)
check("3.3 “电脑双肩包”唯一 G002", m3 == ["G002"], f"matched={m3}")
m4, _, _ = catalog.match_names_to_ids(["绘画工具"], CATALOG)
check("3.4 “绘画工具”唯一 G003", m4 == ["G003"], f"matched={m4}")
m5, u5, _ = catalog.match_names_to_ids(["太空火箭模型"], CATALOG)
check("3.5 未命中进 unmatched", m5 == [] and u5 == ["太空火箭模型"], f"unmatched={u5}")

# 同名不同 ID（内存构造，不污染资料库）
same_name_items = [
    {"id": "T01", "name": "同款测试礼物", "price": 100, "category": "测试",
     "features": ["特点一"], "materials": ["材质A"], "scenes": ["测试"], "source": "模拟教学数据"},
    {"id": "T02", "name": "同款测试礼物", "price": 120, "category": "测试",
     "features": ["特点二"], "materials": ["材质B"], "scenes": ["测试"], "source": "模拟教学数据"},
]
m6, _, _ = catalog.match_names_to_ids(["同款测试礼物"], same_name_items)
check("3.6 同名不同 ID 匹配返回两个 ID", set(m6) == {"T01", "T02"}, f"matched={m6}")

# ---------------------------------------------------------------- 4. 预算（含等号）
budget_items = [BY_ID["G001"], BY_ID["G002"], BY_ID["G003"], BY_ID["G004"], BY_ID["G005"]]
equal_item = {"id": "G900", "name": "恰好150元测试物", "price": 150, "category": "测试",
              "features": ["特点"], "materials": ["材质"], "scenes": ["测试"],
              "source": "模拟教学数据"}
r = run(budget_items + [equal_item], common.base_context(budget_max=150))
budget_removed = {gid: reason for gid, reason in r["interception_reasons"].items()
                  if "超出上限" in reason}
check("4. 预算150：249/159/199 排除，89/129/150 保留",
      set(budget_removed) == {"G001", "G002", "G005"}
      and "G003" not in r["removed"] and "G004" not in r["removed"]
      and "G900" in [item["id"] for item in r["results"]],
      f"超支={sorted(budget_removed)}；排名={[x['id'] for x in r['results']]}")

# ---------------------------------------------------------------- 5. 禁忌
def taboo_run(taboo, ids):
    items = [BY_ID[i] for i in ids]
    return run(items, common.base_context(taboos=[taboo]))


r = taboo_run("香水", ["G026", "G024", "G016", "G023"])
check("5.1 禁忌“香水”命中 G026；G024 否定不拦；G016/G023 不含“香水”二字",
      "G026" in r["removed"] and "G024" not in r["removed"]
      and "G016" not in r["removed"] and "G023" not in r["removed"],
      f"removed={r['removed']}；{r['interception_reasons']}")
r = taboo_run("香精", ["G016", "G023", "G001"])
check("5.2 禁忌“香精”命中 G016/G023",
      set(r["removed"]) == {"G016", "G023"}, f"removed={r['removed']}")
r = taboo_run("饰品", ["G005", "G001"])
check("5.3 禁忌“饰品”按类别命中 G005",
      "G005" in r["removed"] and "类别" in r["interception_reasons"]["G005"],
      r["interception_reasons"].get("G005", ""))
r = taboo_run("海鲜", ["G009", "G001"])
check("5.4 禁忌“海鲜”命中 G009 材质",
      "G009" in r["removed"] and "材质" in r["interception_reasons"]["G009"],
      r["interception_reasons"].get("G009", ""))
r = taboo_run("坚果", ["G012", "G011", "G001"])
check("5.5 坚果命中 G012；G011 缺 materials 进待确认",
      "G012" in r["removed"] and "G011" in r["taboo_unknown_ids"]
      and "G011" not in [x["id"] for x in r["results"]],
      f"removed={r['removed']} unknown={r['taboo_unknown_ids']}")

# ---------------------------------------------------------------- 6. 缺价
r = run([BY_ID["G022"], BY_ID["G027"], BY_ID["G001"]], common.base_context())
unknown_ids = {item["id"] for item in r["price_unknown_recommendations"]}
check("6. G022/G027 缺价进待确认、不参与排名",
      {"G022", "G027"} <= unknown_ids
      and all(x["id"] == "G001" for x in r["results"]),
      f"price_unknown={sorted(unknown_ids)}")

# ---------------------------------------------------------------- 7. 引擎回归
reg_ids = ["G001", "G015", "G021"]
reg_items = [BY_ID[i] for i in reg_ids]
r = run(reg_items, common.base_context())
check("7.1 ID 主键关联、固定四维、证据通过",
      [x["id"] for x in r["results"]] and r["no_ranked_reason"] is None,
      f"排名={[x['id'] for x in r['results']]}；权重={r['weights']}")
check("7.2 T05 权重合计 100",
      abs(sum(r["weights"].values()) - 100) < 1e-6, str(r["weights"]))

r = run(reg_items, common.base_context(), corrupt=lambda raw: raw["scores"]["G015"].__setitem__(
    "兴趣匹配", 70))
check("7.3 T03 非法分判评分无效、不补分",
      "G015" in [x["id"] for x in r["invalid_scoring"]]
      and "G015" not in [x["id"] for x in r["results"]],
      str([x["reasons"] for x in r["invalid_scoring"]]))

r = run(reg_items, common.base_context(), corrupt=lambda raw: (
    raw["scores"]["G021"].__setitem__("当前需求匹配", "unknown"),
    raw["evidence"]["G021"].pop("当前需求匹配", None)))
check("7.4 T04 unknown 判信息不足、不转分",
      "G021" in [x["id"] for x in r["info_insufficient"]]
      and "G021" not in [x["id"] for x in r["results"]],
      str([x["unknown_dimensions"] for x in r["info_insufficient"]]))

r = run(reg_items, common.base_context(), corrupt=lambda raw: raw["evidence"]["G001"][
    "兴趣匹配"].__setitem__("profile_evidence", "P99: 打游戏"))
check("7.5 T06 证据编号不存在判待核对",
      "G001" in [x["id"] for x in r["evidence_unverified"]]
      and "G001" not in [x["id"] for x in r["results"]],
      str([x["dimensions"] for x in r["evidence_unverified"]]))

# 同名不同 ID 在引擎中各自独立
r = run(same_name_items, common.base_context())
check("7.6 同名不同 ID 引擎结果各自独立",
      {x["id"] for x in r["results"]} == {"T01", "T02"},
      f"排名={[(x['id'], x['total']) for x in r['results']]}")

# ---------------------------------------------------------------- AppTest 页面选项
try:
    from core import extractor as extractor_mod
    from streamlit.testing.v1 import AppTest

    def fake_extract(*args, **kwargs):
        return {
            "gifts": "机械键盘 A,电脑双肩包 B",
            "profile": {k: [] for k in common.empty_profile()},
            "gift_context": {"relationship": "同学", "occasion": "生日",
                              "budget_max": 300, "priority": "实用优先", "taboos": []},
        }

    extractor_mod.call_llm = lambda *a, **k: (True, fake_extract())
    at = AppTest.from_file(os.path.join(ROOT, "app.py"))
    at.run(timeout=30)
    next(w for w in at.text_area if w.key == "raw_input").set_value("预算300")
    next(b for b in at.button if b.label == "解析需求").click()
    at.run(timeout=30)
    multiselect = next(w for w in at.multiselect if w.key == "gift_ids_input")
    option_texts = [str(o) for o in multiselect.options]
    option_fields_ok = True
    for item, text in zip(CATALOG, option_texts):
        price_text = f"{item['price']} 元" if item["price"] is not None else "价格待确认"
        expected = catalog.format_option(item)
        matched = item["id"] in text and item["name"] in text and price_text in text
        option_fields_ok = option_fields_ok and matched and expected.startswith(f"{item['id']} ｜ ")
    selected_caption_ok = any("已选 2 件" in caption.value for caption in at.caption)
    details_expander = next((e for e in at.expander if e.label == "查看已选礼物资料"), None)
    detail_frames = [
        df.value for df in at.dataframe
        if hasattr(df.value, "columns") and "ID" in getattr(df.value, "columns", [])
    ]
    details_ok = False
    detail_ids = []
    if details_expander is not None and len(detail_frames) == 1:
        detail_df = detail_frames[0]
        detail_ids = list(detail_df["ID"])
        details_ok = (
            detail_ids == multiselect.value
            and list(detail_df["名称"]) == [BY_ID[gid]["name"] for gid in multiselect.value]
        )
    app_ok = (
        len(option_texts) == 30
        and option_fields_ok
        and len(multiselect.value) < 30
        and selected_caption_ok
        and details_expander is not None
        and details_ok
    )
    check("8. 页面 30 项选项含 ID/名称/价格、默认不全选、已选摘要与资料表正常",
          app_ok,
          f"选项数={len(option_texts)} 默认选中={multiselect.value} "
          f"样例={option_texts[0]}；字段片段全部命中={option_fields_ok}；"
          f"已选摘要={selected_caption_ok}；资料展开器={details_expander is not None}；"
          f"资料表IDs={detail_ids}；30项列表视觉长度未做浏览器检查")
except Exception as exc:  # AppTest 环境问题不影响引擎结论
    check("8. 页面 multiselect 验证（AppTest）", False, f"异常：{exc}")

out = os.path.join(ROOT, "experiments", "catalog_verify.json")
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, "w", encoding="utf-8") as handle:
    json.dump({"total": len(CATALOG), "checks": results}, handle,
              ensure_ascii=False, indent=2)

failed = [item for item in results if not item["passed"]]
print(f"\n{len(results) - len(failed)}/{len(results)} 通过；结果写入 {out}")
if failed:
    sys.exit(1)
