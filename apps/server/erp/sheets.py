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
from .catalog import OpeningIn, PartyIn, ProductIn, UnitIn, add_party, open_stock, party_gate, save_product, take
from .db import Work
from .directory import Profile
from .rules import ZERO, Stop

router = APIRouter(prefix="/api")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LIMIT = 5000


def excel_value(x):
    if isinstance(x, Decimal):
        # Excel 数字只有 15 位有效数字，超出的单价和数量按文本原样导出。
        return format(x, "f") if len(x.normalize().as_tuple().digits) > 15 else x
    return x.replace(tzinfo=None) if isinstance(x, dt.datetime) else x


def build(title: str, head: list[str], rows: list[list], note: str = "", codes: frozenset[str] = frozenset()) -> bytes:
    """codes 是要设成“文本”格式的列。"""
    # 流式写出，不保留工作表的全部单元格，也不在循环中反复扫描 max_row。
    wb = Workbook(write_only=True)
    name = re.sub(r"[\\/*?:\[\]\x00-\x1f]", "_", title).strip("'")[:31].rstrip("'") or "导出"
    ws = wb.create_sheet(name)
    ws.freeze_panes = "A3" if note else "A2"
    for i, h in enumerate(head, 1):
        longest = max([len(str(h)) * 2, *(sum(2 if ord(ch) > 255 else 1 for ch in str(r[i - 1] if r[i - 1] is not None else "")) for r in rows[:200])])
        ws.column_dimensions[get_column_letter(i)].width = min(max(longest + 2, 10), 40)
        if h in codes:
            ws.column_dimensions[get_column_letter(i)].number_format = "@"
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
        cells = [cell(x) for x in r]
        for c, h in zip(cells, head) if codes else ():
            if h in codes:
                c.number_format = "@"
        ws.append(cells)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def sheet(title: str, head: list[str], rows: list[list], note: str = "", codes: frozenset[str] = frozenset()) -> Response:
    body = await asyncio.to_thread(build, title, head, rows, note, codes)
    title = re.sub(r'[\\/*?:"<>|\x00-\x1f]', "_", title)
    return Response(body, media_type=XLSX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(title)}.xlsx"})


SAMPLE = "这一行是示例，导入时会跳过"      # 写在名称里：名称必填，删不掉，改成自己的就不再跳过。以前的模板是备注整格写这句，也跳过
# 常用的在前面，后一段用不上可以空着或整列删掉。读的时候按表头的名字认，以前的模板照样能导
PRODUCT_COLS = ["商品编号", "商品名称*", "规格", "分类", "品牌", "基本单位*", "条码", "进价", "批发价", "零售价", "最低售价", "库存下限", "大单位", "换算倍数", "大单位条码", "期初数量", "期初成本", "备注",
                "货位", "属性", "批次管理", "保质期天数", "串码管理", "副单位", "大单位批发价", "大单位零售价", "中单位", "中单位倍数", "中单位条码", "中单位批发价", "中单位零售价"]
UNITS = (("大单位", "换算倍数"), ("中单位", "中单位倍数"))
BILLING = {"税号": ("tax_id", 40), "发票抬头": ("invoice_title", 100), "开票地址": ("invoice_address", 200), "开票电话": ("invoice_phone", 40),
           "开户行": ("bank", 100), "账户名称": ("account_name", 100), "银行账号": ("bank_account", 80), "电子邮箱": ("email", 100)}
PARTY_COLS = ["名称*", "联系人", "电话", "地址", "价格类型", "欠款额度", "期初欠款", "备注", "分类", "等级", "业务员", "送货地址", *BILLING]
# 模板里设成文本：Excel 会把开头的 0 去掉，还会把 15 位以后的数字变成 0
CODES = frozenset({"商品编号", "条码", "大单位条码", "中单位条码", "电话", "税号", "开票电话", "银行账号"})


@route(router, "GET", "/products/template")
async def product_template(w: Work):
    rows = [
        ["", f"农夫山泉（{SAMPLE}）", "550ml", "饮料", "农夫山泉", "瓶", "6921168509256", 1.1, 1.5, 2, 1.3, 48, "箱", 24, "", 240, 1.1, "", "A-01-03", "", "", "", "", "", 34, "", "提", 6, "", "", ""],
        ["", f"纯牛奶（{SAMPLE}）", "250ml", "乳品", "", "盒", "", 2.1, 2.6, 3.5, "", "", "箱", 24, "", "", "", "", "冷库 2 层", "口味 原味；包装 利乐砖", "是", 180, "", "", "", "", "", "", "", "", ""],
    ]
    return await sheet("商品导入模板", PRODUCT_COLS, rows, "带 * 的必须填，其余用不上的可以空着，也可以整列删掉。商品编号不填会自动编。大单位例如 1 箱 = 24 瓶：大单位填“箱”，换算倍数填 24；中单位同理，单位的价格空着就按倍数算。"
                       "属性写成“颜色 红；尺码 L”。批次管理、串码管理填“是”或空着。期初数量会记到默认仓库；分批次、串码或带副单位的商品，期初数量请空着，导入后到期初库存单里填。", CODES)


@route(router, "GET", "/parties/template")
async def party_template(w: Work):
    return await sheet("往来单位导入模板", PARTY_COLS, [[f"王记超市（{SAMPLE}）", "王老板", "13800000000", "建设路 12 号", "批发", 5000, 1200, "", "超市", "A 级", "", "建设路 12 号后门", "", "", "", "", "", "", "", ""]],
                       "带 * 的必须填，其余用不上的可以空着，也可以整列删掉。价格类型填“批发”或“零售”。等级、业务员、送货地址只用于客户，业务员要先在系统里建好。期初欠款是启用系统前就欠的钱，多付的填负数。", CODES)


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
        want, must = {c.rstrip("*") for c in cols}, {c.rstrip("*") for c in cols if c.endswith("*")}
        title = next(c.rstrip("*") for c in cols if c.endswith("*"))      # 名称那一列
        head, out = None, []
        for n, row in enumerate(ws.iter_rows(values_only=True), 1):
            cells = ["" if v is None else str(int(v)) if isinstance(v, float) and v.is_integer() else str(v).strip() for v in row]
            if head is None:
                names = [c.rstrip("*") for c in cells]
                if must <= set(names) or sum(c in want for c in names) >= 2:
                    head = names
                elif n > 10:
                    break
                continue
            if any(cells) and SAMPLE not in cells and SAMPLE not in dict(zip(head, cells)).get(title, ""):
                cut = next((h for h, v in zip(head, row) if h in want and isinstance(v, (int, float)) and abs(v) >= 10**15), None)
                if cut:      # 银行账号这类长号码存成数字时，后几位已经丢了，不能悄悄收下
                    raise Stop(422, f"第 {n} 行“{cut}”超过 15 位，Excel 会把后面的数字变成 0。请把这一列设成“文本”格式，再填一遍完整的号码")
                out.append((n, {h: c for h, c in zip(head, cells) if h in want}))
            if len(out) > LIMIT:
                raise Stop(413, f"一次最多导入 {LIMIT} 行，请分几次")
        if head is None:
            raise Stop(422, "找不到表头，请用下载的模板填写")
        if not out:
            raise Stop(422, "表格里没有数据")
        return out
    return await asyncio.to_thread(parse)


async def queue(w: Work):
    """同一家企业的导入排队做。两个人同时导同一个文件，后一个要看得见前一个刚导进来的，才拦得住重复。不影响别人开单。"""
    await w.db.execute("SELECT 1 FROM tenant WHERE id = $1 FOR NO KEY UPDATE", w.company)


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
        errors.append(f"{name}最多 {places} 位小数" if places else f"{name}要填整数")
        return ZERO
    return v


def yes(x: dict, name: str, errors: list[str]) -> bool:
    if x.get(name, "") not in ("", "是", "否"):
        errors.append(f"{name}只能填是或否")
    return x.get(name) == "是"


def traits(text: str, errors: list[str]) -> dict[str, str]:
    """“颜色 红；尺码 L”拆成属性，写成“颜色：红”“颜色=红”也认。"""
    out: dict[str, str] = {}
    for part in filter(None, (t.strip() for t in re.split(r"[；;\n]", text))):
        key, *value = re.split(r"\s*[：:=]\s*|\s+", part, maxsplit=1)
        if not key or not value or not value[0] or len(key) > 30 or len(value[0]) > 60:
            errors.append(f"属性“{part[:20]}”要写成“颜色 红”，几个属性用分号隔开")
        elif key in out:
            errors.append(f"属性“{key}”写了两次")
        else:
            out[key] = value[0]
    if len(out) > 10:
        errors.append("属性最多 10 个")
    return out


def report(bad: list[str]):
    if bad:
        raise Stop(422, f"有 {len(bad)} 处要改，整批都没有导入：" + "；".join(bad[:5]) + ("……" if len(bad) > 5 else ""), rows=bad[:200])


@route(router, "POST", "/products/import", "product.edit")
async def import_products(w: Work, request: Request):
    rows = await read_rows(request, PRODUCT_COLS)
    await queue(w)
    groups = {r["name"]: r["id"] for r in await w.db.fetch("SELECT id, name FROM category")}
    used = {c for r in await w.db.fetch("SELECT code, barcode FROM product UNION ALL SELECT '', barcode FROM product_unit") for c in (("c", r["code"]), ("b", r["barcode"])) if c[1]}
    used |= {("n", r["name"], r["spec"], r["brand"], tuple(sorted(r["attributes"].items()))) for r in await w.db.fetch("SELECT name, spec, brand, attributes FROM product")}
    home = await w.db.fetchval("SELECT id FROM warehouse WHERE active AND ($1::bigint[] IS NULL OR id = ANY($1)) ORDER BY is_default DESC, id LIMIT 1", w.warehouses)
    bad, opening = [], []
    for n, x in rows:
        e: list[str] = []
        name, unit, code = x.get("商品名称", ""), x.get("基本单位", "") or "个", x.get("商品编号", "")
        if not name:
            e.append("商品名称没有填")
        for mark in ([("c", code)] if code else []) + [("b", x[f]) for f in ("条码", "大单位条码", "中单位条码") if x.get(f)]:
            if mark in used:
                e.append(f"{'编号' if mark[0] == 'c' else '条码'} {mark[1]} 重复")
            used.add(mark)
        attrs = traits(x.get("属性", ""), e)
        same = ("n", name, x.get("规格", ""), x.get("品牌", ""), tuple(sorted(attrs.items())))
        if name and same in used:            # 同一个文件导了两次，也不会多出一份商品
            e.append(f"“{' '.join(t for t in (*same[1:3], *attrs.values()) if t)}”已经有了")
        used.add(same)
        num = {k: number(x, k, e, w.price_digits) for k in ("进价", "批发价", "零售价", "最低售价", "期初成本", "大单位批发价", "大单位零售价", "中单位批发价", "中单位零售价")}
        if any(v >= 10**8 for v in num.values()):
            e.append("单价整数部分最多 8 位")
        num.update(库存下限=number(x, "库存下限", e, 8), 期初数量=number(x, "期初数量", e, w.qty_digits), 换算倍数=number(x, "换算倍数", e, 6), 中单位倍数=number(x, "中单位倍数", e, 6), 保质期天数=number(x, "保质期天数", e, 0))
        if max(num["库存下限"], num["期初数量"]) >= 10**9:
            e.append("数量整数部分最多 9 位")
        if num["保质期天数"] > 36500:
            e.append("保质期天数最多 36500")
        for title, times in UNITS:
            if not x.get(title) and any(x.get(title + f) for f in ("条码", "批发价", "零售价")):
                e.append(f"填了{title}的条码或价格，但没有填{title}")
            elif x.get(title) and (not Decimal("0.0001") <= num[times] <= 1_000_000 or x[title] == unit):
                e.append(f"{title}要填换算倍数，而且不能和基本单位同名")
        for field, most in (("商品名称", 100), ("规格", 100), ("商品编号", 40), ("品牌", 40), ("基本单位", 10), ("大单位", 10), ("中单位", 10), ("副单位", 10), ("条码", 40), ("大单位条码", 40), ("中单位条码", 40), ("分类", 40), ("货位", 80), ("备注", 500)):
            if len(x.get(field, "")) > most:
                e.append(f"{field}太长")
        batched, serialized = yes(x, "批次管理", e), yes(x, "串码管理", e)
        if num["期初数量"] > 0 and home is None:
            e.append("没有可用的仓库，不能带期初数量")
        if not e:
            group = x.get("分类", "")
            if group and group not in groups:
                groups[group] = await w.db.fetchval("INSERT INTO category(company, name) VALUES ($1, $2) RETURNING id", w.company, group)
            b = ProductIn(code=code, name=name, spec=x.get("规格", ""), category=groups.get(group), brand=x.get("品牌", ""), unit=unit, barcode=x.get("条码", ""), buy_price=num["进价"], trade_price=num["批发价"], retail_price=num["零售价"],
                          min_price=num["最低售价"], low_stock=num["库存下限"], note=x.get("备注", ""), location=x.get("货位", ""), attributes=attrs, batched=batched, shelf_days=int(num["保质期天数"]) or None, serialized=serialized, secondary_unit=x.get("副单位", ""),
                          units=[UnitIn(name=x[t], factor=num[times], barcode=x.get(t + "条码", ""), trade_price=num[t + "批发价"], retail_price=num[t + "零售价"]) for t, times in UNITS if x.get(t)],
                          opening=[OpeningIn(warehouse=home, qty=num["期初数量"], price=num["期初成本"] or num["进价"] if w.cost else ZERO)] if num["期初数量"] > 0 else [])
            try:
                ref = await save_product(w, b)
                opening += [(ref, name, b.spec, unit, o.qty, o.price) for o in b.opening]
            except Stop as stop:      # 规则都在保存商品那里。这一行不行也接着查后面的，最后整批退回
                e.append(stop.message)
        bad += [f"第 {n} 行 {t}" for t in e]
    report(bad)
    for i in range(0, len(opening), 500):
        await open_stock(w, home, opening[i:i + 500])
    await w.log("导入商品", "", f"{len(rows)} 个")
    return {"count": len(rows)}


@route(router, "POST", "/parties/import")
async def import_parties(w: Work, request: Request, kind: Literal["customer", "supplier"]):
    party_gate(w, kind)
    rows = await read_rows(request, PARTY_COLS)
    await queue(w)
    names = {r["name"] for r in await w.db.fetch("SELECT name FROM party WHERE kind = $1", kind)}
    people: dict[str, list[int]] = {}
    for r in await w.db.fetch("SELECT account AS id, name FROM member WHERE active UNION ALL SELECT id, name FROM salesperson WHERE active"):
        people.setdefault(r["name"], []).append(r["id"])
    bad, options = [], set()
    for n, x in rows:
        e: list[str] = []
        name, person = x.get("名称", ""), x.get("业务员", "")
        if not name:
            e.append("名称没有填")
        elif name in names:
            e.append(f"“{name}”已经有了")
        names.add(name)
        if x.get("价格类型", "") not in ("", "批发", "零售"):
            e.append("价格类型只能填批发或零售")
        for field, most in (("名称", 80), ("联系人", 40), ("电话", 40), ("地址", 200), ("备注", 500), ("分类", 60), ("等级", 60), ("送货地址", 200), *((f, most) for f, (_, most) in BILLING.items())):
            if len(x.get(field, "")) > most:
                e.append(f"{field}太长")
        if kind == "supplier":
            e += [f"供应商不用填{f}，请清空这一列" for f in ("等级", "业务员", "送货地址") if x.get(f)]
        elif person and len(people.get(person, [])) != 1:
            e.append(f"叫“{person[:20]}”的业务员不止一个，请先空着，导入后到客户资料里选" if person in people else f"没有叫“{person[:20]}”的业务员，请先建好或空着")
        credit, opening = number(x, "欠款额度", e, 2), number(x, "期初欠款", e, 2, True)
        if not e:
            contact, phone = x.get("联系人", ""), x.get("电话", "")
            more = {key: x[f] for f, (key, _) in BILLING.items() if x.get(f)} | {key: x[f] for f, key in (("分类", "group"), ("等级", "grade")) if x.get(f)}
            if x.get("送货地址"):
                more["addresses"] = [dict(contact=contact, phone=phone, address=x["送货地址"], default=True)]
            b = PartyIn(kind=kind, name=name, contact=contact, phone=phone, address=x.get("地址", ""), level="retail" if x.get("价格类型") == "零售" else "trade", salesman=people[person][0] if person else None,
                        credit_limit=credit if x.get("欠款额度") else None, note=x.get("备注", ""), opening=opening, profile=Profile(**more) if more else None)
            options |= {(where, more[key]) for where, key in ((kind, "group"), ("grade", "grade")) if key in more}
            try:
                await add_party(w, b)
            except Stop as stop:
                e.append(stop.message)
        bad += [f"第 {n} 行 {t}" for t in e]
    report(bad)
    if options:      # 新的分类和等级也加进选项，列表才能按它筛选
        await w.db.executemany("INSERT INTO directory(company, kind, name) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING", [(w.company, *o) for o in sorted(options)])
    return {"count": len(rows)}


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
