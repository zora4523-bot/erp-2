"""货品追溯输入及只读查询。审核时的实际分配及回退由 engine 处理。"""

import datetime as dt
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from .auth import route
from .db import Args, Work
from .rules import DOCS, Stop

router = APIRouter(prefix="/api")
CONVERSIONS = ("assemble", "disassemble")
Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=500)]


async def check_lines(w, b):
    if b.type in CONVERSIONS:
        inputs = {x.product for x in b.lines if not x.output}
        outputs = {x.product for x in b.lines if x.output}
        if not inputs or not outputs or inputs & outputs:
            raise Stop(422, "请分别选择原商品和新商品，不能使用同一商品")
        if any(x.output and x.weight == 0 for x in b.lines):
            raise Stop(422, "成本分摊权重必须大于 0")
    elif any(x.output for x in b.lines):
        raise Stop(422, "只有组装拆卸可以填写新商品")
    whs = {x.warehouse for x in b.lines if x.warehouse is not None and x.warehouse != b.warehouse}
    if whs:
        if b.type in ("transfer", "count"):
            raise Stop(422, "调拨或盘点时每行仓库必须和单据一致")
        w.in_warehouse(*whs)
        if len(whs) != await w.db.fetchval("SELECT count(*) FROM warehouse WHERE active AND id=ANY($1)", list(whs)):
            raise Stop(422, "行仓库不存在或已停用")
    if sum(len(x.serials) for x in b.lines) > 5000:
        raise Stop(422, "一张单最多录入 5000 个串码")


def validate(w, b, p, x, base, seen):
    if x.secondary and not p["secondary_unit"]:
        raise Stop(422, "商品未指定副数量单位")
    if b.type.endswith("_order"):
        if x.serials or x.batch or x.expires or x.made:
            raise Stop(422, "请在实际交货时填写批号和串码")
        return {}
    batch, sn = x.batch.strip(), [s.strip() for s in x.serials]
    if not p["batched"] and (batch or x.made or x.expires):
        raise Stop(422, "商品没有启用批次")
    if not p["serialized"] and sn:
        raise Stop(422, "商品没有启用串码")
    if not (p["batched"] or p["serialized"] or p["secondary_unit"]):
        return {}
    if p["serialized"]:
        if len(sn) != base or (b.type == "count" and x.unit not in ("", p["unit"])):
            raise Stop(422, "串码个数应与基本单位数量相同，盘点请使用基本单位")
        for code in sn:
            if not code or not code.isprintable() or code in seen:
                raise Stop(422, "串码为空、含控制字符或重复")
            seen.add(code)
    expires = x.expires
    if p["batched"]:
        incoming = b.type in ("purchase", "stock_in") or x.output or b.type == "sale_return" and not b.src
        if not batch and (
            incoming
            or b.type == "count"
            or p["serialized"]
            or not w.settings.get("auto_lots", True)
            and not (b.src and b.type.endswith("_return"))
        ):
            raise Stop(422, f"{p['name']} 请填写批号")
        if incoming:
            if not expires and x.made and p["shelf_days"]:
                try:
                    expires = x.made + dt.timedelta(days=p["shelf_days"])
                except OverflowError:
                    raise Stop(422, "到期日超出范围")
            if (not expires and (p["require_expiry"] or p["shelf_days"])) or (expires and x.made and expires < x.made):
                raise Stop(422, "请填写有效到期日或生产日期和保质期")
    return {
        "batch": batch,
        "require_expiry": bool(p["require_expiry"] or p["shelf_days"]),
        "made": x.made.isoformat() if x.made else None,
        "expires": expires.isoformat() if expires else None,
        "serials": sn,
        "batched": p["batched"],
        "serialized": p["serialized"],
        "dual": bool(p["secondary_unit"]),
    }


async def listing(w, a, select, tables, where, order, size, page):
    query = f"FROM {tables} WHERE {' AND '.join(where)}"
    count = await w.db.fetchval("SELECT count(*) " + query, *a.values)
    rows = await w.db.fetch(f"SELECT {select} {query} ORDER BY {order} LIMIT {a(size)} OFFSET {a((page - 1) * size)}", *a.values)
    return {"count": count, "rows": rows, "size": size, "page": page}


@route(router, "GET", "/stock/expiring", "stock.view")
async def expiring(
    w: Work,
    min_days: Annotated[int | None, Query(ge=-36500, le=36500)] = None,
    max_days: Annotated[int | None, Query(ge=-36500, le=36500)] = None,
    days: Annotated[int, Query(ge=0, le=36500)] = 30,
    q: str = "",
    batch: Annotated[str, Query(max_length=80)] = "",
    product: int | None = None,
    warehouse: int | None = None,
    attribute: str = "",
    state: Literal["soon", "all", "expired", "valid", "near"] = "soon",
    include_zero: bool = False,
    page: Page = 1,
    size: Size = 50,
):
    a = Args(w.stock_warehouses)
    where = ["($1::bigint[] IS NULL OR s.warehouse=ANY($1))"]
    if not include_zero:
        where.append("s.qty>0")
    if q:
        v = a("%" + q.strip() + "%")
        where.append(f"(p.name ILIKE {v} OR p.code ILIKE {v} OR s.batch ILIKE {v})")
    if batch.strip():
        where.append(f"s.batch={a(batch.strip())}")
    if product:
        where.append(f"s.product={a(product)}")
    if warehouse:
        where.append(f"s.warehouse={a(warehouse)}")
    if attribute:
        where.append(f"p.attributes::text ILIKE {a('%' + attribute + '%')}")
    if min_days is not None and max_days is not None and min_days > max_days:
        raise Stop(422, "最少剩余天数不能大于最多剩余天数")
    if min_days is not None:
        where.append(f"l.expires>=current_date+{a(min_days)}::int")
    if max_days is not None:
        where.append(f"l.expires<=current_date+{a(max_days)}::int")
    if state in ("soon", "near"):
        where.append(f"l.expires<=current_date+{a(days)}::int")
    if state in ("near", "valid"):
        where.append("l.expires>=current_date")
    if state == "expired":
        where.append("l.expires<current_date")
    return await listing(
        w,
        a,
        """s.product, s.warehouse, s.batch, l.made, l.expires, l.expires-current_date AS days,
            s.qty,s.secondary,p.secondary_unit, h.name AS warehouse_name, p.name, p.unit, p.attributes, p.code, p.spec""",
        """trace_stock s JOIN lot l USING(company,product,batch) JOIN product p ON p.id=s.product JOIN warehouse h ON h.id=s.warehouse""",
        where,
        "l.expires, s.product, s.batch, s.warehouse",
        size,
        page,
    )


@route(router, "GET", "/stock/serials", "stock.view")
async def serials(
    w: Work,
    q: str = "",
    product: int | None = None,
    warehouse: int | None = None,
    state: Literal["", "sold", "in", "out"] = "",
    history: bool = False,
    page: Page = 1,
    size: Size = 50,
):
    a = Args(w.stock_warehouses)
    where = ["($1::bigint[] IS NULL OR s.warehouse=ANY($1))"]
    # 库存中的串码归仓库。操作员可能没有经手入库单，此时只公开当前在库信息。
    link = f"{a(w.account)} IN (d.maker,d.prepared_by,d.salesman)" if w.own else "d.id IS NOT NULL"
    where.append(link if history else f"(s.state='in' OR {link})")
    if q:
        v = a("%" + q.strip() + "%")
        where.append(f"(p.name ILIKE {v} OR p.code ILIKE {v} OR s.code ILIKE {v})")
    for col, value in (("s.state", state), ("s.product", product), ("s.warehouse", warehouse)):
        if value:
            where.append(f"{col}={a(value)}")
    src = "serial_step s" if history else "serial_card c JOIN serial_step s ON s.id=c.step"
    data = await listing(
        w,
        a,
        """s.code, s.state, s.undo, s.at, s.warehouse, h.name AS warehouse_name, s.product, p.name,
        p.spec, s.batch, d.no, d.type, d.id AS doc, d.maker, d.prepared_by, d.salesman""",
        src + " JOIN product p ON p.id=s.product JOIN warehouse h ON h.id=s.warehouse LEFT JOIN doc d ON d.id=s.doc",
        where,
        "s.id DESC",
        size,
        page,
    )
    out = []
    for row in data["rows"]:
        item = dict(row)
        people = item.pop("maker"), item.pop("prepared_by"), item.pop("salesman")
        if not item["type"] or not w.can(DOCS[item["type"]].module + ".view") or (w.own and w.account not in people):
            item.update(doc=None, no=None, type=None)
        out.append(item)
    data["rows"] = out
    return data
