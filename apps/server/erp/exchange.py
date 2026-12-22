"""积分兑换：复用 retail_core.redeem / change_exchange / balance，仅做列表、明细、开单和状态动作。"""
import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from . import docs, retail_core
from .auth import route
from .db import Args, Work
from .report_scope import MEMBERS, person_filter
from .rules import ZERO, Stop, cents

router = APIRouter(prefix="/api/exchanges")
Points = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
UnitPoints = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]
PosQty = Annotated[Decimal, Field(gt=0, max_digits=17, decimal_places=8)]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPORT_LIMIT = 20000
EXPORT_PAGE_SIZE = 200
STATES = {"draft": "未审核", "done": "已审核", "void": "已作废"}
EXPORT_HEAD = [
    "单号",
    "日期",
    "客户",
    "仓库",
    "商品",
    "数量",
    "单据积分",
    "实际积分",
    "实收积分",
    "整单优惠",
    "实收减免",
    "制单人",
    "审核人",
    "状态",
    "备注",
]


class ExchangeLineIn(retail_core.TraceLine):
    product: int
    unit: str = Field(default="", max_length=10)
    qty: PosQty
    unit_points: UnitPoints
    note: str = Field(default="", max_length=200)


class ExchangeIn(BaseModel):
    key: docs.Key
    date: dt.date | None = None
    party: int
    warehouse: int
    lines: list[ExchangeLineIn] = Field(min_length=1, max_length=500)
    actual_points: Points | None = None
    paid_points: Points | None = None
    note: str = Field(default="", max_length=500)
    approve: bool = False


def _caps(w: Work, status: str, ours: bool) -> dict[str, bool]:
    return {
        "approve": ours and status == "draft" and docs.may_approve(w, "stock_out"),
        "unapprove": ours and status == "done" and w.can("stock.approve"),
        "void": ours and status != "void" and (w.can("stock.approve") if status == "done" else True),
    }


async def _safe_balance(w: Work, party: int, active: bool, salesman: int | None) -> Decimal | None:
    if not active or w.warehouses == [] or (w.own and salesman not in (None, w.account)):
        return None
    return await retail_core.balance(w, party)


@route(router, "POST", "")
async def create(w: Work, body: ExchangeIn):
    retail_core.exchange_access(w)
    if any(x.unit for x in body.lines):
        ids = sorted({x.product for x in body.lines if x.unit})
        units = {r["id"]: (r["name"], r["unit"]) for r in await w.db.fetch("SELECT id, name, unit FROM product WHERE id = ANY($1)", ids)}
        for n, x in enumerate(body.lines, 1):
            if x.unit and x.product in units and x.unit != units[x.product][1]:
                raise Stop(422, f"第 {n} 行 {units[x.product][0]} 积分兑换仅支持基本单位（{units[x.product][1]}）")
    line_rows = []
    for n, x in enumerate(body.lines, 1):
        lp = cents(x.qty * x.unit_points)
        if lp <= 0:
            raise Stop(422, f"第 {n} 行积分须大于 0")
        line_rows.append((n, x.unit_points, lp))
    doc_points = sum((lp for _, _, lp in line_rows), ZERO)
    actual_points = doc_points if body.actual_points is None else body.actual_points
    paid_points = actual_points if body.paid_points is None else body.paid_points
    if actual_points <= 0 or actual_points > doc_points:
        raise Stop(422, "实际积分须大于 0 且不能超过单据积分")
    if paid_points <= 0 or paid_points > actual_points:
        raise Stop(422, "实收积分须大于 0 且不能超过实际积分")
    if (actual_points < doc_points or paid_points < actual_points) and not w.can("price.edit"):
        raise Stop(403, "你没有给优惠的权限，不能调低实际积分或实收积分")
    doc_body = docs.DocIn(
        key=body.key, type="stock_out", date=body.date, warehouse=body.warehouse, reason="gift", note=body.note,
        approve=body.approve, lines=[docs.LineIn(product=x.product, unit="", qty=x.qty, note=x.note,
            batch=x.batch, serials=x.serials, secondary=x.secondary or ZERO) for x in body.lines],
    )
    res = await retail_core.redeem(w, doc_body, body.party, paid_points, docs.digest(body))
    if res.get("repeated"):
        ex = await w.db.fetchrow("SELECT doc_points, actual_points, paid_points FROM exchange WHERE doc = $1", res["id"])
        dp, ap, pp = (ex["doc_points"], ex["actual_points"], ex["paid_points"]) if ex else (doc_points, actual_points, -res["points"])
        return {"id": res["id"], "no": res["no"], "status": res["status"], "doc_points": dp, "actual_points": ap,
                "paid_points": pp, "discount_points": dp - ap, "waive_points": ap - pp, "repeated": True}
    await w.db.execute("INSERT INTO exchange(company, doc, doc_points, actual_points, paid_points) VALUES ($1, $2, $3, $4, $5)",
                       w.company, res["id"], doc_points, actual_points, paid_points)
    await w.db.execute("""INSERT INTO exchange_line(company, doc, n, unit_points, points)
        SELECT $1, $2, * FROM unnest($3::int[], $4::numeric[], $5::numeric[])""",
                       w.company, res["id"], [x[0] for x in line_rows], [x[1] for x in line_rows], [x[2] for x in line_rows])
    return {"id": res["id"], "no": res["no"], "status": res["status"], "doc_points": doc_points, "actual_points": actual_points,
            "paid_points": paid_points, "discount_points": doc_points - actual_points, "waive_points": actual_points - paid_points}


async def detail(w: Work, ref: int) -> dict:
    retail_core.exchange_access(w)
    d = await w.db.fetchrow(f"""SELECT d.id, d.no, d.date, d.status, d.warehouse, d.maker, d.salesman, d.approver,
        d.note, d.created_at, d.approved_at, t.party, e.doc_points, e.actual_points, e.paid_points,
        p.name AS party_name, p.phone AS party_phone, p.active AS party_active, p.salesman AS party_salesman,
        wh.name AS warehouse_name, m.name AS maker_name, a.name AS approver_name
        FROM doc d
        JOIN retail_ticket t ON t.doc = d.id AND t.kind = 'exchange'
        JOIN exchange e ON e.doc = d.id
        JOIN party p ON p.id = t.party
        JOIN warehouse wh ON wh.id = d.warehouse
        LEFT JOIN {MEMBERS} m ON m.account = d.maker
        LEFT JOIN {MEMBERS} a ON a.account = d.approver
        WHERE d.id = $1 AND d.type = 'stock_out' AND d.reason = 'gift'""", ref)
    if d is None:
        if w.warehouses is not None:
            raise Stop(403, "找不到这张单，或这个仓库不在你的范围内")
        raise Stop(404, "找不到这张兑换单")
    w.in_warehouse(d["warehouse"])
    if not docs.mine(w, d):
        raise Stop(403, "这张兑换单不是你经手的")
    lines = [dict(x) for x in await w.db.fetch("""SELECT l.n, l.product, p.code, p.barcode, p.active AS product_active,
        l.name, l.spec, l.unit, l.qty, el.unit_points, el.points, l.note, l.secondary,
        l.tracking->>'batch' AS batch,l.tracking->'serials' AS serials
        FROM doc_line l
        JOIN exchange_line el ON el.doc = l.doc AND el.n = l.n
        JOIN product p ON p.id = l.product
        WHERE l.doc = $1 ORDER BY l.n""", ref)]
    avail = await _safe_balance(w, d["party"], d["party_active"], d["party_salesman"])
    ours = (w.warehouses is None or d["warehouse"] in w.warehouses) and docs.mine(w, d)
    out = dict(d)
    out.pop("salesman")
    out.pop("party_salesman")
    return out | {
        "available_points": avail,
        "discount_points": d["doc_points"] - d["actual_points"],
        "waive_points": d["actual_points"] - d["paid_points"],
        "lines": lines,
        "can": _caps(w, d["status"], ours),
    }


@route(router, "GET", "")
async def listing(w: Work, q: str = "", status: Literal["", "draft", "done", "void"] = "", party: int | None = None,
                  warehouse: int | None = None, product: int | None = None, maker: int | None = None,
                  since: dt.date | None = None, until: dt.date | None = None,
                  page: Annotated[int, Query(ge=1, le=100000)] = 1, size: Annotated[int, Query(ge=1, le=200)] = 20):
    retail_core.exchange_access(w)
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    a = Args()
    where = ["d.type = 'stock_out'", "d.reason = 'gift'", "t.kind = 'exchange'"]
    if status:
        where.append(f"d.status = {a(status)}")
    else:
        where.append("d.status <> 'void'")
    for tok in q.split()[:5]:
        like = a(f"%{tok}%")
        where.append(
            f"(d.no ILIKE {like} OR d.note ILIKE {like} OR p.name ILIKE {like} OR p.pinyin ILIKE {like} OR p.phone ILIKE {like}"
            f" OR EXISTS (SELECT 1 FROM {MEMBERS} m WHERE m.account = d.maker AND m.name ILIKE {like})"
            f" OR EXISTS (SELECT 1 FROM doc_line l JOIN product g ON g.id = l.product WHERE l.doc = d.id"
            f" AND (l.name ILIKE {like} OR l.spec ILIKE {like} OR g.code ILIKE {like} OR g.barcode ILIKE {like} OR g.pinyin ILIKE {like})))"
        )
    if party is not None:
        where.append(f"t.party = {a(party)}")
    if warehouse is not None:
        where.append(f"d.warehouse = {a(warehouse)}")
    if product is not None:
        where.append(f"EXISTS (SELECT 1 FROM doc_line l WHERE l.doc = d.id AND l.product = {a(product)})")
    if maker is not None:
        where.append(person_filter(a, "d.maker", maker))
    if since:
        where.append(f"d.date >= {a(since)}")
    if until:
        where.append(f"d.date <= {a(until)}")
    if w.own:
        where.append(f"{a(w.account)} IN (d.maker, d.salesman)")
    if w.warehouses is not None:
        where.append(f"d.warehouse = ANY({a(w.warehouses)}::bigint[])")
    base = f"""FROM doc d
        JOIN retail_ticket t ON t.doc = d.id AND t.kind = 'exchange'
        JOIN exchange e ON e.doc = d.id
        JOIN party p ON p.id = t.party
        WHERE {' AND '.join(where)}"""
    sums = await w.db.fetchrow(f"""SELECT count(*) AS count,
        count(*) FILTER (WHERE d.status = 'done') AS approved_count,
        coalesce(sum(e.doc_points) FILTER (WHERE d.status = 'done'), 0) AS doc_points,
        coalesce(sum(e.actual_points) FILTER (WHERE d.status = 'done'), 0) AS actual_points,
        coalesce(sum(e.paid_points) FILTER (WHERE d.status = 'done'), 0) AS paid_points
        {base}""", *a.values)
    rows = await w.db.fetch(f"""SELECT d.id, d.no, d.date, d.status, t.party, p.name AS party_name,
        d.warehouse, wh.name AS warehouse_name,
        d.maker, m.name AS maker_name, a.name AS approver_name, e.doc_points, e.actual_points, e.paid_points,
        d.note, d.created_at, x.brief, x.count AS lines, x.qty
        FROM (SELECT d.id {base} ORDER BY d.date DESC, d.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}) pick
        JOIN doc d ON d.id = pick.id
        JOIN retail_ticket t ON t.doc = d.id AND t.kind = 'exchange'
        JOIN exchange e ON e.doc = d.id
        JOIN party p ON p.id = t.party
        JOIN warehouse wh ON wh.id = d.warehouse
        LEFT JOIN {MEMBERS} m ON m.account = d.maker
        LEFT JOIN {MEMBERS} a ON a.account = d.approver
        LEFT JOIN LATERAL (SELECT string_agg(l.name, '、' ORDER BY l.n) FILTER (WHERE l.n <= 3) AS brief,
            count(*) AS count, sum(l.base) AS qty FROM doc_line l WHERE l.doc = d.id) x ON true
        ORDER BY d.date DESC, d.id DESC""", *a.values)
    # 一次查当页的客户。只读各自的最新积分，不能对每条记录重新查客户和小票。
    customers = {r["party"] for r in rows}
    if party is not None:
        customers.add(party)
    balances = {}
    if customers and w.warehouses != []:
        balances = dict(await w.db.fetch(
            """SELECT p.id,coalesce((SELECT score FROM wallet_move m WHERE m.party=p.id ORDER BY m.id DESC LIMIT 1),0)
            FROM party p WHERE p.id=ANY($1) AND p.active AND NOT p.walkin AND p.kind='customer'
              AND ($2::bigint IS NULL OR p.salesman IS NULL OR p.salesman=$2)""",
            list(customers), w.account if w.own else None))
    out = []
    for r in rows:
        x = dict(r)
        out.append(x | {
            "available_points": balances.get(r["party"]),
            "discount_points": r["doc_points"] - r["actual_points"],
            "waive_points": r["actual_points"] - r["paid_points"],
            "can": _caps(w, r["status"], True),
        })
    return {
        "rows": out, "page": page, "size": size, **dict(sums),
        "discount_points": sums["doc_points"] - sums["actual_points"],
        "waive_points": sums["actual_points"] - sums["paid_points"],
        "party_points": balances.get(party),
    }


@route(
    router,
    "GET",
    "/export",
    response_class=Response,
    responses={
        200: {
            "description": "积分兑换 Excel 工作簿",
            "content": {XLSX: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def export(
    w: Work,
    q: str = "",
    status: Literal["", "draft", "done", "void"] = "",
    party: int | None = None,
    warehouse: int | None = None,
    product: int | None = None,
    maker: int | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
):
    retail_core.exchange_access(w)
    if since and until and since > until:
        raise Stop(422, "开始日期不能晚于结束日期")
    from . import sheets

    rows = await sheets.everything(
        lambda page: listing(
            w,
            q=q,
            status=status,
            party=party,
            warehouse=warehouse,
            product=product,
            maker=maker,
            since=since,
            until=until,
            page=page,
            size=EXPORT_PAGE_SIZE,
        ),
        EXPORT_LIMIT,
    )
    return await sheets.sheet(
        "积分兑换",
        EXPORT_HEAD,
        [
            [
                x["no"],
                x["date"].isoformat() if isinstance(x["date"], dt.date) else str(x["date"] or ""),
                x["party_name"] or "",
                x["warehouse_name"] or "",
                f"{x['brief']} 等 {x['lines']} 种" if (x["lines"] or 0) > 3 else (x["brief"] or ""),
                ZERO if x["qty"] is None else x["qty"],
                x["doc_points"],
                x["actual_points"],
                x["paid_points"],
                x["discount_points"],
                x["waive_points"],
                x["maker_name"] or "",
                x["approver_name"] or "",
                STATES.get(x["status"], x["status"]),
                x["note"] or "",
            ]
            for x in rows
        ],
    )


@route(router, "GET", "/{ref}")
async def read(w: Work, ref: int):
    return await detail(w, ref)


@route(router, "POST", "/{ref}/act")
async def act(w: Work, ref: int, body: docs.Act):
    retail_core.exchange_access(w)
    if not await w.db.fetchval("SELECT 1 FROM exchange WHERE doc = $1", ref):
        raise Stop(404, "找不到这张兑换单")
    res = await retail_core.change_exchange(w, ref, body.do)
    out = await detail(w, ref)
    return out | ({"repeated": True} if res.get("repeated") else {})
