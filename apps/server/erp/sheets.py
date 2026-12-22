"""Excel 导入导出。导入先检查全部行，有一行不对就整批不进，并指出是哪一行。"""
import asyncio
import datetime as dt
import io
import json
import re
import zipfile
from decimal import Decimal, InvalidOperation
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import Response
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import catalog, docs, money, reports
from .auth import route
from .catalog import PartyIn, ProductIn, UnitIn, add_party, open_stock, save_product, take
from .db import Work
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LIMIT = 5000


def excel_value(x):
    if isinstance(x, Decimal):
        # Excel 数字只有 15 位有效数字，超出的单价和数量按文本原样导出。
        return format(x, "f") if len(x.normalize().as_tuple().digits) > 15 else x
    return x.replace(tzinfo=None) if isinstance(x, dt.datetime) else x


def build(title: str, head: list[str], rows: list[list], note: str = "") -> bytes:
    # 流式写出，不保留工作表的全部单元格，也不在循环中反复扫描 max_row。
    wb = Workbook(write_only=True)
    name = re.sub(r"[\\/*?:\[\]\x00-\x1f]", "_", title).strip("'")[:31].rstrip("'") or "导出"
    ws = wb.create_sheet(name)
    ws.freeze_panes = "A3" if note else "A2"
    for i, h in enumerate(head, 1):
        longest = max([len(str(h)) * 2, *(sum(2 if ord(ch) > 255 else 1 for ch in str(r[i - 1] if r[i - 1] is not None else "")) for r in rows[:200])])
        ws.column_dimensions[get_column_letter(i)].width = min(max(longest + 2, 10), 40)
    def cell(x):
        if isinstance(x, str):
            c = WriteOnlyCell(ws, value=ILLEGAL_CHARACTERS_RE.sub("�", x))
            c.data_type = "s"  # 等号起头的名称和抬头仍是文字
            return c
        return excel_value(x) if x is not None else ""

    if note:
        ws.merged_cells.add(f"A1:{get_column_letter(len(head))}1")
        ws.row_dimensions[1].height = 48
        title_cell = cell(note)
        title_cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.append([title_cell])
    headers = [cell(h) for h in head]
    for c in headers:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="E8EEF7")
    ws.append(headers)
    for r in rows:
        ws.append(cell(x) for x in r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def sheet(title: str, head: list[str], rows: list[list], note: str = "") -> Response:
    body = await asyncio.to_thread(build, title, head, rows, note)
    title = re.sub(r'[\\/*?:"<>|\x00-\x1f]', "_", title)
    return Response(body, media_type=XLSX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(title)}.xlsx"})


SAMPLE = "这一行是示例，导入时会跳过"
PRODUCT_COLS = ["商品编号", "商品名称*", "规格", "分类", "品牌", "基本单位*", "条码", "进价", "批发价", "零售价", "最低售价", "库存下限", "大单位", "换算倍数", "大单位条码", "期初数量", "期初成本", "备注"]
PARTY_COLS = ["名称*", "联系人", "电话", "地址", "价格类型", "欠款额度", "期初欠款", "备注"]


@route(router, "GET", "/products/template")
async def product_template(w: Work):
    return await sheet("商品导入模板", PRODUCT_COLS, [["", "农夫山泉", "550ml", "饮料", "农夫山泉", "瓶", "6921168509256", 1.1, 1.5, 2, 1.3, 48, "箱", 24, "", 240, 1.1, SAMPLE]],
                       "带 * 的必须填。商品编号不填会自动编。大单位例如 1 箱 = 24 瓶：大单位填“箱”，换算倍数填 24。期初数量会记到默认仓库。")


@route(router, "GET", "/parties/template")
async def party_template(w: Work):
    return await sheet("往来单位导入模板", PARTY_COLS, [["王记超市", "王老板", "13800000000", "建设路 12 号", "批发", 5000, 1200, SAMPLE]], "带 * 的必须填。价格类型填“批发”或“零售”，供应商可以不填。期初欠款是启用系统前就欠的钱。")


async def read_rows(request: Request, cols: list[str]) -> list[tuple[int, dict]]:
    body = await take(request, 8 * 1024 * 1024, "文件太大，请分几次导入")

    def parse():
        try:
            if sum(f.file_size for f in zipfile.ZipFile(io.BytesIO(body)).infolist()) > 200 * 1024 * 1024:      # 压得很小、解开巨大的文件会把内存撑爆
                raise Stop(413, "文件太大，请分几次导入")
            ws = load_workbook(io.BytesIO(body), read_only=True, data_only=True).worksheets[0]
        except Stop:
            raise
        except Exception:
            raise Stop(415, "打不开这个文件，请用下载的模板填写，存成 .xlsx") from None
        want = {c.rstrip("*"): c for c in cols}
        head, out = None, []
        for n, row in enumerate(ws.iter_rows(values_only=True), 1):
            cells = ["" if v is None else str(int(v)) if isinstance(v, float) and v.is_integer() else str(v).strip() for v in row]
            if head is None:
                names = [c.rstrip("*") for c in cells]
                if sum(c in want for c in names) >= 2:
                    head = names
                elif n > 10:
                    break
                continue
            if any(cells) and SAMPLE not in cells:
                out.append((n, {h: c for h, c in zip(head, cells) if h in want}))
            if len(out) > LIMIT:
                raise Stop(413, f"一次最多导入 {LIMIT} 行，请分几次")
        if head is None:
            raise Stop(422, "找不到表头，请用下载的模板填写")
        if not out:
            raise Stop(422, "表格里没有数据")
        return out
    return await asyncio.to_thread(parse)


async def everything(read, most: int = 20000) -> list[dict]:
    """把一页一页的结果取齐。太多就明说，不能悄悄少导。"""
    rows, page, expected = [], 1, None
    while True:
        r = await read(page)
        if r["count"] > most:
            raise Stop(413, f"有 {r['count']} 条，一次最多导出 {most} 条，请缩小范围分几次导")
        if expected is None:
            expected = r["count"]
        rows += r["rows"]
        if expected != r["count"] or len(rows) > expected or (not r["rows"] and len(rows) < expected):
            raise Stop(409, "导出条数与查询结果不一致，请重新查询后再导出")
        if len(rows) == expected:
            return rows
        page += 1


def number(x: dict, name: str, errors: list[str], places: int = 4, negative: bool = False) -> Decimal:
    s = x.get(name, "").replace(",", "").replace("，", "")
    if not s:
        return ZERO
    try:
        v = Decimal(s)
    except InvalidOperation:
        errors.append(f"{name}“{s}”不是数字")
        return ZERO
    if not v.is_finite() or abs(v) > Decimal(10) ** 11 or (v < 0 and not negative):
        errors.append(f"{name}“{s}”不对")
        return ZERO
    if round(v, places) != v:
        errors.append(f"{name}最多 {places} 位小数")
        return ZERO
    return v


def report(bad: list[str]):
    if bad:
        raise Stop(422, f"有 {len(bad)} 处要改，整批都没有导入：" + "；".join(bad[:5]) + ("……" if len(bad) > 5 else ""), rows=bad[:200])


@route(router, "POST", "/products/import", "product.edit")
async def import_products(w: Work, request: Request):
    rows = await read_rows(request, PRODUCT_COLS)
    groups = {r["name"]: r["id"] for r in await w.db.fetch("SELECT id, name FROM category")}
    used = {c for r in await w.db.fetch("SELECT code, barcode FROM product UNION ALL SELECT '', barcode FROM product_unit") for c in (("c", r["code"]), ("b", r["barcode"])) if c[1]}
    used |= {("n", r["name"], r["spec"], r["brand"]) for r in await w.db.fetch("SELECT name, spec, brand FROM product")}
    bad, ready = [], []
    for n, x in rows:
        e: list[str] = []
        name, unit, code = x.get("商品名称", ""), x.get("基本单位", "") or "个", x.get("商品编号", "")
        bars = [b for b in (x.get("条码", ""), x.get("大单位条码", "")) if b]
        if not name:
            e.append("商品名称没有填")
        for mark in ([("c", code)] if code else []) + [("b", b) for b in bars]:
            if mark in used:
                e.append(f"{'编号' if mark[0] == 'c' else '条码'} {mark[1]} 重复")
            used.add(mark)
        same = ("n", name, x.get("规格", ""), x.get("品牌", ""))
        if name and same in used:            # 同一个文件导了两次，也不会多出一份商品
            e.append(f"“{' '.join(t for t in same[1:3] if t)}”已经有了")
        used.add(same)
        num = {k: number(x, k, e, w.price_digits) for k in ("进价", "批发价", "零售价", "最低售价", "期初成本")}
        if any(v >= 10**8 for v in num.values()):
            e.append("单价整数部分最多 8 位")
        num.update(库存下限=number(x, "库存下限", e, 8), 期初数量=number(x, "期初数量", e, w.qty_digits), 换算倍数=number(x, "换算倍数", e, 6))
        if max(num["库存下限"], num["期初数量"]) >= 10**9:
            e.append("数量整数部分最多 9 位")
        big = x.get("大单位", "")
        if big and (not Decimal("0.0001") <= num["换算倍数"] <= 1_000_000 or big == unit):
            e.append("大单位要填换算倍数，而且不能和基本单位同名")
        for field, most in (("商品名称", 100), ("规格", 100), ("商品编号", 40), ("品牌", 40), ("基本单位", 10), ("大单位", 10), ("条码", 40), ("大单位条码", 40), ("分类", 40), ("备注", 500)):
            if len(x.get(field, "")) > most:
                e.append(f"{field}太长")
        if e:
            bad += [f"第 {n} 行 {t}" for t in e]
            continue
        ready.append((x, num, name, unit, code, big))
    report(bad)
    opening = []
    for x, num, name, unit, code, big in ready:
        group = x.get("分类", "")
        if group and group not in groups:
            groups[group] = await w.db.fetchval("INSERT INTO category(company, name) VALUES ($1, $2) RETURNING id", w.company, group)
        b = ProductIn(code=code, name=name, spec=x.get("规格", ""), category=groups.get(group), brand=x.get("品牌", ""), unit=unit, barcode=x.get("条码", ""), buy_price=num["进价"], trade_price=num["批发价"], retail_price=num["零售价"],
                      min_price=num["最低售价"], low_stock=num["库存下限"], note=x.get("备注", ""), units=[UnitIn(name=big, factor=num["换算倍数"], barcode=x.get("大单位条码", ""))] if big else [])
        ref = await save_product(w, b)
        if num["期初数量"] > 0:
            opening.append((ref, name, b.spec, unit, num["期初数量"], num["期初成本"] or num["进价"] if w.cost else ZERO))
    if opening:
        home = await w.db.fetchval("SELECT id FROM warehouse WHERE active AND ($1::bigint[] IS NULL OR id = ANY($1)) ORDER BY is_default DESC, id LIMIT 1", w.warehouses)
        if home is None:
            raise Stop(422, "请先选择可用仓库，再导入期初库存")
        for i in range(0, len(opening), 500):
            await open_stock(w, home, opening[i:i + 500])
    await w.log("导入商品", "", f"{len(ready)} 个")
    return {"count": len(ready)}


@route(router, "POST", "/parties/import")
async def import_parties(w: Work, request: Request, kind: Literal["customer", "supplier"]):
    w.need(kind + ".edit")
    rows = await read_rows(request, PARTY_COLS)
    names = {r["name"] for r in await w.db.fetch("SELECT name FROM party WHERE kind = $1", kind)}
    bad, ready = [], []
    for n, x in rows:
        e: list[str] = []
        name = x.get("名称", "")
        if not name:
            e.append("名称没有填")
        elif name in names:
            e.append(f"“{name}”已经有了")
        names.add(name)
        if x.get("价格类型", "") not in ("", "批发", "零售"):
            e.append("价格类型只能填批发或零售")
        for field, most in (("名称", 80), ("联系人", 40), ("电话", 40), ("地址", 200), ("备注", 500)):
            if len(x.get(field, "")) > most:
                e.append(f"{field}太长")
        credit, opening = number(x, "欠款额度", e, 2), number(x, "期初欠款", e, 2, True)
        if e:
            bad += [f"第 {n} 行 {t}" for t in e]
            continue
        ready.append(PartyIn(kind=kind, name=name, contact=x.get("联系人", ""), phone=x.get("电话", ""), address=x.get("地址", ""), level="retail" if x.get("价格类型") == "零售" else "trade",
                             credit_limit=credit if x.get("欠款额度") else None, note=x.get("备注", ""), opening=opening))
    report(bad)
    for b in ready:
        await add_party(w, b)
    return {"count": len(ready)}


# ---------- 导出：和页面上看到的是同一份数据，权限也一样 ----------

@route(router, "GET", "/export/products")
async def export_products(w: Work, q: str = "", category: int | None = None, active:bool=True,brand:str="",location:str="",attribute:str=""):
    rows = await everything(lambda page: catalog.products(w, q=q, category=category, active=active,brand=brand,location=location,attribute=attribute,page=page, size=500))
    cost, stock = w.cost, w.can_query_stock()
    head = ["商品编号", "商品名称", "规格", "分类", "品牌", "基本单位", "条码"] + (["进价", "平均成本"] if cost else []) + ["批发价", "零售价", "最低售价", "库存下限", *(["当前库存"] if stock else []), "备注"]
    return await sheet("商品", head, [[x["code"], x["name"], x["spec"], x["category_name"], x["brand"], x["unit"], x["barcode"], *([x["buy_price"], x["cost"]] if cost else []), x["trade_price"], x["retail_price"], x["min_price"], x["low_stock"], *([x["stock"]] if stock else []), x["note"]] for x in rows])


@route(router, "GET", "/export/parties")
async def export_parties(
    w: Work, kind: Literal["customer", "supplier"], q: str = "", owe: bool = False, group: str = "", active: bool = True
):
    rows = await everything(lambda page: catalog.parties(w, kind=kind, q=q, owe=owe, group=group, active=active, page=page, size=500))
    return await sheet(
        "客户" if kind == "customer" else "供应商",
        ["名称", "联系人", "电话", "地址", "授权范围内欠款" if w.partial_ledger else "欠款", "备注"],
        [[x["name"], x["contact"], x["phone"], x["address"], x.get("balance"), x["note"]] for x in rows],
    )


@route(router, "GET", "/export/docs")
async def export_docs(
    w: Work,
    type: str,
    q: str = "",
    status: str = "",
    party: int | None = None,
    warehouse: int | None = None,
    salesman: int | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
    pay: str = "",
    progress: str = "",
    product: int | None = None,
    reason: str = "",
    from_warehouse: int | None = None,
    to_warehouse: int | None = None,
    batch: str = "",
    serial: str = "",
    employee: int | None = None,
    store: int | None = None,
):
    rows = await everything(
        lambda page: docs.listing(
            w,
            type=type,
            q=q,
            status=status,
            party=party,
            warehouse=warehouse,
            salesman=salesman,
            since=since,
            until=until,
            pay=pay,
            progress=progress,
            product=product,
            reason=reason,
            from_warehouse=from_warehouse,
            to_warehouse=to_warehouse,
            batch=batch,
            serial=serial,
            employee=employee,
            store=store,
            page=page,
            size=500,
        ),
        10000,
    )
    transfers = "transfer" in type.split(",")
    state = {"draft": "未审核", "done": "已审核", "void": "已作废"}
    return await sheet(
        "单据",
        ["单号", "种类", "日期", "往来单位", "仓库", *(["调入仓库"] if transfers else []), "商品", "数量", "金额", "已结", "业务员", "制单人", "状态", "备注"],
        [
            [
                x["no"],
                x["type_name"],
                x["date"],
                x["party_name"],
                x["warehouse_name"],
                *([x["to_warehouse_name"]] if transfers else []),
                x["brief"],
                x["qty"],
                x.get("total"),
                x.get("settled"),
                x["salesman_name"],
                x["maker_name"],
                state[x["status"]],
                x["note"],
            ]
            for x in rows
        ],
    )


@route(router, "GET", "/export/stock")
async def export_stock(
    w: Work,
    q: str = "",
    warehouse: int | None = None,
    category: int | None = None,
    state: Literal["", "low", "zero", "have", "minus"] = "",
    warehouses: str = "",
    family: str = "",
    brand: str = "",
    attribute: str = "",
    location: str = "",
):
    w.need("stock.view")
    rows = await reports.stock_rows(
        w, q, warehouse, category, warehouses, family, brand, location, attribute, state, page=1, size=20000, export=True
    )
    return await sheet(
        "库存",
        ["商品编号", "商品名称", "规格", "单位", "数量"]
        + (["平均成本", "库存金额"] if w.cost else [])
        + ["各仓库", "品牌", "货位", "副数量", "副单位", "待进", "待出", "可用"],
        [
            [
                x["code"],
                x["name"],
                x["spec"],
                x["unit"],
                x["qty"],
                *([x["cost"], x["value"]] if w.cost else []),
                "，".join(f"{p['warehouse']} {p['qty']}" for p in x["parts"] or []),
                x["brand"],
                x["location"],
                x.get("secondary"),
                x["secondary_unit"],
                x["pending_in"],
                x["pending_out"],
                x["available"],
            ]
            for x in rows
        ],
    )


async def trade_sheet(
    w,
    side,
    group,
    since,
    until,
    q,
    party,
    salesman,
    warehouse,
    category,
    product,
    sort,
    attribute,
    brand,
    business,
    gift,
    employee,
    store,
):
    sale = side == "sale"
    if not sale:
        w.need_cost()
    rows = await everything(
        lambda page: reports.trade(
            w,
            side,
            group,
            since,
            until,
            q,
            party,
            salesman,
            warehouse,
            category,
            product,
            page,
            5000,
            sort,
            attribute,
            brand,
            business,
            gift,
            employee,
            store,
            "",
            None,
        )
    )
    cols = [
        ("名称", "name"),
        ("规格或往来", "spec"),
        ("单位", "unit"),
        ("正单数", "docs"),
        ("总笔数", "transactions"),
        ("净数量", "qty"),
        ("副数量", "secondary"),
        ("赠品数量", "gift_qty"),
        ("退货量", "return_qty"),
        ("退货率%", "return_rate"),
        ("均价", "avg_price"),
        ("销售额" if sale else "进货额", "amount"),
        ("其中退货", "returned"),
        ("税额", "tax"),
        ("未税金额", "untaxed"),
        ("优惠减附加费", "adjustment"),
        ("随单实收" if sale else "随单实付", "paid"),
        ("已结", "settled"),
        ("未结", "outstanding"),
    ]
    if group == "product":
        cols.extend(
            [("条码或编码", "code"), ("品牌", "brand"), ("属性", "attributes"), ("货位", "location"), ("副单位", "secondary_unit")]
        )
    if w.cost:
        cols.extend([("单据支出", "expense"), ("成本", "cost")])
        if sale:
            cols.extend(
                [
                    ("分摊前成本", "inventory_cost"),
                    ("分摊前毛利", "before_expense"),
                    ("分摊前毛利率%", "before_margin"),
                    ("毛利", "profit"),
                    ("毛利率%", "margin"),
                ]
            )
            if reports.complete_receipts(w):
                cols.extend([("已核销收款优惠", "receipt_discount"), ("单据净利润", "net_profit")])
    if group in ("product", "attribute"):
        for item in rows:
            value = item["attributes"] if group == "product" else item["key"]
            label = " · ".join(f"{k} {v}" for k, v in json.loads(value).items())
            if group == "product":
                item["attributes"] = label
            else:
                item["name"] = label or "无属性"
    return await sheet(
        "销售统计" if sale else "进货统计",
        [name for name, _ in cols] + ["仓库"],
        [[x[key] for _, key in cols] + ["、".join(h for h in x["warehouses"] if h)] for x in rows],
    )


@route(router, "GET", "/export/sales", "report.view")
async def export_sales(
    w: Work,
    since: dt.date,
    until: dt.date,
    group: str = "product",
    q: str = "",
    party: int | None = None,
    salesman: int | None = None,
    warehouse: int | None = None,
    category: int | None = None,
    product: int | None = None,
    sort: str = "amount",
    attribute: str = "",
    brand: str = "",
    business: Literal["", "normal", "return", "retail", "trade"] = "",
    gift: Literal["", "only", "exclude"] = "",
    employee: int | None = None,
    store: int | None = None,
):
    return await trade_sheet(
        w,
        "sale",
        group,
        since,
        until,
        q,
        party,
        salesman,
        warehouse,
        category,
        product,
        sort,
        attribute,
        brand,
        business,
        gift,
        employee,
        store,
    )


@route(router, "GET", "/export/purchases", "report.view")
async def export_purchases(
    w: Work,
    since: dt.date,
    until: dt.date,
    group: str = "product",
    q: str = "",
    party: int | None = None,
    warehouse: int | None = None,
    category: int | None = None,
    product: int | None = None,
    sort: str = "amount",
    attribute: str = "",
    brand: str = "",
    business: Literal["", "normal", "return"] = "",
    gift: Literal["", "only", "exclude"] = "",
    employee: int | None = None,
    store: int | None = None,
):
    return await trade_sheet(
        w,
        "purchase",
        group,
        since,
        until,
        q,
        party,
        None,
        warehouse,
        category,
        product,
        sort,
        attribute,
        brand,
        business,
        gift,
        employee,
        store,
    )


@route(router, "GET", "/export/statement/{ref}")
async def export_statement(w: Work, ref: int, since: dt.date, until: dt.date, returns: bool = True):
    r = await money.statement(w, ref=ref, since=since, until=until, returns=returns)
    rows = (
        [["", "期初", "", "", "", r["start"]]]
        + [
            [
                x["date"],
                x["name"],
                x["no"],
                (x["brief"] or x["note"]) + (f" 含优惠 {x['discount']}" if x["discount"] else ""),
                x["amount"],
                x["after"],
            ]
            for x in r["rows"]
        ]
        + [["", "期末", "", "", "", r["end"]]]
    )
    scope = "仅含授权范围内的记录　" if r["scoped"] else ""
    return await sheet(
        f"{r['party']['name']}对账单",
        ["日期", "业务", "单号", "内容", "增减", "余额"],
        rows,
        f"{r['title']}　{scope}对账单　{since} 至 {until}　{r['party']['name']}",
    )
