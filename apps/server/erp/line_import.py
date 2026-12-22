"""开单页 Excel 商品行导入：模板下载与只读核对预览，绝不写库或直接创建单据。"""
import asyncio
import datetime as dt
import io
import math
import re
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from openpyxl import load_workbook

from . import catalog, docs
from .auth import route
from .customer_prices import tier_prices_for_doc
from .db import Work, plain
from .rules import Stop

router = APIRouter(prefix="/api")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_BYTES = 8 * 1024 * 1024
MAX_UNZIP = 200 * 1024 * 1024
MAX_SCAN = 50_000
MAX_LINES = 500
MAX_ERRORS = 200
FULL = Decimal(100)
QTY_LIMIT = Decimal("1000000000")
PRICE_LIMIT = Decimal("100000000")
UNPRICED = frozenset({"transfer", "stock_out", "count"})
ZERO_FMT_RE = re.compile(r"^0+$")
SCI_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?[eE][+-]?\d+$")

COL_ALIASES = {
    "商品编号或条码": "code_or_barcode",
    "编号或条码": "code_or_barcode",
    "编码或条码": "code_or_barcode",
    "商品编号": "code",
    "编号": "code",
    "货号": "code",
    "条码": "barcode",
    "商品条码": "barcode",
    "条形码": "barcode",
    "数量": "qty",
    "实际数量": "qty",
    "单位": "unit",
    "计量单位": "unit",
    "单价": "price",
    "价格": "price",
    "备注": "note",
    "行备注": "note",
}
FIELD_LABELS = {
    "code_or_barcode": "商品编号或条码",
    "code": "商品编号",
    "barcode": "条码",
    "qty": "数量",
    "unit": "单位",
    "price": "单价",
    "note": "备注",
}


@dataclass(frozen=True)
class CellInfo:
    value: object
    data_type: str
    number_format: str


def _can_price(w: Work, doc_type: str) -> tuple[bool, bool]:
    """返回 (该单据是否有单价列, 当前员工是否可手填单价)。"""
    if not doc_type:
        return True, True
    if doc_type in UNPRICED:
        return False, False
    if docs.blind(w, doc_type):
        return False, False
    k = docs.open_type(doc_type)
    if k.module == "sale":
        return True, w.can("price.edit")
    return True, True


def _cell_info(c) -> CellInfo:
    return CellInfo(
        value=getattr(c, "value", None),
        data_type=str(getattr(c, "data_type", "n") or "n"),
        number_format=str(getattr(c, "number_format", "General") or "General"),
    )


def _is_filled(c: CellInfo) -> bool:
    if c.data_type in ("f", "e"):
        return True
    if c.value is None:
        return False
    return not isinstance(c.value, str) or c.value.strip() != ""


def _norm_header(c: CellInfo) -> str:
    if c.data_type in ("f", "e") or c.value is None or not isinstance(c.value, str):
        return ""
    return c.value.strip().rstrip("*＊").strip()


def _parse_key(c: CellInfo | None, label: str) -> tuple[str, str | None]:
    if c is None or not _is_filled(c):
        return "", None
    if c.data_type == "f":
        return "", f"{label}包含公式，请改为纯文本后再导入"
    if c.data_type == "e":
        return "", f"{label}包含表格错误值（{c.value}），请修正后再导入"
    v = c.value
    if isinstance(v, bool):
        return "", f"{label}格式不对，不能是布尔值"
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return "", f"{label}被表格识别成了日期，请设为文本格式后重新填写"
    if isinstance(v, (int, float, Decimal)):
        if isinstance(v, float):
            if not math.isfinite(v) or not v.is_integer() or abs(v) >= 10**15:
                return "", f"{label}被表格按小数或科学计数法保存，已丢失精度，请设为文本格式后重新填写"
            iv = int(v)
        elif isinstance(v, Decimal):
            if not v.is_finite() or v != int(v) or abs(v) >= 10**15:
                return "", f"{label}格式不对，请设为文本格式后重新填写"
            iv = int(v)
        else:
            if abs(v) >= 10**15:
                return "", f"{label}位数过长且以数字保存，可能丢失精度，请设为文本格式后重新填写"
            iv = v
        if iv < 0:
            return "", f"{label}格式不对"
        fmt = c.number_format.split(";")[0].strip()
        if ZERO_FMT_RE.match(fmt) and len(fmt) > len(str(iv)):
            return "", f"{label}使用了数字补零格式显示前导零，请改为文本格式保存后再导入"
        return str(iv), None
    s = str(v).strip()
    if len(s) > 40:
        return "", f"{label}太长（最多 40 个字符）"
    return s, None


def _parse_unit(c: CellInfo | None) -> tuple[str, str | None]:
    if c is None or not _is_filled(c):
        return "", None
    if c.data_type == "f":
        return "", "单位包含公式，请改为文字后再导入"
    if c.data_type == "e":
        return "", f"单位包含表格错误值（{c.value}），请修正后再导入"
    v = c.value
    if isinstance(v, (bool, dt.date, dt.datetime, dt.time)):
        return "", "单位格式不对"
    s = str(int(v)) if isinstance(v, float) and math.isfinite(v) and v.is_integer() else str(v).strip()
    if len(s) > 10:
        return "", "单位太长（最多 10 个字）"
    return s, None


def _parse_decimal(c: CellInfo | None, label: str, max_places: int, limit: Decimal, *, allow_zero: bool) -> tuple[Decimal | None, str | None]:
    if c is None or not _is_filled(c):
        return None, None
    if c.data_type == "f":
        return None, f"{label}包含公式，请粘贴为数值后再导入"
    if c.data_type == "e":
        return None, f"{label}包含表格错误值（{c.value}），请修正后再导入"
    v = c.value
    if isinstance(v, (bool, dt.date, dt.datetime, dt.time)):
        return None, f"{label}不是有效数字"
    if isinstance(v, int):
        d = Decimal(v)
    elif isinstance(v, float):
        if not math.isfinite(v):
            return None, f"{label}不是有效数字"
        d = Decimal(str(v))
    elif isinstance(v, Decimal):
        d = v
    else:
        raw_s = str(v).strip().replace(",", "").replace("，", "")
        if not raw_s:
            return None, None
        if raw_s.startswith("="):
            return None, f"{label}包含公式，请改为数值后再导入"
        if SCI_RE.match(raw_s):
            return None, f"{label}“{raw_s}”是科学计数法，请改为普通数字"
        try:
            d = Decimal(raw_s)
        except InvalidOperation:
            return None, f"{label}“{raw_s}”不是数字"
    if not d.is_finite():
        return None, f"{label}不是有效数字"
    if d < 0:
        return None, f"{label}不能是负数"
    if d == 0 and not allow_zero:
        return None, f"{label}要大于 0"
    norm = d.normalize()
    places = -norm.as_tuple().exponent if norm.as_tuple().exponent < 0 else 0
    if places > max_places:
        return None, f"{label}最多 {max_places} 位小数"
    if d >= limit:
        return None, f"{label}数字太大"
    return d, None


def _parse_note(c: CellInfo | None) -> tuple[str, str | None]:
    if c is None or not _is_filled(c):
        return "", None
    if c.data_type == "f":
        return "", "备注包含公式，请改为纯文本后再导入"
    if c.data_type == "e":
        return "", f"备注包含表格错误值（{c.value}），请修正后再导入"
    v = c.value
    if isinstance(v, bool):
        s = "是" if v else "否"
    elif isinstance(v, dt.datetime):
        s = v.isoformat(sep=" ", timespec="seconds")
    elif isinstance(v, dt.date):
        s = v.isoformat()
    elif isinstance(v, float) and math.isfinite(v) and v.is_integer():
        s = str(int(v))
    else:
        s = str(v).strip()
    if len(s) > 200:
        return "", "备注最多 200 个字"
    return s, None


async def read_workbook(
    request: Request, *, columns: dict[str, str] | None = None, required: tuple[str, ...] = (),
) -> tuple[dict[str, int], list[tuple[int, dict[str, CellInfo]]]]:
    """独立表单可传入自己的表头映射和必填字段，不混用购销单的数量与取价规则。"""
    from . import sheets

    headers = columns if columns is not None else COL_ALIASES
    labels = {v: k for k, v in columns.items()} if columns is not None else FIELD_LABELS
    body = await catalog.take(request, MAX_BYTES, "文件太大，请分几次导入")
    if not body:
        raise Stop(415, "打不开这个文件，请用下载的模板填写，存成 .xlsx")

    def parse():
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as zf:
                if sum(f.file_size for f in zf.infolist()) > MAX_UNZIP:
                    raise Stop(413, "文件太大，请分几次导入")
            wb = load_workbook(io.BytesIO(body), read_only=True, data_only=False)
        except Stop:
            raise
        except Exception:
            raise Stop(415, "打不开这个文件，请用下载的模板填写，存成 .xlsx") from None

        try:
            if not wb.worksheets:
                raise Stop(415, "打不开这个文件，请用下载的模板填写，存成 .xlsx")
            if len(wb.worksheets) != 1:
                raise Stop(422, "请只保留一张工作表，避免漏掉其他页的商品")
            ws = wb.worksheets[0]
            # 忽略可能过期的已用区域，按实际数据读取，避免尾行悄悄丢失。
            ws.reset_dimensions()
            col_map: dict[str, int] | None = None
            out: list[tuple[int, dict[str, CellInfo]]] = []
            for idx, raw in enumerate(ws.iter_rows(min_row=1, values_only=False), 1):
                if idx > MAX_SCAN:
                    raise Stop(413, "表格行数太多，请删除空白行后再导入")
                row_no = next((c.row for c in raw if getattr(c, "row", None)), idx)
                if len(raw) > 100:
                    raise Stop(413, f"第 {row_no} 行列数过多，请使用导入模板")
                infos = [_cell_info(c) for c in raw]
                if col_map is None:
                    matched: list[tuple[int, str]] = []
                    for pos, info in enumerate(infos):
                        canonical = headers.get(_norm_header(info))
                        if canonical:
                            matched.append((pos, canonical))
                    found_keys = {k for _, k in matched}
                    ready = (
                        bool(found_keys) and set(required) <= found_keys
                        if columns is not None
                        else "qty" in found_keys and bool(found_keys & {"code_or_barcode", "code", "barcode"})
                    )
                    if ready:
                        if columns is not None and any(
                            _is_filled(c) and _norm_header(c) not in headers for c in infos
                        ):
                            raise Stop(422, f"第 {row_no} 行含未识别的列，请使用导入模板")
                        if any(info.data_type in ("f", "e") for info in infos):
                            raise Stop(422, f"第 {row_no} 行 表头不能包含公式或错误值")
                        seen: dict[str, int] = {}
                        for pos, canonical in matched:
                            if canonical in seen:
                                raise Stop(422, f"第 {row_no} 行 表头有重复列：{labels[canonical]}")
                            seen[canonical] = pos
                        if "code_or_barcode" in seen and ("code" in seen or "barcode" in seen):
                            raise Stop(422, f"第 {row_no} 行 表头列冲突：“商品编号或条码”不能与“商品编号/条码”同时出现")
                        col_map = seen
                    elif row_no > 10:
                        break
                    continue

                if not any(_is_filled(info) for info in infos):
                    continue
                if not any(info.data_type in ("f", "e") for info in infos) and any(
                    isinstance(info.value, str) and info.value.strip() == sheets.SAMPLE for info in infos
                ):
                    continue
                for pos, info in enumerate(infos):
                    if pos not in col_map.values() and _is_filled(info):
                        if info.data_type in ("f", "e"):
                            raise Stop(422, f"第 {row_no} 行不能包含公式或错误值")
                        if columns is not None:
                            raise Stop(422, f"第 {row_no} 行含未识别的数据列")
                    elif columns is not None and info.data_type in ("f", "e"):
                        raise Stop(422, f"第 {row_no} 行不能包含公式或错误值")
                mapped = {k: (infos[pos] if pos < len(infos) else CellInfo(None, "n", "General")) for k, pos in col_map.items()}
                out.append((row_no, mapped))
                if len(out) > sheets.LIMIT:
                    raise Stop(413, f"一次最多核对 {sheets.LIMIT} 行，请删减后再导入")
        finally:
            wb.close()

        if col_map is None:
            raise Stop(422, "找不到表头，请用下载的模板填写")
        if not out:
            raise Stop(422, "表格里没有数据")
        return col_map, out

    try:
        return await asyncio.to_thread(parse)
    except Stop:
        raise
    except Exception:
        raise Stop(415, "无法读取表格内容，请使用完整的 .xlsx 模板") from None


def _strip_zero(s: str) -> str:
    return s.lstrip("0") or "0"


def barcode_owners(goods: dict[int, dict], unit_rows) -> dict[str, dict[int, str | None]]:
    """条码 → {商品: 大单位名，基本单位的条码记 None}。允许重码的企业里一个条码能对上几个商品，一个都不能丢。"""
    found: dict[str, dict[int, str | None]] = {}
    for p in goods.values():
        if p["barcode"]:
            found.setdefault(p["barcode"], {})[p["id"]] = None
    for u in unit_rows:
        if u["barcode"] and u["product"] in goods:
            found.setdefault(u["barcode"], {})[u["product"]] = u["name"]
    return found


def in_use(hits: dict[int, str | None], goods: dict[int, dict]) -> dict[int, str | None]:
    """对上几个商品时只看在用的，和扫码开单一样；全停用了就照原样，好说明是停用。"""
    return {pid: unit for pid, unit in hits.items() if goods[pid]["active"]} or hits


def code_or_barcode(value: str, by_code, by_bar, goods) -> dict[int, str | None]:
    """编号和条码填在同一格：两样都找，格式同 barcode_owners 里的一项。"""
    hits = dict(by_bar.get(value, {}))
    if value in by_code:
        hits.setdefault(by_code[value]["id"], None)
    return in_use(hits, goods)


def clash(label: str, value: str, hits, goods, todo: str) -> tuple[str, str]:
    """对上几个商品，分不清是哪个。都停用了就直说，不让人白白去改填编号。"""
    names = "、".join(goods[pid]["name"] for pid in list(hits)[:3])
    if not any(goods[pid]["active"] for pid in hits):
        return "inactive", f"{label}“{value}”对应的商品都已停用（{names}），不能导入"
    return "ambiguous", f"{label}“{value}”同时匹配多个商品（{names}），存在歧义，{todo}"


@route(
    router,
    "GET",
    "/line-import/template",
    response_class=Response,
    responses={200: {"description": "开单商品行导入模板", "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}},
)
async def template(w: Work, type: str = ""):
    from . import sheets

    doc_type = type.strip()
    if doc_type:
        k = docs.open_type(doc_type)
        w.need(k.module + ".edit")
        title = f"{k.name}商品导入模板"
    else:
        if not (w.can("sale.edit") or w.can("buy.edit") or w.can("stock.edit")):
            w.need("sale.edit")
        title = "开单商品导入模板"

    priced, can_price = _can_price(w, doc_type)
    include_price = priced and can_price
    if include_price:
        head = ["商品编号或条码*", "数量*", "单位", "单价", "备注"]
        sample = ["00001", 2, "", "", sheets.SAMPLE]
        price_tip = "单价留空由开单页按当前价格规则自动带出。"
    else:
        head = ["商品编号或条码*", "数量*", "单位", "备注"]
        sample = ["00001", 2, "", sheets.SAMPLE]
        price_tip = "当前单据或权限无需填写单价，由开单页按现有规则处理。"
    extra_tip = "盘点单数量可填 0，同一商品只能出现一行。" if doc_type == "count" else "数量须大于 0。"
    note = f"带 * 的必须填。商品编号或条码须与资料完全一致，前导零请设为文本格式。单位留空默认匹配基本单位（大单位条码自动带大单位）。{extra_tip}{price_tip}"
    return await sheets.sheet(title, head, [sample], note)


@route(router, "POST", "/line-import/preview")
async def preview(
    w: Work,
    request: Request,
    type: str,
    warehouse: int,
    party: int | None = None,
    remaining: Annotated[int | None, Query(ge=0, le=MAX_LINES)] = None,
):
    """只读取并核对上传的 Excel 商品行，校验权限、仓库、客户、商品、单位、数量、单价和上限，不改库。"""
    k = docs.open_type(type)
    w.need(k.module + ".edit")
    w.in_warehouse(warehouse)
    if not await w.db.fetchval("SELECT active FROM warehouse WHERE id = $1", warehouse):
        raise Stop(422, "仓库不存在或已停用")

    party_row = None
    active_party = party if k.party else None
    if k.party and active_party is not None:
        party_row = await w.db.fetchrow("SELECT id, kind, name, active, salesman, is_default, level FROM party WHERE id = $1", active_party)
        if party_row is None or party_row["kind"] != k.party:
            raise Stop(422, "请选择" + ("客户" if k.party == "customer" else "供应商"))
        if w.own and k.party == "customer" and party_row["salesman"] not in (None, w.account):
            raise Stop(403, "这个客户不归你管")
        if not party_row["active"]:
            raise Stop(409, f"{party_row['name']} 已停用")

    col_map, raw_rows = await read_workbook(request)
    limit = MAX_LINES if remaining is None else min(MAX_LINES, remaining)
    priced, can_price = _can_price(w, type)
    blind_cost = docs.blind(w, type)
    allow_zero_qty = type == "count"

    # 第一步：逐行解析单元格基础语法，收集待精确匹配的编号/条码
    parsed_rows = []
    all_keys: set[str] = set()
    for row_no, cells in raw_rows:
        row_errs: list[tuple[str, str, str]] = []
        if "code_or_barcode" in col_map:
            key, err = _parse_key(cells.get("code_or_barcode"), "商品编号或条码")
            code_val, bar_val = "", ""
            if err:
                row_errs.append(("code_or_barcode", "format", err))
            elif not key:
                row_errs.append(("code_or_barcode", "missing", "商品编号或条码没有填"))
            else:
                all_keys.add(key)
        else:
            key = ""
            code_val, err_c = _parse_key(cells.get("code"), "商品编号")
            bar_val, err_b = _parse_key(cells.get("barcode"), "条码")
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

        qty_val, err_q = _parse_decimal(cells.get("qty"), "数量", w.qty_digits, QTY_LIMIT, allow_zero=allow_zero_qty)
        if err_q:
            row_errs.append(("qty", "invalid", err_q))
        elif qty_val is None:
            row_errs.append(("qty", "missing", "数量没有填"))

        unit_val, err_u = _parse_unit(cells.get("unit"))
        if err_u:
            row_errs.append(("unit", "invalid", err_u))

        price_cell = cells.get("price")
        price_val, err_p = _parse_decimal(price_cell, "单价", w.price_digits, PRICE_LIMIT, allow_zero=True)
        if err_p:
            row_errs.append(("price", "invalid", err_p))
        elif price_val is not None:
            if type in UNPRICED:
                row_errs.append(("price", "forbidden", f"{k.name}不能填写单价，请将单价留空"))
            elif blind_cost:
                row_errs.append(("price", "forbidden", "你没有成本权限，不能填写单价，请将单价留空"))

        note_val, err_n = _parse_note(cells.get("note"))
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
            "price": price_val,
            "note": note_val,
            "errs": row_errs,
        })

    # 第二步：批量精确查询商品及大单位（只读 SELECT，RLS 自动隔离企业）
    key_list = sorted(all_keys)
    prod_rows = (
        await w.db.fetch(
            """SELECT id, code, name, spec, unit, barcode, active, buy_price, trade_price, retail_price, min_price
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
            "SELECT product, name, factor, barcode, buy_price, trade_price, retail_price FROM product_unit WHERE product = ANY($1) ORDER BY factor",
            list(goods),
        )
        if goods
        else []
    )
    units_by_prod: dict[int, list[dict]] = {}
    units_by_pair: dict[tuple[int, str], dict] = {}
    by_code = {p["code"]: p for p in goods.values() if p["code"]}
    by_bar = barcode_owners(goods, unit_rows)
    for u in unit_rows:
        ud = dict(u)
        units_by_prod.setdefault(ud["product"], []).append(ud)
        units_by_pair[(ud["product"], ud["name"])] = ud

    # 检测未匹配的全数字编号/条码是否疑似被 Excel 去掉前导零
    unmatched_digits = {
        _strip_zero(k_val)
        for k_val in all_keys
        if k_val.isdigit() and k_val not in by_code and k_val not in by_bar
    }
    zero_hints: dict[str, list[str]] = {}
    if unmatched_digits:
        hint_rows = await w.db.fetch(
            """SELECT code AS val FROM product WHERE active AND code ~ '^[0-9]+$' AND coalesce(nullif(ltrim(code, '0'), ''), '0') = ANY($1)
               UNION ALL
               SELECT barcode AS val FROM product WHERE active AND barcode ~ '^[0-9]+$' AND coalesce(nullif(ltrim(barcode, '0'), ''), '0') = ANY($1)
               UNION ALL
               SELECT u.barcode AS val FROM product_unit u JOIN product p ON p.id = u.product
               WHERE p.active AND u.barcode ~ '^[0-9]+$' AND coalesce(nullif(ltrim(u.barcode, '0'), ''), '0') = ANY($1)""",
            sorted(unmatched_digits),
        )
        for hr in hint_rows:
            val = hr["val"]
            if val.startswith("0"):
                zero_hints.setdefault(_strip_zero(val), []).append(val)

    # 如为销售类且无改价权限、存在手填单价行，按 docs.py 同口径预查上次成交价与客户等级价
    active_goods = {pid: p for pid, p in goods.items() if p["active"]}
    need_sale_ref = (
        k.module == "sale"
        and not w.can("price.edit")
        and active_goods
        and any(r["price"] is not None for r in parsed_rows)
    )
    last_map: dict[tuple[int, str], Decimal] = {}
    tiers_map: dict[tuple[int, str], dict] = {}
    if need_sale_ref:
        active_ids = sorted(active_goods)
        if active_party is not None:
            last_map = {(r["product"], r["unit"]): r["price"] for r in await docs.last_prices(w, "sale", active_party, active_ids)}
            tiers_map = await tier_prices_for_doc(w, party_row, active_goods, units_by_pair)

    def not_found_msg(val: str, label: str) -> tuple[str, str]:
        if val.isdigit():
            hints = [h for h in zero_hints.get(_strip_zero(val), ()) if h != val]
            if hints:
                sample_hint = "、".join(sorted(set(hints))[:3])
                return "leading_zero", f"{label}“{val}”未找到，疑似前导零被表格去掉（资料中有 {sample_hint}），请设为文本格式保留前导零后再导入"
        return "not_found", f"找不到{label}为“{val}”的商品"

    # 第三步：逐行核对匹配、停用、单位、重复、改价/最低售价
    errors: list[dict] = []
    if len(raw_rows) > limit:
        overflow_row = raw_rows[limit][0]
        if limit == 0:
            msg = f"第 {overflow_row} 行 当前单据已达 {MAX_LINES} 行上限，不能再导入"
        else:
            msg = f"第 {overflow_row} 行 起超出当前单据最多可导入 {limit} 行的上限（表格共 {len(raw_rows)} 行，请删减后再导入）"
        errors.append({"row": overflow_row, "field": "row", "code": "limit", "message": msg})

    seen_lines: dict[tuple, int] = {}
    valid_items: list[dict] = []

    for item in parsed_rows:
        n = item["row"]
        row_errs = list(item["errs"])
        matched_prod = None
        implied_unit: str | None = None
        matched_big_unit: str | None = None

        if "code_or_barcode" in col_map:
            val = item["key"]
            if val:
                hits = code_or_barcode(val, by_code, by_bar, goods)
                if not hits:
                    code_err, msg = not_found_msg(val, "编号或条码")
                    row_errs.append(("code_or_barcode", code_err, msg))
                elif len(hits) > 1:
                    row_errs.append(("code_or_barcode", *clash("编号或条码", val, hits, goods, "请改用明确编号或分列填写")))
                else:
                    pid, big = next(iter(hits.items()))
                    matched_prod = goods[pid]
                    coded = matched_prod["code"] == val
                    if coded and big and not item["unit"]:
                        row_errs.append(("unit", "ambiguous", f"编号或条码“{val}”同时匹配“{matched_prod['name']}”的商品编号和大单位“{big}”条码，请明确填写单位"))
                    elif big and not coded:
                        implied_unit = matched_big_unit = big
                    else:
                        implied_unit = matched_prod["unit"]
        else:
            c_val, b_val = item["code"], item["barcode"]
            c_hit = by_code.get(c_val) if c_val else None
            hits = by_bar.get(b_val, {}) if b_val else {}
            if c_hit is None:
                hits = in_use(hits, goods)
            if c_val and c_hit is None:
                code_err, msg = not_found_msg(c_val, "商品编号")
                row_errs.append(("code", code_err, msg))
            if b_val and not hits:
                code_err, msg = not_found_msg(b_val, "条码")
                row_errs.append(("barcode", code_err, msg))
            if c_hit and hits and c_hit["id"] not in hits:
                row_errs.append(("barcode", "ambiguous", f"商品编号“{c_val}”与条码“{b_val}”不是同一个商品，存在歧义"))
            elif not c_hit and len(hits) > 1:
                row_errs.append(("barcode", *clash("条码", b_val, hits, goods, "请填写商品编号")))
            elif c_hit or hits:
                matched_prod = c_hit or goods[next(iter(hits))]
                matched_big_unit = hits.get(matched_prod["id"])
                implied_unit = matched_big_unit or matched_prod["unit"]

        final_unit = None
        factor = Decimal(1)
        unit_obj = None
        if matched_prod is not None:
            if not matched_prod["active"]:
                row_errs.append(("product", "inactive", f"商品“{matched_prod['name']}”已停用，不能导入"))
            else:
                prod_units = units_by_prod.get(matched_prod["id"], [])
                valid_units = [matched_prod["unit"], *(u["name"] for u in prod_units)]
                if not item["unit_err"]:
                    if item["unit"]:
                        if item["unit"] not in valid_units:
                            row_errs.append(("unit", "invalid", f"商品“{matched_prod['name']}”没有“{item['unit']}”这个单位（可用：{'、'.join(valid_units)}）"))
                        elif matched_big_unit and item["unit"] != matched_big_unit:
                            row_errs.append(("unit", "ambiguous", f"大单位条码对应“{matched_big_unit}”，与填写的单位“{item['unit']}”不一致"))
                        else:
                            final_unit = item["unit"]
                    elif implied_unit:
                        final_unit = implied_unit

                if final_unit is not None:
                    if final_unit != matched_prod["unit"]:
                        unit_obj = units_by_pair[(matched_prod["id"], final_unit)]
                        factor = unit_obj["factor"]
                    dup_key = (matched_prod["id"],) if type == "count" else (matched_prod["id"], final_unit)
                    if dup_key in seen_lines:
                        prev = seen_lines[dup_key]
                        if type == "count":
                            row_errs.append(("product", "duplicate", f"商品“{matched_prod['name']}”与第 {prev} 行重复，盘点单同一个商品只能有一行"))
                        else:
                            row_errs.append(("product", "duplicate", f"商品“{matched_prod['name']}”（{final_unit}）与第 {prev} 行重复，请合并后再导入"))
                    else:
                        seen_lines[dup_key] = n

                    # 销售单价权限与最低售价校验（严格复用 docs.price_of 口径；留空单价不做改价拦截）
                    price_val = item["price"]
                    if price_val is not None and k.module == "sale":
                        if not w.can("price.edit"):
                            listed = [v for f in ("trade_price", "retail_price") if (v := docs.unit_price(matched_prod, unit_obj, f, w.price_digits))]
                            tier = tiers_map.get((matched_prod["id"], final_unit))
                            lp = last_map.get((matched_prod["id"], final_unit))
                            if tier is not None:
                                usual = [(tier["price"], tier["rate"])]
                            else:
                                usual = [(v, FULL) for v in (*listed, lp) if v is not None]
                            if (listed or tier is not None) and (price_val, FULL) not in usual:
                                src_label = "客户等级价" if tier is not None else "资料里"
                                row_errs.append(("price", "forbidden", f"{matched_prod['name']} 的价格和{src_label}不一样，你没有改价的权限（可将单价留空由系统自动带出）"))
                        if matched_prod["min_price"] and type != "sale_return" and not w.can("price.low"):
                            floor = matched_prod["min_price"] * factor
                            if price_val < floor:
                                row_errs.append(("price", "low", f"{matched_prod['name']} 的单价低于最低售价"))

        if row_errs:
            for field, code, msg in row_errs:
                errors.append({"row": n, "field": field, "code": code, "message": f"第 {n} 行 {msg}"})
        else:
            valid_items.append({
                "row": n,
                "product_id": matched_prod["id"],
                "unit": final_unit,
                "qty": item["qty"],
                "price": item["price"],
                "note": item["note"],
            })

    if errors:
        return {
            "ok": False,
            "type": type,
            "warehouse": warehouse,
            "party": active_party,
            "priced": priced,
            "can_price": can_price,
            "total": len(raw_rows),
            "valid_count": len(valid_items),
            "error_count": len(errors),
            "limit": limit,
            "rows": [],
            "errors": errors[:MAX_ERRORS],
        }

    # 全部核对通过后，按与开单页完全一致的 /products 口径回传商品信息（含当前仓库库存、权限遮罩、等级价与上次成交价）
    product_ids = sorted({x["product_id"] for x in valid_items})
    prod_kind = "sale" if k.module == "sale" else "purchase" if k.module == "buy" else ""
    fetched = await catalog.products(
        w,
        ids=",".join(str(i) for i in product_ids),
        warehouse=warehouse,
        party=active_party,
        kind=prod_kind,
        size=MAX_LINES,
    )
    by_id = {r["id"]: r for r in fetched["rows"]}
    out_rows = [
        {
            "row": x["row"],
            "product": by_id[x["product_id"]],
            "unit": x["unit"],
            "qty": plain(x["qty"]),
            "price": None if x["price"] is None else plain(x["price"]),
            "note": x["note"],
        }
        for x in valid_items
    ]
    return {
        "ok": True,
        "type": type,
        "warehouse": warehouse,
        "party": active_party,
        "priced": priced,
        "can_price": can_price,
        "total": len(raw_rows),
        "valid_count": len(out_rows),
        "error_count": 0,
        "limit": limit,
        "rows": out_rows,
        "errors": [],
    }
