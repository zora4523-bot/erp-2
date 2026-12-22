"""Excel 导入导出。导入先检查全部行，有一行不对就整批不进，并指出是哪一行。"""
import asyncio
import datetime as dt
import io
import zipfile
from decimal import Decimal, InvalidOperation
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import Response
from openpyxl import Workbook, load_workbook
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


def build(title: str, head: list[str], rows: list[list], note: str = "") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    if note:
        ws.append([note])
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(len(head), 1))
        ws["A1"].alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[1].height = 48
    ws.append(head)
    top = ws.max_row
    for c in ws[top]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="E8EEF7")
    for row_no, r in enumerate(rows, top + 1):
        ws.append([float(x) if isinstance(x, Decimal) else x.replace(tzinfo=None) if isinstance(x, dt.datetime) else x for x in r])
        # 只取刚写入的单元格，避免逐行重新扫描整张表来查行列上限。
        for col in range(1, len(r) + 1):
            c = ws.cell(row_no, col)
            if isinstance(c.value, str):      # 名字里写了等号也只当文字，不会变成公式
                c.data_type = "s"
    for i, h in enumerate(head, 1):
        longest = max([len(str(h)) * 2, *(sum(2 if ord(ch) > 255 else 1 for ch in str(r[i - 1] if r[i - 1] is not None else "")) for r in rows[:200])])
        ws.column_dimensions[get_column_letter(i)].width = min(max(longest + 2, 10), 40)
    ws.freeze_panes = ws.cell(row=top + 1, column=1)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def sheet(title: str, head: list[str], rows: list[list], note: str = "") -> Response:
    body = await asyncio.to_thread(build, title, head, rows, note)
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
        v = round(Decimal(s), places)
    except InvalidOperation:
        errors.append(f"{name}“{s}”不是数字")
        return ZERO
    if not v.is_finite() or abs(v) > Decimal(10) ** 11 or (v < 0 and not negative):
        errors.append(f"{name}“{s}”不对")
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
        num = {k: number(x, k, e) for k in ("进价", "批发价", "零售价", "最低售价", "期初成本")} | {k: number(x, k, e, 6) for k in ("库存下限", "换算倍数", "期初数量")}
        big = x.get("大单位", "")
        if big and (num["换算倍数"] <= 0 or big == unit):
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
async def export_products(w: Work, q: str = "", category: int | None = None):
    # 导出沿用商品可见性和总量限制，减少大表重复跳过前页的开销。
    rows = await everything(lambda page: catalog.products(w, q=q, category=category, page=page, size=5000))
    cost = w.cost
    head = ["商品编号", "商品名称", "规格", "分类", "品牌", "基本单位", "条码"] + (["进价", "平均成本"] if cost else []) + ["批发价", "零售价", "最低售价", "库存下限", "当前库存", "备注"]
    return await sheet("商品", head, [[x["code"], x["name"], x["spec"], x["category_name"], x["brand"], x["unit"], x["barcode"], *([x["buy_price"], x["cost"]] if cost else []), x["trade_price"], x["retail_price"], x["min_price"], x["low_stock"], x["stock"], x["note"]] for x in rows])


@route(router, "GET", "/export/parties")
async def export_parties(w: Work, kind: Literal["customer", "supplier"], q: str = "", owe: bool = False):
    rows = await everything(lambda page: catalog.parties(w, kind=kind, q=q, owe=owe, page=page, size=500))
    return await sheet("客户" if kind == "customer" else "供应商", ["名称", "联系人", "电话", "地址", "欠款", "备注"], [[x["name"], x["contact"], x["phone"], x["address"], x.get("balance"), x["note"]] for x in rows])


@route(router, "GET", "/export/docs")
async def export_docs(w: Work, type: str, q: str = "", status: str = "", party: int | None = None, warehouse: int | None = None, salesman: int | None = None, since: dt.date | None = None, until: dt.date | None = None, pay: str = "", progress: str = ""):
    rows = await everything(lambda page: docs.listing(w, type=type, q=q, status=status, party=party, warehouse=warehouse, salesman=salesman, since=since, until=until, pay=pay, progress=progress, page=page, size=500), 10000)
    state = {"draft": "未审核", "done": "已审核", "void": "已作废"}
    return await sheet("单据", ["单号", "种类", "日期", "往来单位", "仓库", "商品", "数量", "金额", "已结", "业务员", "制单人", "状态", "备注"],
                       [[x["no"], x["type_name"], x["date"], x["party_name"], x["warehouse_name"], x["brief"], x["qty"], x.get("total"), x.get("settled"), x["salesman_name"], x["maker_name"], state[x["status"]], x["note"]] for x in rows])


@route(router, "GET", "/export/stock")
async def export_stock(w: Work, q: str = "", warehouse: int | None = None, category: int | None = None, state: str = ""):
    w.need("stock.view")
    rows = await everything(lambda page: reports.stock(w, q=q, warehouse=warehouse, category=category, state=state, page=page, size=500))
    return await sheet("库存", ["商品编号", "商品名称", "规格", "单位", "数量"] + (["平均成本", "库存金额"] if w.cost else []) + ["各仓库"],
                       [[x["code"], x["name"], x["spec"], x["unit"], x["qty"], *([x["cost"], x["value"]] if w.cost else []), "，".join(f"{p['warehouse']} {p['qty']}" for p in x["parts"] or [])] for x in rows])


@route(router, "GET", "/export/sales")
async def export_sales(w: Work, since: dt.date, until: dt.date, group: str = "product", q: str = "", party: int | None = None, salesman: int | None = None, warehouse: int | None = None, category: int | None = None):
    w.need("report.view")
    rows = await everything(lambda page: reports.sales(w, since=since, until=until, group=group, q=q, party=party, salesman=salesman, warehouse=warehouse, category=category, page=page, size=5000))
    return await sheet("销售统计", ["名称", "规格", "单位", "单数", "数量", "销售额", "其中退货"] + (["成本", "毛利"] if w.cost else []), [[x["name"], x["spec"], x["unit"], x["docs"], x["qty"], x["amount"], x["returned"], *([x["cost"], x["profit"]] if w.cost else [])] for x in rows])


@route(router, "GET", "/export/statement/{ref}")
async def export_statement(w: Work, ref: int, since: dt.date, until: dt.date):
    r = await money.statement(w, ref=ref, since=since, until=until)
    rows = [["", "期初", "", "", "", r["start"]]] + [[x["date"], x["name"], x["no"], x["brief"] or x["note"], x["amount"], x["after"]] for x in r["rows"]] + [["", "期末", "", "", "", r["end"]]]
    return await sheet(f"{r['party']['name']}对账单", ["日期", "业务", "单号", "内容", "增减", "余额"], rows, f"{r['title']}　对账单　{since} 至 {until}　{r['party']['name']}")
