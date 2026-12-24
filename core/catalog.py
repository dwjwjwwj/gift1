"""礼物资料库：加载、校验、按名称匹配与按 ID 取用（纯标准库）。"""
import json
from pathlib import Path


CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "gifts.json"
REQUIRED_FIELDS = ("id", "name", "price", "category", "features", "scenes", "source")


def load_catalog(path=None):
    """读取并校验礼物资料库，返回商品列表；格式非法时抛 ValueError。"""
    target = Path(path) if path else CATALOG_PATH

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"礼物资料库不存在：{target}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"礼物资料库不是合法 JSON：{exc}") from exc

    if not isinstance(raw, list):
        raise ValueError("礼物资料库格式非法：顶层应为数组。")

    catalog = []
    seen_ids = set()
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"礼物资料库第 {index} 条格式非法：应为对象。")
        for field in REQUIRED_FIELDS:
            if field not in item:
                raise ValueError(f"礼物资料库第 {index} 条缺少字段：{field}")

        gift_id = item["id"]
        if not isinstance(gift_id, str) or not gift_id.strip():
            raise ValueError(f"礼物资料库第 {index} 条 id 非法。")
        gift_id = gift_id.strip()
        if gift_id in seen_ids:
            raise ValueError(f"礼物资料库存在重复 ID：{gift_id}")
        seen_ids.add(gift_id)

        name = item["name"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"礼物资料库 {gift_id} 的 name 非法。")

        price = item["price"]
        if price is not None:
            if isinstance(price, bool) or not isinstance(price, (int, float)):
                raise ValueError(f"礼物资料库 {gift_id} 的 price 应为正整数或 null。")
            price = int(price)
            if price <= 0:
                raise ValueError(f"礼物资料库 {gift_id} 的 price 应为正整数或 null。")

        for field in ("features", "scenes"):
            value = item[field]
            if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
                raise ValueError(f"礼物资料库 {gift_id} 的 {field} 应为字符串数组。")

        materials = item.get("materials") or []
        if not isinstance(materials, list) or any(not isinstance(x, str) for x in materials):
            raise ValueError(f"礼物资料库 {gift_id} 的 materials 应为字符串数组。")

        catalog.append({
            "id": gift_id,
            "name": name.strip(),
            "price": price,
            "category": str(item["category"]).strip(),
            "features": [x.strip() for x in item["features"] if x.strip()],
            "materials": [x.strip() for x in materials if x.strip()],
            "scenes": [x.strip() for x in item["scenes"] if x.strip()],
            "source": str(item["source"]).strip(),
        })

    if not catalog:
        raise ValueError("礼物资料库为空，请先补充候选礼物。")
    return catalog


def _normalize_name(text):
    """去除全部空白并统一小写，用于简称匹配。"""
    return "".join(str(text or "").split()).lower()


def match_names_to_ids(names, catalog):
    """按名称匹配资料库，返回 (匹配 ID 列表, 未匹配名称列表, 歧义字典)。

    - 先按去空白/忽略大小写后的完整名称精确匹配（同名多 ID 全部选中）；
    - 再尝试唯一包含匹配（如“机械键盘”唯一命中“机械键盘 A”）；
    - 命中多件视为歧义，不自动选中，交由用户手动选择。
    """
    by_name = {}
    for item in catalog:
        by_name.setdefault(_normalize_name(item["name"]), []).append(item)

    matched_ids = []
    unmatched_names = []
    ambiguous = {}

    for name in names:
        key = _normalize_name(name)
        if not key:
            continue

        if key in by_name:
            for item in by_name[key]:
                if item["id"] not in matched_ids:
                    matched_ids.append(item["id"])
            continue

        candidates = [
            item
            for normalized, items in by_name.items()
            if key in normalized
            for item in items
        ]
        if len(candidates) == 1:
            if candidates[0]["id"] not in matched_ids:
                matched_ids.append(candidates[0]["id"])
        elif len(candidates) > 1:
            ambiguous[str(name).strip()] = [item["name"] for item in candidates]
        else:
            unmatched_names.append(str(name).strip())

    return matched_ids, unmatched_names, ambiguous


def get_items_by_ids(gift_ids, catalog):
    """按 ID 取商品，保持传入顺序；存在未知 ID 时抛 ValueError。"""
    by_id = {item["id"]: item for item in catalog}
    missing = [gift_id for gift_id in gift_ids if gift_id not in by_id]
    if missing:
        raise ValueError(f"以下礼物 ID 不在资料库中：{missing}")
    return [by_id[gift_id] for gift_id in gift_ids]


def format_option(item):
    """生成下拉框显示文本：ID ｜ 名称 ｜ 价格。"""
    price = f"{item['price']} 元" if item["price"] is not None else "价格待确认"
    return f"{item['id']} ｜ {item['name']} ｜ {price}"
