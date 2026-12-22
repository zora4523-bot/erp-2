"""原单退货 Excel 模板下载与只读商品导入核对，绝不直接记账、保存、退款或锁原单。"""
import datetime as dt
import math
import re
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from . import docs, line_import
from .auth import route
from .db import Work, plain
from .rules import ZERO, Stop

router = APIRouter(prefix="/api/return-import")
SrcId = Annotated[int, Query(gt=0)]
XLSX = line_import.XLSX
LINE_NO_LIMIT = Decimal(1_000_000)

TEMPLATE_HEAD = [
    "原小票号*",
    "原单行号*",
    "商品编号",
    "条码",
    "商品名称",
    "规格",
    "原单单位*",
    "赠品",
    "原购数量",
    "可退数量",
    "本次退货数量*",
]

COLUMNS = {
    "小票号": "ticket_no",
    "原单号": "ticket_no",
    "原小票号": "ticket_no",
    "行号": "src_line",
    "原单行号": "src_line",
    "商品编号": "code",
    "商品条码": "barcode",
    "条码": "barcode",
    "商品名称": "name",
    "规格": "spec",
    "单位": "unit",
    "原单单位": "unit",
    "赠品": "gift",
    "原购数量": "orig_qty",
    "剩余可退": "max_qty",
    "剩余可退数量": "max_qty",
    "可退数量": "max_qty",
    "退货数量": "qty",
    "本次退货": "qty",
    "本次退货数量": "qty",
}
REQUIRED = ("ticket_no", "src_line", "unit", "qty")


def _clean_dec(val: Decimal) -> Decimal:
    return ZERO if val == 0 else val


def _max_return_qty(line, digits: int) -> Decimal:
    left = line["base"] - line["done"]
    if left <= ZERO or line["factor"] <= ZERO:
        return ZERO
    if not line["done"]:
        return line["qty"]  # 原始单位换算有舍入，整行按当时数量退
    step = Decimal(1).scaleb(-max(6, digits, -left.normalize().as_tuple().exponent))
    return _clean_dec((left / line["factor"]).quantize(step, ROUND_DOWN))


def _parse_line_no(c: line_import.CellInfo | None) -> tuple[int | None, str | None]:
    if c is None or not line_import._is_filled(c):
        return None, None
    val, err = line_import._parse_decimal(c, "原单行号", 0, LINE_NO_LIMIT, allow_zero=False)
    if err:
        if "0 位小数" in err:
            return None, "原单行号须为正整数"
        return None, err
    if val is None:
        return None, None
    return int(val), None


def _parse_name(c: line_import.CellInfo | None) -> tuple[str, str | None]:
    if c is None or not line_import._is_filled(c):
        return "", None
    if c.data_type == "f":
        return "", "商品名称包含公式，请改为纯文本后再导入"
    if c.data_type == "e":
        return "", f"商品名称包含表格错误值（{c.value}），请修正后再导入"
    v = c.value
    if isinstance(v, (bool, dt.date, dt.datetime, dt.time)):
        return "", "商品名称格式不对"
    s = str(int(v)) if isinstance(v, float) and math.isfinite(v) and v.is_integer() else str(v).strip()
    if len(s) > 100:
        return "", "商品名称太长（最多 100 个字）"
    return s, None


def _parse_gift(c: line_import.CellInfo | None) -> tuple[bool | None, str | None]:
    if c is None or not line_import._is_filled(c):
        return None, None
    if c.data_type == "f":
        return None, "赠品列包含公式，请改为纯文本后再导入"
    if c.data_type == "e":
        return None, f"赠品列包含表格错误值（{c.value}），请修正后再导入"
    v = c.value
    if isinstance(v, bool):
        return v, None
    if isinstance(v, (dt.date, dt.datetime, dt.time, int, float, Decimal)):
        return None, "赠品列格式不对，请留空或填“是”"
    s = str(v).strip()
    if s in ("是", "赠", "赠品"):
        return True, None
    if s in ("否", "正常"):
        return False, None
    return None, f"赠品列“{s}”格式不对，请留空或填“是”"


async def _load_origin(w: Work, src: int) -> tuple[dict, list[dict]]:
    """纯只读查询原零售销售小票及明细，不对原单加写锁，也不查询任何金额和成本字段。"""
    w.need("sale.view", "sale.edit")
    if w.warehouses is not None and not w.warehouses:
        raise Stop(403, "这个仓库不在你的范围内")
    row = await w.db.fetchrow(
        """SELECT d.id, d.no, d.type, d.status, d.closed, d.date, d.party, d.warehouse,
                  d.maker, d.salesman, d.version,
                  wh.name AS warehouse_name, p.name AS party_name,
                  t.kind AS ticket_kind
           FROM doc d
           LEFT JOIN retail_ticket t ON t.doc = d.id
           LEFT JOIN warehouse wh ON wh.id = d.warehouse
           LEFT JOIN party p ON p.id = d.party
           WHERE d.id = $1""",
        src,
    )
    if row is None:
        if w.warehouses is not None:
            raise Stop(403, "找不到这张单，或这个仓库不在你的范围内")
        raise Stop(404, "找不到这张单")
    d = dict(row)
    w.in_warehouse(d["warehouse"])
    if not docs.mine(w, d):
        raise Stop(403, "这张单不是你经手的")
    if d["ticket_kind"] != "sale" or d["type"] != "sale" or d["status"] != "done" or d["closed"]:
        raise Stop(409, "请选择有效的零售小票")
    lines = [
        dict(r)
        for r in await w.db.fetch(
            """SELECT l.n, l.product, l.name, l.spec, l.unit, l.factor, l.qty, l.base, l.done, l.gift,
                      p.code, p.barcode, p.unit AS base_unit, p.active AS product_active
               FROM doc_line l
               JOIN product p ON p.id = l.product
               WHERE l.doc = $1
               ORDER BY l.n ASC""",
            src,
        )
    ]
    return d, lines


@route(
    router,
    "GET",
    "/template",
    "sale.view",
    response_class=Response,
    responses={
        200: {
            "description": "原单退货商品导入模板 Excel 工作簿",
            "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def template(w: Work, src: SrcId):
    """导出已选原零售小票的可退商品模板，仅列当前可退行，不含任何金额和成本。"""
    from . import sheets

    d, lines = await _load_origin(w, src)
    has_left = False
    data_rows: list[list] = []
    for x in lines:
        max_qty = _max_return_qty(x, w.qty_digits)
        if max_qty <= ZERO:
            continue
        has_left = True
        if not x["product_active"]:
            continue
        data_rows.append([
            str(d["no"]),
            int(x["n"]),
            str(x["code"] or ""),
            str(x["barcode"] or ""),
            str(x["name"] or ""),
            str(x["spec"] or ""),
            str(x["unit"] or ""),
            "是" if x["gift"] else "",
            _clean_dec(x["qty"]),
            max_qty,
            None,
        ])
    if not has_left:
        raise Stop(409, "这张小票的商品已经全部退完，没有可退商品")
    if not data_rows:
        raise Stop(409, "这张小票的可退商品均已停用，无法导出退货模板")

    safe_no = re.sub(r"[\\/*?:\[\]]", "-", str(d["no"]))
    title = f"原单退货模板-{safe_no}"
    note = (
        f"原小票 {d['no']}（日期 {d['date']}，仓库 {d['warehouse_name'] or ''}，"
        f"客户 {d['party_name'] or '散客'}）可退商品模板。"
        "只需填写“本次退货数量”，不退的商品留空即可；"
        "请勿修改原小票号、原单行号、商品信息和原单单位。"
        "导入仅核对并回填退货数量，需再次核算退款与扣分后才能提交。"
    )
    return await sheets.sheet(title, TEMPLATE_HEAD, data_rows, note)


@route(router, "POST", "/preview", "sale.view")
async def preview(w: Work, request: Request, src: SrcId):
    """只读核对上传的原单退货 .xlsx，整批校验票号、原单行号、单位、商品信息与剩余可退余量，绝不写库或锁原单。"""
    d, lines = await _load_origin(w, src)
    if not any(_max_return_qty(x, w.qty_digits) > ZERO for x in lines):
        raise Stop(409, "这张小票的商品已经全部退完，没有剩余可退数量")

    col_map, raw_rows = await line_import.read_workbook(request, columns=COLUMNS, required=REQUIRED)
    lines_by_n = {x["n"]: x for x in lines}

    filled_count = 0
    skipped_count = 0
    seen_lines: dict[int, int] = {}
    valid_items: list[dict] = []
    errors: list[dict] = []
    unit_step = Decimal(1).scaleb(-max(6, w.qty_digits))

    for row_no, cells in raw_rows:
        qty_cell = cells.get("qty")
        ticket_cell = cells.get("ticket_no")

        if qty_cell is None or not line_import._is_filled(qty_cell):
            if ticket_cell is not None and line_import._is_filled(ticket_cell):
                t_no, err_t = line_import._parse_key(ticket_cell, "原小票号")
                if err_t:
                    errors.append({"row": row_no, "field": "ticket_no", "code": "format", "message": f"第 {row_no} 行 {err_t}"})
                    continue
                if t_no and t_no != d["no"]:
                    errors.append({
                        "row": row_no,
                        "field": "ticket_no",
                        "code": "wrong_ticket",
                        "message": f"第 {row_no} 行 原小票号“{t_no}”与当前原单“{d['no']}”不一致，不能跨小票导入",
                    })
                    continue
            skipped_count += 1
            continue

        filled_count += 1
        row_errs: list[tuple[str, str, str]] = []

        t_no, err_t = line_import._parse_key(ticket_cell, "原小票号")
        if err_t:
            row_errs.append(("ticket_no", "format", err_t))
        elif not t_no:
            row_errs.append(("ticket_no", "missing", "原小票号没有填"))
        elif t_no.startswith("="):
            row_errs.append(("ticket_no", "format", "原小票号包含公式，请改为纯文本后再导入"))
        elif t_no != d["no"]:
            row_errs.append(("ticket_no", "wrong_ticket", f"原小票号“{t_no}”与当前原单“{d['no']}”不一致，不能跨小票导入"))

        src_line, err_l = _parse_line_no(cells.get("src_line"))
        if err_l:
            row_errs.append(("src_line", "invalid", err_l))
        elif src_line is None:
            row_errs.append(("src_line", "missing", "原单行号没有填"))

        unit_val, err_u = line_import._parse_unit(cells.get("unit"))
        if err_u:
            row_errs.append(("unit", "invalid", err_u))
        elif not unit_val:
            row_errs.append(("unit", "missing", "原单单位没有填"))
        elif unit_val.startswith("="):
            row_errs.append(("unit", "format", "原单单位包含公式，请改为纯文本后再导入"))

        qty_val, err_q = line_import._parse_decimal(qty_cell, "本次退货数量", 8, line_import.QTY_LIMIT, allow_zero=False)
        if err_q:
            row_errs.append(("qty", "invalid", err_q))
        elif qty_val is None:
            row_errs.append(("qty", "missing", "本次退货数量没有填"))

        code_val, err_c = line_import._parse_key(cells.get("code"), "商品编号") if "code" in col_map else ("", None)
        if err_c:
            row_errs.append(("code", "format", err_c))
        barcode_val, err_b = line_import._parse_key(cells.get("barcode"), "条码") if "barcode" in col_map else ("", None)
        if err_b:
            row_errs.append(("barcode", "format", err_b))
        name_val, err_n = _parse_name(cells.get("name")) if "name" in col_map else ("", None)
        if err_n:
            row_errs.append(("name", "format", err_n))
        gift_val, err_g = _parse_gift(cells.get("gift")) if "gift" in col_map else (None, None)
        if err_g:
            row_errs.append(("gift", "invalid", err_g))

        orig = None
        max_qty = ZERO
        if t_no == d["no"] and src_line is not None:
            orig = lines_by_n.get(src_line)
            if orig is None:
                row_errs.append(("src_line", "not_found", f"原单 {d['no']} 中不存在第 {src_line} 行"))
            else:
                if src_line in seen_lines:
                    prev = seen_lines[src_line]
                    row_errs.append(("src_line", "duplicate", f"原单第 {src_line} 行与第 {prev} 行重复，同一原单行只能导入一次"))
                else:
                    seen_lines[src_line] = row_no

                if unit_val and not err_u and unit_val != orig["unit"]:
                    row_errs.append(("unit", "mismatch", f"原单第 {src_line} 行单位为“{orig['unit']}”，与表格里的“{unit_val}”不一致"))

                orig_code = str(orig["code"] or "")
                if code_val and not err_c and code_val != orig_code:
                    if (
                        code_val.isdigit()
                        and orig_code.isdigit()
                        and orig_code.startswith("0")
                        and line_import._strip_zero(code_val) == line_import._strip_zero(orig_code)
                    ):
                        row_errs.append((
                            "code",
                            "leading_zero",
                            f"商品编号“{code_val}”与原单第 {src_line} 行（{orig_code}）不一致，疑似前导零被表格去掉，请设为文本格式保留前导零",
                        ))
                    else:
                        row_errs.append((
                            "code",
                            "mismatch",
                            f"商品编号“{code_val}”与原单第 {src_line} 行商品“{orig['name']}”（编号 {orig_code or '无'}）不一致",
                        ))

                orig_bar = str(orig["barcode"] or "")
                if barcode_val and not err_b and barcode_val != orig_bar:
                    if (
                        barcode_val.isdigit()
                        and orig_bar.isdigit()
                        and orig_bar.startswith("0")
                        and line_import._strip_zero(barcode_val) == line_import._strip_zero(orig_bar)
                    ):
                        row_errs.append((
                            "barcode",
                            "leading_zero",
                            f"条码“{barcode_val}”与原单第 {src_line} 行（{orig_bar}）不一致，疑似前导零被表格去掉，请设为文本格式保留前导零",
                        ))
                    else:
                        row_errs.append((
                            "barcode",
                            "mismatch",
                            f"条码“{barcode_val}”与原单第 {src_line} 行商品“{orig['name']}”（条码 {orig_bar or '无'}）不一致",
                        ))

                if name_val and not err_n and name_val != orig["name"]:
                    row_errs.append(("name", "mismatch", f"商品名称“{name_val}”与原单第 {src_line} 行“{orig['name']}”不一致"))

                if gift_val is not None and not err_g and gift_val != bool(orig["gift"]):
                    want_gift = "赠品行" if orig["gift"] else "非赠品行"
                    row_errs.append(("gift", "mismatch", f"赠品标记与原单第 {src_line} 行（{want_gift}）不一致"))

                if not orig["product_active"]:
                    row_errs.append(("product", "inactive", f"原单第 {src_line} 行商品“{orig['name']}”已停用，不能退货"))

                left = orig["base"] - orig["done"]
                max_qty = _max_return_qty(orig, w.qty_digits)
                if left <= ZERO or max_qty <= ZERO:
                    row_errs.append(("qty", "exhausted", f"原单第 {src_line} 行“{orig['name']}”已全部退完，没有剩余可退数量"))
                elif qty_val is not None:
                    raw = qty_val * orig["factor"]
                    kept = qty_val == orig["qty"]
                    calc_base = orig["base"] if kept else raw if raw == left else raw.quantize(unit_step, ROUND_HALF_UP)
                    if not kept and raw != left and qty_val != round(qty_val, w.qty_digits):
                        row_errs.append(("qty", "invalid", f"本次退货数量最多 {w.qty_digits} 位小数"))
                    elif calc_base <= ZERO:
                        row_errs.append(("qty", "invalid", "本次退货数量过小"))
                    elif calc_base > left or qty_val > max_qty:
                        row_errs.append((
                            "qty",
                            "over_limit",
                            f"本次退货数量 {plain(qty_val)} {orig['unit']} 超过原单第 {src_line} 行剩余可退数量 {plain(max_qty)} {orig['unit']}",
                        ))

        if row_errs:
            for field, code, msg in row_errs:
                errors.append({"row": row_no, "field": field, "code": code, "message": f"第 {row_no} 行 {msg}"})
        elif orig is not None and qty_val is not None:
            valid_items.append({
                "row": row_no,
                "src_line": orig["n"],
                "product": orig["product"],
                "code": str(orig["code"] or ""),
                "barcode": str(orig["barcode"] or ""),
                "name": str(orig["name"] or ""),
                "spec": str(orig["spec"] or ""),
                "unit": str(orig["unit"] or ""),
                "base_unit": str(orig["base_unit"] or ""),
                "factor": _clean_dec(orig["factor"]),
                "gift": bool(orig["gift"]),
                "orig_qty": _clean_dec(orig["qty"]),
                "max_qty": max_qty,
                "qty": _clean_dec(qty_val),
            })

    if filled_count == 0 and not errors:
        raise Stop(422, "表格里没有填写本次退货数量")

    ok = not errors
    return {
        "ok": ok,
        "src": d["id"],
        "ticket_no": d["no"],
        "doc_version": d["version"],
        "warehouse": d["warehouse"],
        "warehouse_name": d["warehouse_name"] or "",
        "party_name": d["party_name"] or "散客",
        "filled_count": filled_count,
        "skipped_count": skipped_count,
        "valid_count": len(valid_items),
        "error_count": len(errors),
        "rows": valid_items if ok else [],
        "errors": errors[:line_import.MAX_ERRORS],
    }
