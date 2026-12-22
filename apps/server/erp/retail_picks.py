"""收银台快捷选品只读接口：热销商品、客户常购与全部商品。"""
import datetime as dt
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from . import catalog, docs, retail_core
from .auth import route
from .db import Args, Work
from .rules import Stop

router = APIRouter(prefix="/api/retail")
Page = Annotated[int, Query(ge=1, le=100000)]
Size = Annotated[int, Query(ge=1, le=200)]
RECENT_DAYS = 30
_COST_KEYS = ("buy_price", "cost", "value", "last", "profit", "gross", "stock_value", "all_value")


def _strip_cost(row: dict, *, clear_last: bool = False) -> dict:
    """快捷选品面向收银台，任何岗位均不输出成本与进价字段。"""
    out = {k: v for k, v in row.items() if k not in _COST_KEYS}
    units = out.get("units")
    if isinstance(units, list):
        out["units"] = [{k: v for k, v in u.items() if k not in _COST_KEYS} for u in units]
    if clear_last and "last_price" in out:
        out["last_price"] = {}
    return out


def _product_words(a: Args, q: str) -> list[str]:
    """按空格拆词匹配商品资料与大单位条码。"""
    clauses = []
    for tok in q.split()[:5]:
        p = a(f"%{tok}%")
        unit_bar = f"EXISTS (SELECT 1 FROM product_unit u WHERE u.product = p.id AND u.barcode ILIKE {p})"
        clauses.append(
            f"(p.name ILIKE {p} OR p.code ILIKE {p} OR p.spec ILIKE {p} "
            f"OR p.barcode ILIKE {p} OR p.pinyin ILIKE {p} OR p.brand ILIKE {p} OR {unit_bar})"
        )
    return clauses


def _basis(w: Work, mode: str, party: int | None, walkin: bool) -> str:
    parts = []
    if w.warehouses is not None:
        parts.append("仅授权仓")
    if w.own:
        parts.append("仅本人经手")
    tag = f"（{'、'.join(parts)}）" if parts else ""
    if mode == "hot":
        return f"按有权可见的已审零售销售小票统计{tag}，已扣退货；优先近 {RECENT_DAYS} 天净销量与频次，再按最近成交排序"
    if mode == "customer":
        if walkin:
            return "散客不统计客户常购，避免混入其他顾客记录；请在收银台选择已建档客户"
        if party is None:
            return "请先在收银台选择已建档客户，再查看该客户的常购商品"
        return f"按当前客户有权可见的已审零售销售小票统计{tag}，已扣退货；优先近 {RECENT_DAYS} 天常购频次与净销量，再按最近购买排序"
    return f"当前账套全部在售商品{tag}，显示所选仓库授权库存与当前客户零售价"


@route(router, "GET", "/picks", "sale.view")
async def picks(
    w: Work,
    mode: Literal["hot", "customer", "all"] = "hot",
    warehouse: int | None = None,
    party: int | None = None,
    category: int | None = None,
    q: str = "",
    page: Page = 1,
    size: Size = 24,
):
    """只读收银快捷选品：按当前账套、授权仓、本人范围与客户口径返回热销、客户常购或全部商品。"""
    if w.warehouses is not None and not w.warehouses:
        raise Stop(403, "你还没有能用的仓库，不能查看快捷选品")
    if warehouse is not None:
        w.in_warehouse(warehouse)
        wh = await w.db.fetchrow("SELECT id, active FROM warehouse WHERE id = $1", warehouse)
        if wh is None:
            raise Stop(404, "找不到这个仓库")
        if not wh["active"]:
            raise Stop(409, "仓库已停用")

    walkin = False
    if party is not None:
        walkin = bool(await retail_core.customer(w, party))
    customer_ready = party is not None and not walkin

    meta = {
        "mode": mode,
        "page": page,
        "size": size,
        "recent_days": RECENT_DAYS,
        "walkin": walkin,
        "customer_ready": customer_ready,
        "basis": _basis(w, mode, party, walkin),
        "scope": {"own_only": w.own, "warehouses_limited": w.warehouses is not None},
    }

    if mode == "all":
        res = await catalog.products(
            w, q=q, category=category, active=True,
            warehouse=warehouse, party=party, kind="sale",
            hot=False, page=page, size=size,
        )
        token = q.strip()
        if res["count"] == 0 and token and len(token.split()) == 1:
            res = await catalog.products(
                w, code=token, category=category, active=True,
                warehouse=warehouse, party=party, kind="sale",
                hot=False, page=page, size=size,
            )
        rows = [_strip_cost(r, clear_last=walkin) for r in res["rows"]]
        return {"rows": rows, "count": res["count"], **meta}

    if mode == "customer" and not customer_ready:
        return {"rows": [], "count": 0, **meta}

    recent_since = w.today - dt.timedelta(days=RECENT_DAYS - 1)
    a = Args(recent_since)
    where = [
        "t.kind = 'sale'",
        "d.type = 'sale'",
        "d.status = 'done'",
        "l.base > l.done",
        "p.active",
    ]
    if w.warehouses is not None:
        where.append(f"d.warehouse = ANY({a(w.warehouses)}::bigint[])")
    if w.own:
        where.append(f"{a(w.account)} IN ({docs.DOC_HANDLERS})")
    if mode == "customer":
        p_arg = a(party)
        where.append(f"t.party = {p_arg}")
        where.append(f"d.party = {p_arg}")
    if category is not None:
        where.append(f"p.category = {a(category)}")
    where += _product_words(a, q)

    cond = " AND ".join(where)
    base_from = (
        "FROM retail_ticket t "
        "JOIN doc d ON d.id = t.doc "
        "JOIN doc_line l ON l.doc = d.id "
        "JOIN product p ON p.id = l.product"
    )
    count = await w.db.fetchval(
        f"SELECT count(DISTINCT p.id) {base_from} WHERE {cond} AND ($1::date IS NOT NULL OR true)",
        *a.values,
    )
    if not count or (page - 1) * size >= count:
        return {"rows": [], "count": count or 0, **meta}

    order = (
        "(recent_qty > 0) DESC, recent_qty DESC, recent_tickets DESC, last_date DESC, "
        "sold_qty DESC, tickets DESC, last_doc DESC, id DESC"
        if mode == "hot"
        else "(recent_tickets > 0) DESC, recent_tickets DESC, recent_qty DESC, last_date DESC, "
        "tickets DESC, sold_qty DESC, last_doc DESC, id DESC"
    )
    ranked = await w.db.fetch(
        f"""SELECT id, recent_tickets, recent_qty, tickets, sold_qty, last_date, last_doc
            FROM (
                SELECT p.id,
                    count(DISTINCT d.id) FILTER (WHERE d.date >= $1) AS recent_tickets,
                    coalesce(sum(l.base - l.done) FILTER (WHERE d.date >= $1), 0) AS recent_qty,
                    count(DISTINCT d.id) AS tickets,
                    coalesce(sum(l.base - l.done), 0) AS sold_qty,
                    max(d.date) AS last_date,
                    max(d.id) AS last_doc
                {base_from}
                WHERE {cond}
                GROUP BY p.id
                HAVING sum(l.base - l.done) > 0
            ) s
            ORDER BY {order}
            LIMIT {a(size)} OFFSET {a((page - 1) * size)}""",
        *a.values,
    )
    page_ids = [r["id"] for r in ranked]
    if not page_ids:
        return {"rows": [], "count": count, **meta}

    hydrated = await catalog.products(
        w,
        ids=",".join(str(pid) for pid in page_ids),
        warehouse=warehouse,
        party=party,
        kind="sale",
        hot=False,
        page=1,
        size=len(page_ids),
    )
    by_id = {r["id"]: _strip_cost(r, clear_last=walkin) for r in hydrated["rows"] if r.get("active")}
    out = []
    for r in ranked:
        prod = by_id.get(r["id"])
        if prod is None:
            continue
        out.append(prod | {
            "pick": {
                "sold_qty": r["sold_qty"],
                "tickets": r["tickets"],
                "recent_qty": r["recent_qty"],
                "recent_tickets": r["recent_tickets"],
                "last_date": r["last_date"],
            },
        })
    return {"rows": out, "count": count, **meta}
