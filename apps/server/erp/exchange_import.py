"""积分兑换商品批量导入：模板下载与只读核对预览，仅支持基本单位，绝不写库或直接创建单据。"""
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from . import line_import, retail_core
from .auth import route
from .db import Work
from .rules import ZERO, Stop, cents

router = APIRouter(prefix="/api/exchange-import")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_LINES = 500
MAX_ERRORS = 200
QTY_LIMIT = Decimal("1000000000")
UNIT_POINTS_LIMIT = Decimal("100000000")
TOTAL_POINTS_LIMIT = Decimal("1000000000000")

COLUMNS = {
    "编号或条码": "code_or_barcode",
    "编码或条码": "code_or_barcode",
    "商品编号或条码": "code_or_barcode",
    "编号": "code",
    "货号": "code",
    "商品编号": "code",
    "商品条码": "barcode",
    "条形码": "barcode",
    "条码": "barcode",
    "数量": "qty",
    "单位": "unit",
    "计量单位": "unit",
    "基本单位": "unit",
    "积分": "unit_points",
    "每单位积分": "unit_points",
    "兑换积分": "unit_points",
    "单件积分": "unit_points",
    "每件积分": "unit_points",
    "每件兑换积分": "unit_points",
    "备注": "note",
    "行备注": "note",
}
REQUIRED = ("qty", "unit_points")
TEMPLATE_HEAD = ["商品编号或条码*", "数量*", "基本单位", "每件兑换积分*", "行备注"]


def _strip_zero(s: str) -> str:
    return s.lstrip("0") or "0"


@route(
    router,
    "GET",
    "/template",
    response_class=Response,
    responses={
        200: {
            "description": "积分兑换商品导入模板",
            "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def template(w: Work):
    retail_core.exchange_access(w)
    if w.warehouses == []:
        raise Stop(403, "你还没有能用的仓库，不能下载积分兑换导入模板")
    from . import sheets

    sample = ["00001", 2, "", 15, sheets.SAMPLE]
    note = (
        "带 * 的必须填。仅支持基本单位出库，不支持大单位或大单位条码；基本单位可留空（留空按商品基本单位带入），"
        "填写时须与商品基本单位完全一致。商品编号或条码须与资料完全一致，前导零请设为文本格式。"
        "数量和每件兑换积分均须大于 0，且同一商品只能出现一行。"
    )
    return await sheets.sheet("积分兑换商品导入模板", TEMPLATE_HEAD, [sample], note)


@route(router, "POST", "/preview")
async def preview(
    w: Work,
    request: Request,
    party: int,
    warehouse: int,
    remaining: Annotated[int | None, Query(ge=0, le=MAX_LINES)] = None,
):
    """只读核对上传的积分兑换 Excel：校验权限、限仓、限本人、已建档客户、基本单位、数量与积分，不写库不泄露成本。"""
    retail_core.exchange_access(w)
    if w.warehouses == []:
        raise Stop(403, "你还没有能用的仓库，不能导入积分兑换商品")
    w.in_warehouse(warehouse)
    wh_row = await w.db.fetchrow("SELECT id, name, active FROM warehouse WHERE id = $1", warehouse)
    if wh_row is None:
        raise Stop(422, "仓库不存在或已停用")
    if not wh_row["active"]:
        raise Stop(409, f"仓库“{wh_row['name']}”已停用")

    await retail_core.customer(w, party, member=True)
    party_name = await w.db.fetchval("SELECT name FROM party WHERE id = $1", party) or ""
    available_points = await retail_core.balance(w, party)

    col_map, raw_rows = await line_import.read_workbook(request, columns=COLUMNS, required=REQUIRED)
    if not (set(col_map) & {"code_or_barcode", "code", "barcode"}):
        raise Stop(422, "找不到商品编号或条码列，请用下载的模板填写")

    limit = MAX_LINES if remaining is None else min(MAX_LINES, remaining)

    # 第一步：逐行语法解析与正数、小数位校验
    parsed_rows = []
    all_keys: set[str] = set()
    for row_no, cells in raw_rows:
        row_errs: list[tuple[str, str, str]] = []
        if "code_or_barcode" in col_map:
            key, err = line_import._parse_key(cells.get("code_or_barcode"), "商品编号或条码")
            code_val, bar_val = "", ""
            if err:
                row_errs.append(("code_or_barcode", "format", err))
            elif not key:
                row_errs.append(("code_or_barcode", "missing", "商品编号或条码没有填"))
            else:
                all_keys.add(key)
        else:
            key = ""
            code_val, err_c = line_import._parse_key(cells.get("code"), "商品编号")
            bar_val, err_b = line_import._parse_key(cells.get("barcode"), "条码")
            if err_c:
                row_errs.append(("code", "format", err_c))
            if err_b:
                row_errs.append(("barcode", "format", err_b))
            if not err_c and not err_b and not code_val and not bar_val:
                row_errs.append(("code", "missing", "商品编号和条码没有填"))
            if code_val:
                all_keys.add(code_val)
            if bar_val:
                all_keys.add(bar_val)

        qty_val, err_q = line_import._parse_decimal(cells.get("qty"), "数量", w.qty_digits, QTY_LIMIT, allow_zero=False)
        if err_q:
            row_errs.append(("qty", "invalid", err_q))
        elif qty_val is None:
            row_errs.append(("qty", "missing", "数量没有填"))

        unit_val, err_u = line_import._parse_unit(cells.get("unit"))
        if err_u:
            row_errs.append(("unit", "invalid", err_u))

        up_val, err_up = line_import._parse_decimal(
            cells.get("unit_points"), "每件兑换积分", 4, UNIT_POINTS_LIMIT, allow_zero=False,
        )
        if err_up:
            row_errs.append(("unit_points", "invalid", err_up))
        elif up_val is None:
            row_errs.append(("unit_points", "missing", "每件兑换积分没有填"))

        line_points = None
        if qty_val is not None and up_val is not None:
            lp = cents(qty_val * up_val)
            if lp <= ZERO:
                row_errs.append(("unit_points", "invalid", "行兑换积分须大于 0"))
            elif lp >= TOTAL_POINTS_LIMIT:
                row_errs.append(("unit_points", "invalid", "行兑换积分数字太大"))
            else:
                line_points = lp

        note_val, err_n = line_import._parse_note(cells.get("note"))
        if err_n:
            row_errs.append(("note", "invalid", err_n))

        parsed_rows.append({
            "row": row_no,
            "key": key,
            "code": code_val,
            "barcode": bar_val,
            "qty": qty_val,
            "unit": unit_val,
            "unit_err": bool(err_u),
            "unit_points": up_val,
            "points": line_points,
            "note": note_val,
            "errs": row_errs,
        })

    # 第二步：只读精确查询商品与大单位（不查任何成本、进价、售价字段；RLS 自动隔离企业）
    key_list = sorted(all_keys)
    prod_rows = (
        await w.db.fetch(
            """SELECT id, code, name, spec, unit, barcode, active
               FROM product
               WHERE code = ANY($1) OR barcode = ANY($1)
                  OR id IN (SELECT product FROM product_unit WHERE barcode = ANY($1))""",
            key_list,
        )
        if key_list
        else []
    )
    goods = {r["id"]: dict(r) for r in prod_rows}
    unit_rows = (
        await w.db.fetch(
            "SELECT product, name, barcode FROM product_unit WHERE product = ANY($1) ORDER BY factor",
            list(goods),
        )
        if goods
        else []
    )
    aux_units_by_prod: dict[int, set[str]] = {}
    by_code: dict[str, dict] = {}
    by_base_bar: dict[str, dict] = {}
    by_unit_bar: dict[str, tuple[dict, dict]] = {}
    for p in goods.values():
        if p["code"]:
            by_code[p["code"]] = p
        if p["barcode"]:
            by_base_bar[p["barcode"]] = p
    for u in unit_rows:
        ud = dict(u)
        aux_units_by_prod.setdefault(ud["product"], set()).add(ud["name"])
        if ud["barcode"] and ud["product"] in goods:
            by_unit_bar[ud["barcode"]] = (goods[ud["product"]], ud)

    # 检测未匹配的全数字编号/条码是否疑似被表格去掉前导零
    unmatched_digits = {
        _strip_zero(k_val)
        for k_val in all_keys
        if k_val.isdigit() and k_val not in by_code and k_val not in by_base_bar and k_val not in by_unit_bar
    }
    zero_hints: dict[str, list[str]] = {}
    if unmatched_digits:
        hint_rows = await w.db.fetch(
            """SELECT code AS val FROM product
               WHERE active AND code ~ '^[0-9]+$' AND coalesce(nullif(ltrim(code, '0'), ''), '0') = ANY($1)
               UNION ALL
               SELECT barcode AS val FROM product
               WHERE active AND barcode ~ '^[0-9]+$' AND coalesce(nullif(ltrim(barcode, '0'), ''), '0') = ANY($1)""",
            sorted(unmatched_digits),
        )
        for hr in hint_rows:
            val = hr["val"]
            if val.startswith("0"):
                zero_hints.setdefault(_strip_zero(val), []).append(val)

    def not_found_msg(val: str, label: str) -> tuple[str, str]:
        if val.isdigit():
            hints = [h for h in zero_hints.get(_strip_zero(val), ()) if h != val]
            if hints:
                sample_hint = "、".join(sorted(set(hints))[:3])
                return (
                    "leading_zero",
                    f"{label}“{val}”未找到，疑似前导零被表格去掉（资料中有 {sample_hint}），请设为文本格式保留前导零后再导入",
                )
        return "not_found", f"找不到{label}为“{val}”的商品"

    # 第三步：逐行核对精确匹配、停用、仅基本单位、重复与上限
    errors: list[dict] = []
    if len(raw_rows) > limit:
        overflow_row = raw_rows[limit][0]
        if limit == 0:
            msg = f"第 {overflow_row} 行 当前兑换单已达 {MAX_LINES} 行上限，不能再导入"
        else:
            msg = f"第 {overflow_row} 行 起超出当前兑换单最多可导入 {limit} 行的上限（表格共 {len(raw_rows)} 行，请删减后再导入）"
        errors.append({"row": overflow_row, "field": "row", "code": "limit", "message": msg})

    seen_products: dict[int, int] = {}
    valid_items: list[dict] = []

    for item in parsed_rows:
        n = item["row"]
        row_errs = list(item["errs"])
        matched_prod = None

        if "code_or_barcode" in col_map:
            val = item["key"]
            if val:
                c_hit = by_code.get(val)
                b_hit = by_base_bar.get(val)
                u_hit = by_unit_bar.get(val)
                prods: dict[int, dict] = {}
                for p in (c_hit, b_hit, u_hit[0] if u_hit else None):
                    if p is not None:
                        prods[p["id"]] = p
                if not prods:
                    code_err, msg = not_found_msg(val, "编号或条码")
                    row_errs.append(("code_or_barcode", code_err, msg))
                elif len(prods) > 1:
                    names = "、".join(p["name"] for p in list(prods.values())[:3])
                    row_errs.append((
                        "code_or_barcode",
                        "ambiguous",
                        f"编号或条码“{val}”同时匹配多个商品（{names}），存在歧义，请改用明确编号或分列填写",
                    ))
                elif u_hit and not c_hit and not b_hit:
                    up_prod, up_unit = u_hit
                    if not up_prod["active"]:
                        row_errs.append(("product", "inactive", f"商品“{up_prod['name']}”已停用，不能导入"))
                    row_errs.append((
                        "code_or_barcode",
                        "non_base_unit",
                        f"条码“{val}”对应“{up_prod['name']}”的大单位（{up_unit['name']}），积分兑换仅支持基本单位（{up_prod['unit']}）",
                    ))
                else:
                    cand = next(iter(prods.values()))
                    if c_hit and u_hit and not item["unit"]:
                        row_errs.append((
                            "unit",
                            "ambiguous",
                            f"编号或条码“{val}”同时匹配“{cand['name']}”的商品编号和大单位“{u_hit[1]['name']}”条码，请明确填写基本单位“{cand['unit']}”",
                        ))
                    else:
                        matched_prod = cand
        else:
            c_val, b_val = item["code"], item["barcode"]
            c_hit = by_code.get(c_val) if c_val else None
            b_hit = by_base_bar.get(b_val) if b_val else None
            u_hit = by_unit_bar.get(b_val) if b_val else None
            if c_val and c_hit is None:
                code_err, msg = not_found_msg(c_val, "商品编号")
                row_errs.append(("code", code_err, msg))
            if b_val and b_hit is None and u_hit is None:
                code_err, msg = not_found_msg(b_val, "条码")
                row_errs.append(("barcode", code_err, msg))
            if u_hit is not None:
                up_prod, up_unit = u_hit
                if c_hit and c_hit["id"] != up_prod["id"]:
                    row_errs.append(("barcode", "ambiguous", f"商品编号“{c_val}”与条码“{b_val}”不是同一个商品，存在歧义"))
                else:
                    if not up_prod["active"]:
                        row_errs.append(("product", "inactive", f"商品“{up_prod['name']}”已停用，不能导入"))
                    row_errs.append((
                        "barcode",
                        "non_base_unit",
                        f"条码“{b_val}”对应“{up_prod['name']}”的大单位（{up_unit['name']}），积分兑换仅支持基本单位（{up_prod['unit']}）",
                    ))
            elif c_hit and b_hit and c_hit["id"] != b_hit["id"]:
                row_errs.append(("barcode", "ambiguous", f"商品编号“{c_val}”与条码“{b_val}”不是同一个商品，存在歧义"))
            elif c_hit or b_hit:
                matched_prod = c_hit or b_hit

        final_unit = None
        if matched_prod is not None:
            if not matched_prod["active"]:
                row_errs.append(("product", "inactive", f"商品“{matched_prod['name']}”已停用，不能导入"))
            else:
                base_unit = matched_prod["unit"]
                if not item["unit_err"]:
                    if item["unit"] and item["unit"] != base_unit:
                        if item["unit"] in aux_units_by_prod.get(matched_prod["id"], ()):
                            row_errs.append((
                                "unit",
                                "non_base_unit",
                                f"商品“{matched_prod['name']}”填写的是大单位“{item['unit']}”，积分兑换仅支持基本单位（{base_unit}）",
                            ))
                        else:
                            row_errs.append((
                                "unit",
                                "invalid",
                                f"商品“{matched_prod['name']}”的基本单位是“{base_unit}”，与填写的“{item['unit']}”不一致",
                            ))
                    else:
                        final_unit = base_unit

                if matched_prod["id"] in seen_products:
                    prev = seen_products[matched_prod["id"]]
                    row_errs.append((
                        "product",
                        "duplicate",
                        f"商品“{matched_prod['name']}”与第 {prev} 行重复，请合并后再导入",
                    ))
                else:
                    seen_products[matched_prod["id"]] = n

        if row_errs:
            for field, code, msg in row_errs:
                errors.append({"row": n, "field": field, "code": code, "message": f"第 {n} 行 {msg}"})
        else:
            valid_items.append({
                "row": n,
                "product": matched_prod,
                "unit": final_unit,
                "qty": item["qty"],
                "unit_points": item["unit_points"],
                "points": item["points"],
                "note": item["note"],
            })

    doc_points = sum((x["points"] for x in valid_items), ZERO)
    if not errors and doc_points >= TOTAL_POINTS_LIMIT:
        errors.append({
            "row": valid_items[-1]["row"],
            "field": "unit_points",
            "code": "invalid",
            "message": "整单兑换积分合计超出上限",
        })

    if errors:
        return {
            "ok": False,
            "party": party,
            "party_name": party_name,
            "warehouse": warehouse,
            "warehouse_name": wh_row["name"],
            "available_points": available_points,
            "doc_points": ZERO,
            "insufficient_points": False,
            "shortfall_points": ZERO,
            "total": len(raw_rows),
            "valid_count": len(valid_items),
            "error_count": len(errors),
            "limit": limit,
            "rows": [],
            "errors": errors[:MAX_ERRORS],
        }

    # 只查当前选中仓库的库存数量，绝不触碰成本或进价
    product_ids = sorted({x["product"]["id"] for x in valid_items})
    # 能在这个仓开单，不等于能查这个仓的库存。无权时不返回数量，也不显示成零。
    see_stock = w.can_query_stock(warehouse)
    stock_rows = (
        await w.db.fetch(
            "SELECT product, qty FROM stock WHERE warehouse = $1 AND product = ANY($2)",
            warehouse,
            product_ids,
        )
        if product_ids and see_stock
        else []
    )
    stock_map = {r["product"]: r["qty"] for r in stock_rows}

    out_rows = [
        {
            "row": x["row"],
            "product": {
                "id": x["product"]["id"],
                "code": x["product"]["code"],
                "barcode": x["product"]["barcode"],
                "name": x["product"]["name"],
                "spec": x["product"]["spec"],
                "unit": x["product"]["unit"],
                **({"stock": stock_map.get(x["product"]["id"], ZERO)} if see_stock else {}),
                "active": True,
            },
            "unit": x["unit"],
            "qty": x["qty"],
            "unit_points": x["unit_points"],
            "points": x["points"],
            "note": x["note"],
        }
        for x in valid_items
    ]
    shortfall = max(doc_points - available_points, ZERO)
    return {
        "ok": True,
        "party": party,
        "party_name": party_name,
        "warehouse": warehouse,
        "warehouse_name": wh_row["name"],
        "available_points": available_points,
        "doc_points": doc_points,
        "insufficient_points": doc_points > available_points,
        "shortfall_points": shortfall,
        "total": len(raw_rows),
        "valid_count": len(out_rows),
        "error_count": 0,
        "limit": limit,
        "rows": out_rows,
        "errors": [],
    }
