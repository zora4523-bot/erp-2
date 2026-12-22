"""审核、反审核、收付款、核销。库存、成本、往来和资金只在这里变动。

加锁顺序固定为：往来单位 → 单据 → 商品成本 → 仓库库存 → 收付款单 → 资金账户，同时开单也不会互相卡死。
动到某个客户的账，第一步就锁住这个客户：他的单、收款和核销一笔一笔排队处理，所以改“已结”和“已用”时不用再单独加锁。
锁用 FOR NO KEY UPDATE：新单据引用客户、商品时会轻轻锁住它们，用更重的锁会互相等。
"""
import datetime as dt
from collections import Counter, defaultdict
from decimal import Decimal

from .db import Work
from .report_scope import mine
from .tracking import CONVERSIONS
from .rules import CASHES, DOCS, TURNS, ZERO, Pool, Stop, cents, spread


def show(x: Decimal) -> str:
    """数量，去掉没用的 0。"""
    s = format(x, "f")
    return (s.rstrip("0").rstrip(".") or "0") if "." in s else s


def yuan(x: Decimal) -> str:
    """金额，两位小数。"""
    return f"{x:,.2f}"


def check_day(w: Work, day: dt.date, what: str = "这一天"):
    lock = w.settings.get("lock_date")
    if lock and day <= dt.date.fromisoformat(lock):
        raise Stop(409, f"{lock} 及以前已经结账，{what}的单不能再改")



def number_stem(rule, day, party=None):
    stamp = {"day": "%Y%m%d", "short": "%y%m%d", "month": "%Y%m", "year": "%Y", "none": ""}[rule["stamp"]]
    client = f"-{party}" if rule.get("by_customer") and party else ""
    return rule["prefix"] + day.strftime(stamp) + client


def format_no(rule, day, n, party=None):
    return f"{number_stem(rule, day, party)}-{n:0{rule['digits']}d}"


async def next_no(w: Work, name: str, prefix: str, day: dt.date, party=None) -> str:
    rule = w.settings.get("numbers", {}).get(name) or {
        "prefix": prefix,
        "stamp": "short",
        "reset": True,
        "digits": 3,
    }
    # 同一张表内按实际显示的前段续号。变更前缀归属、零售规则、位数或重排方式都不能重用旧号。
    stem = number_stem(rule, day, party)
    group = "doc" if name.removesuffix("_retail") in DOCS else "cash" if name in CASHES else "voucher"
    key = f"code:{group}:{stem}"
    bump = """INSERT INTO counter VALUES ($1,$2,DATE '1900-01-01',$3)
        ON CONFLICT (company,name,day) DO UPDATE SET n=greatest(counter.n + 1, excluded.n) RETURNING n"""
    floor = 1
    if not rule["reset"] and rule["stamp"] != "none":
        series = f"sequence:{name}:" + (str(party) if rule.get("by_customer") else "")
        floor = await w.db.fetchval(bump, w.company, series, 1)
    n = await w.db.fetchval(bump, w.company, key, floor)
    if n > floor and not rule["reset"] and rule["stamp"] != "none":
        await w.db.execute("UPDATE counter SET n=$3 WHERE company=$1 AND name=$2 AND day=DATE '1900-01-01'", w.company, series, n)
    return f"{stem}-{n:0{rule['digits']}d}"


# ---------- 流水 ----------

async def move_party(w: Work, party: int, amount: Decimal, kind: str, day: dt.date, *, doc=None, cash=None, undo=False):
    """停用的客户、账户、商品又有了余额或库存时自动恢复使用，免得这笔钱或货从列表里消失。"""
    if not amount:
        return None
    after = await w.db.fetchval("UPDATE party SET balance = balance + $2, active = active OR balance + $2 <> 0 WHERE id = $1 RETURNING balance", party, amount)
    if after is None:
        raise Stop(404, "找不到往来单位")
    await w.db.execute("INSERT INTO party_move(company, date, party, kind, amount, after, doc, cash, undo) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
                       w.company, day, party, kind, amount, after, doc, cash, undo)
    return after


async def lock_party(w: Work, *refs: int | None) -> dict:
    """碰往来单位的账之前先调用它。"""
    return {r["id"]: r["kind"] for r in await w.db.fetch("SELECT id, kind FROM party WHERE id = ANY($1) ORDER BY id FOR NO KEY UPDATE", [x for x in refs if x])}


async def move_fund(w: Work, fund: int, amount: Decimal, kind: str, day: dt.date, *, cash=None, note="", undo=False):
    after = await w.db.fetchval(
        """UPDATE fund SET balance = balance+$2, active = active OR balance+$2<>0
        WHERE id=$1 AND ($3 OR (active AND (opening_date IS NULL OR opening_date<=$4))) RETURNING balance""",
        fund,
        amount,
        undo,
        day,
    )
    if after is None:
        raise Stop(409, "账户不存在、已停用或业务日期早于开账日期")
    await w.db.execute(
        """INSERT INTO fund_move(company,date,fund,kind,amount,after,cash,note,undo,maker)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
        w.company,
        day,
        fund,
        kind,
        amount,
        after,
        cash,
        note,
        undo,
        w.account,
    )


async def amend_opening(w, ref, old, day, value):
    """只允许尚无业务的账户更正期初。按原日冲回再记新值，不回写历史流水。"""
    w.need("cash.edit")
    if w.scopes or w.own or w.warehouses is not None:
        raise Stop(403, "修改期初需要完整的业务范围")
    if old["balance"] or not w.settings["auto_approve"]:
        w.need("cash.approve")
    if await w.db.fetchval("SELECT 1 FROM fund_move WHERE fund=$1 AND kind<>'opening' LIMIT 1", ref):
        raise Stop(409, "已有业务流水，请使用余额调整")
    if day > w.today:
        raise Stop(422, "开账日期不能是将来")
    check_day(w, day)
    if old["balance"]:
        # 升级前账户没有 opening_date。仍按原始流水日冲销，不用新日期替代已结账期间。
        original = old["opening_date"] or await w.db.fetchval(
            "SELECT date FROM fund_move WHERE fund=$1 AND kind='opening' AND NOT undo ORDER BY id DESC LIMIT 1", ref)
        if not original:
            raise Stop(409, "没有找到原期初流水，请核对账户")
        check_day(w, original)
        await move_fund(w, ref, -old["balance"], "opening", original, note="冲回原期初", undo=True)
    await w.db.execute("UPDATE fund SET opening_date=$2 WHERE id=$1", ref, day)
    if value:
        await move_fund(w, ref, value, "opening", day, note="更正期初")
    await w.log("更正账户期初", old["name"], f"{day}　{yuan(old['balance'])} → {yuan(value)}")


async def lock_pools(w: Work, products: set[int]) -> dict[int, Pool]:
    rows = await w.db.fetch("SELECT product, qty, value, last FROM product_cost WHERE product = ANY($1) ORDER BY product FOR NO KEY UPDATE", sorted(products))
    return {r["product"]: Pool(r["qty"], r["value"], r["last"], w.price_digits) for r in rows}


async def move_stock(w: Work, doc, moves: list[tuple[int, int, Decimal, Decimal]], pools: dict[int, Pool], secondary, *, undo=False):
    """moves 每项是（商品, 仓库, 数量, 成本），出库为负。pools 里的成本已经算好，这里一并写回。反审核时先把当初的成本调整退掉。"""
    if undo:
        for r in await w.db.fetch("""SELECT product, sum(cost) AS cost FROM stock_move WHERE doc = $1 AND kind = 'fix' AND NOT undo
            AND id > coalesce((SELECT max(id) FROM stock_move WHERE doc = $1 AND undo), 0) GROUP BY product""", doc["id"]):
            p = pools[r["product"]]
            p.value, p.off = p.value - r["cost"], p.off - r["cost"]
    guide = {}
    if any(p.qty > 0 > p.value for p in pools.values()):
        guide = {r["id"]: r["buy_price"] for r in await w.db.fetch("SELECT id, buy_price FROM product WHERE id = ANY($1)", list(pools))}
    fixes = [(i, p.settle(guide.get(i) or p.last)) for i, p in sorted(pools.items())]
    keys = sorted({(wh, p) for p, wh, _, _ in moves})
    whs, prods = [k[0] for k in keys], [k[1] for k in keys]
    await w.db.execute("INSERT INTO stock(company, warehouse, product) SELECT $1, * FROM unnest($2::bigint[], $3::bigint[]) ON CONFLICT DO NOTHING", w.company, whs, prods)
    rows = await w.db.fetch("""SELECT s.warehouse, s.product, s.qty FROM stock s JOIN unnest($1::bigint[], $2::bigint[]) k(w, p) ON s.warehouse = k.w AND s.product = k.p
        ORDER BY s.warehouse, s.product FOR NO KEY UPDATE OF s""", whs, prods)
    have = {(r["warehouse"], r["product"]): r["qty"] for r in rows}
    start, lines = dict(have), []
    for product, wh, qty, cost in moves:
        have[wh, product] += qty
        lines.append((product, wh, qty, cost, have[wh, product]))
    if not w.settings["allow_negative"] or doc["type"] in CONVERSIONS:
        short = [k for k in keys if have[k] < 0 and have[k] < start[k]]
        if short:
            if not all(w.can_query_stock(wh) for wh, _ in short):
                raise Stop(409, "库存不够，请核对出库数量", code="short", products=[k[1] for k in short])
            names = {r["id"]: r["name"] for r in await w.db.fetch("SELECT id, name FROM product WHERE id = ANY($1)", [k[1] for k in short])}
            stores = {r["id"]: r["name"] for r in await w.db.fetch("SELECT id, name FROM warehouse WHERE id = ANY($1)", [k[0] for k in short])}
            tips = [f"{names[p]} 在{stores[wh]}只有 {show(start[wh, p])}，要出 {show(start[wh, p] - have[wh, p])}" for wh, p in short[:5]]
            raise Stop(409, "库存不够：" + "；".join(tips), code="short", products=[k[1] for k in short])
    # 同一仓同一商品可能拆成多行。所有行汇合后再校验非批次商品的副数量，含调拨和撤销。
    for key, left in secondary.items():
        if key in have and not have[key] and left:
            if not w.can_query_stock(key[0]):
                raise Stop(409, "请核对出库的主、副数量")
            raise Stop(409, f"该仓库存将清零，仍有副数量 {show(left)}，请同时扣完")
    await w.db.execute("UPDATE stock s SET qty = k.q FROM unnest($1::bigint[], $2::bigint[], $3::numeric[]) k(w, p, q) WHERE s.warehouse = k.w AND s.product = k.p",
                       whs, prods, [have[k] for k in keys])
    if back := [k for k in keys if have[k]]:
        await w.db.execute("UPDATE product SET active = true WHERE id = ANY($1) AND NOT active", [p for _, p in back])
        await w.db.execute("UPDATE warehouse SET active = true WHERE id = ANY($1) AND NOT active", [wh for wh, _ in back])
    ids = sorted(pools)
    await w.db.execute("UPDATE product_cost c SET qty = k.q, value = k.v, last = k.l FROM unnest($1::bigint[], $2::numeric[], $3::numeric[], $4::numeric[]) k(p, q, v, l) WHERE c.product = k.p",
                       ids, [pools[i].qty for i in ids], [pools[i].value for i in ids], [pools[i].last for i in ids])
    add = "INSERT INTO stock_move(company, date, kind, product, warehouse, qty, cost, after, doc, undo) SELECT $1, $2, $3, p, wh, q, c, a, $4, $5 FROM unnest($6::bigint[], $7::bigint[], $8::numeric[], $9::numeric[], $10::numeric[]) WITH ORDINALITY k(p, wh, q, c, a, o) ORDER BY o"
    if lines:
        await w.db.execute(add, w.company, doc["date"], doc["type"], doc["id"], undo, *[list(c) for c in zip(*lines)])
    fixes = [(i, d) for i, d in fixes if d]
    if fixes:      # 成本尾差单独记一笔，账面金额永远等于流水合计
        await w.db.execute(add, w.company, doc["date"], "fix", doc["id"], undo, [i for i, _ in fixes], [None] * len(fixes), [ZERO] * len(fixes), [d for _, d in fixes], [ZERO] * len(fixes))


# ---------- 货单 ----------

async def lock_doc(w: Work, ref: int, party: int | None = None):
    """锁住一张单和它的往来单位。改草稿时 party 传准备换成的那个，一起锁。"""
    was = await w.db.fetchval("SELECT party FROM doc WHERE id = $1", ref)
    await lock_party(w, was, party)
    d = await w.db.fetchrow("SELECT * FROM doc WHERE id = $1 FOR NO KEY UPDATE", ref)
    if d is None:
        raise Stop(404, "找不到这张单")
    if d["party"] != was:
        raise Stop(409, "这张单刚被别人改过，请刷新后再改", code="stale")
    w.in_warehouse(d["warehouse"])
    if w.warehouses is not None:
        for row in await w.db.fetch("SELECT DISTINCT warehouse FROM doc_line WHERE doc=$1", ref):
            w.in_warehouse(row["warehouse"])
    return d


async def remaining_source(w: Work, ref: int, rows: dict[int, dict]):
    """只对分次转出的行查一次后续单。按已审核的实际值扣减，允许中间任一笔反审核。"""
    used = {n: ZERO for n, row in rows.items() if row["done"]}
    if not used:
        return
    batches, weights = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    serials = defaultdict(set)
    for x in await w.db.fetch(
        """SELECT l.src_line,l.base,l.secondary,l.cost,l.points,l.net,l.tax,l.batches,l.tracking->'serials' AS serials
            FROM doc_line l JOIN doc d ON d.id=l.doc WHERE d.src=$1 AND d.status='done' AND l.src_line=ANY($2)""",
        ref,
        list(used),
    ):
        n = x["src_line"]
        r = rows[n]
        used[n] += x["base"]
        r["secondary"] -= x["secondary"]
        for field in ("cost", "net", "tax"):
            if field in r:
                r[field] -= x[field]
        if "points" in r:
            r["points"] += x["points"]  # 退货积分本身为负
        for part in x["batches"]:
            batches[n, part["batch"]] += Decimal(part["qty"])
            weights[n, part["batch"]] += Decimal(part.get("secondary", 0))
        serials[n].update(x["serials"] or [])
    for n, base in used.items():
        r = rows[n]
        if r["done"] != base:
            raise Stop(409, "部分后续单据不可见或已变更，请刷新或联系有完整权限的人员处理")
        r["base"] -= base
        r["done"] = ZERO
        r["secondary"] = max(ZERO, r["secondary"])
        r["serials"] = [code for code in r.get("serials", []) if code not in serials[n]]
        r["batches"] = [
            p | {"qty": show(left), "secondary": show(Decimal(p.get("secondary", 0)) - weights[n, p["batch"]])}
            for p in r["batches"]
            if (left := Decimal(p["qty"]) - batches[n, p["batch"]]) > 0
        ]


async def check_source_range(w: Work, ref: int, warehouse: int, *, undo=False):
    # 后续单头可能因账户、人员等过滤而不可见。直接存草稿及在范围收紧后审核都要重查，
    # 否则剩余优惠会漏扣其他人的部分。只有正向带入需要核对，撤销仍按已入账数回退。
    if not undo and (w.scopes or w.warehouses is not None) and await w.db.fetchval(
        """SELECT EXISTS (
            SELECT 1 FROM doc_line l LEFT JOIN (
                SELECT x.src_line,sum(x.base) AS used
                FROM doc d JOIN doc_line x ON x.doc=d.id
                WHERE d.src=$1 AND d.status='done' AND x.src_line IS NOT NULL
                GROUP BY x.src_line
            ) c ON c.src_line=l.n
            WHERE l.doc=$1 AND l.done>0 AND l.done<>coalesce(c.used,0)
        )""", ref
    ):
        raise Stop(409, "部分后续单据不可见或已变更，请刷新或联系有完整权限的人员处理")
    # 带入、审核和撤销都要有原单全部仓库的权限，包括不同于单头的行仓库。
    if w.warehouses is None:
        return
    w.in_warehouse(warehouse)
    if await w.db.fetchval("SELECT 1 FROM doc_line WHERE doc=$1 AND warehouse<>ALL($2::bigint[]) LIMIT 1", ref, w.warehouses):
        raise Stop(403, "原单有仓库不在你的范围内")


async def use_source(w: Work, d, lines, sign: int) -> dict[int, dict]:
    """订单转销售、销售转退货：在原单的行上累计已经处理了多少，不能超。返回剩余的可退成本、积分和批次。"""
    src = await w.db.fetchrow("SELECT id, no, type, status, closed, party, warehouse, maker, prepared_by, salesman FROM doc WHERE id = $1 FOR NO KEY UPDATE", d["src"])
    if src is None or d["type"] not in TURNS.get(src["type"], ()):
        raise Stop(409, "原单和这张单对不上")
    w.need(DOCS[src["type"]].module + ".view")
    if not mine(w, src):
        raise Stop(403, "原单不是你经手的")
    await check_source_range(w, d["src"], src["warehouse"], undo=sign < 0)
    if sign > 0:
        if src["status"] != "done":
            raise Stop(409, f"原单 {src['no']} 还没审核")
        if src["closed"]:
            raise Stop(409, f"原单 {src['no']} 已终止")
        if src["party"] != d["party"]:
            raise Stop(409, "往来单位和原单不一致")
    want: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for x in lines:
        if x["src_line"] is not None:
            want[x["src_line"]] += x["base"]
    if not want:
        return {}
    rows = {r["n"]: dict(r) for r in await w.db.fetch("SELECT n, product, name, base, done, cost, batches, expense, points, secondary FROM doc_line WHERE doc = $1 AND n = ANY($2)", src["id"], list(want))}
    for x in lines:
        if x["src_line"] is not None and (x["src_line"] not in rows or rows[x["src_line"]]["product"] != x["product"]):
            raise Stop(409, f"原单 {src['no']} 里没有这一行：{x['name']}")
    for n, qty in want.items():
        r = rows[n]
        if sign > 0 and r["done"] + qty > r["base"]:
            raise Stop(409, f"{r['name']} 在原单 {src['no']} 里只剩 {show(r['base'] - r['done'])}，这次填了 {show(qty)}")
    if sign > 0 and d["type"].endswith("_return"):
        await remaining_source(w, src["id"], rows)
        weights = defaultdict(lambda: ZERO)
        for x in lines:
            weights[x["src_line"]] += x["secondary"]
        for n, r in rows.items():
            if weights[n] > r["secondary"] or (want[n] == r["base"] and weights[n] != r["secondary"]):
                raise Stop(409, f"{r['name']} 剩余副数量 {show(r['secondary'])}，全部退货请一同退完")
    await w.db.execute("UPDATE doc_line l SET done = l.done + k.q FROM unnest($2::int[], $3::numeric[]) k(n, q) WHERE l.doc = $1 AND l.n = k.n",
                       src["id"], list(want), [q * sign for q in want.values()])
    return rows


async def approve(w: Work, ref: int, *, retail_refunds=None):
    d = await lock_doc(w, ref)
    if d["status"] == "done":
        return d
    if d["status"] == "void":
        raise Stop(409, "这张单已作废")
    check_day(w, d["date"])
    k = DOCS[d["type"]]
    lines = [dict(x) for x in await w.db.fetch("SELECT * FROM doc_line WHERE doc = $1 ORDER BY n", ref)]
    if not lines and d["type"] != "debt":
        raise Stop(409, "单据里没有商品")
    if d["paid"] and k.pays and d["paid_fund"] is None:
        # 旧草稿未记实际收付账户。审核时选定，在按编号锁定支出和收付账户之前一起写回。
        fund = await w.db.fetchval("SELECT id FROM fund WHERE active ORDER BY is_default DESC,id LIMIT 1")
        if fund is None:
            raise Stop(409, "没有可用的资金账户")
        d = await w.db.fetchrow(
            "UPDATE doc SET paid_fund=$2,accounts=array_append(array_remove(accounts,$2),$2) WHERE id=$1 RETURNING *",
            ref, fund)
    if (d["redeem"] or d["deposit"] is not None) and d["paid"] + d["redeem"] + (d["deposit"] or ZERO) > d["total"]:
        raise Stop(409, "收付款、储值与定金抵扣合计不能超过单据金额")
    # 入库、行仓库、调拨两端均复查。停用与审核并发时，仓库状态保持到库存入账。
    warehouses = {d["warehouse"], d["to_warehouse"], *(x["warehouse"] for x in lines)} - {None}
    if d["type"] == "transfer":
        w.allowed("transfer", *warehouses)
    if warehouses:
        active = await w.db.fetch("SELECT id FROM warehouse WHERE active AND id=ANY($1) ORDER BY id FOR SHARE", list(warehouses))
        if len(active) != len(warehouses):
            raise Stop(409, "单据中的仓库已停用或不在当前范围，请更换后再审核")
    origin = await use_source(w, d, lines, 1) if d["src"] and d["type"] in SOURCE_TYPES else {}
    for x, net in zip(lines, spread(d["total"] - d["goods"], [x["amount"] or ZERO for x in lines])):
        x["net"] = x["amount"] + net
    if retail_refunds is not None:
        if d["type"] != "sale_return" or len(retail_refunds) != len(lines) or sum(retail_refunds) != d["total"]:
            raise Stop(409, "退款与原单分摊金额不符")
        for x, value in zip(lines, retail_refunds):
            x["net"] = value
    points = await membership(w, d, lines, origin)
    total_cost = ZERO
    if k.stock or d["type"] in ("transfer", "count", *CONVERSIONS):
        total_cost = await _stock(w, d, k, lines, origin)
    await w.db.execute(
        "UPDATE doc_line l SET net = k.net, cost = k.cost, book = k.book, points=k.points, batches = k.parts->'rows', tracking=k.parts->'tracking' FROM unnest($2::int[], $3::numeric[], $4::numeric[], $5::numeric[], $6::jsonb[], $7::numeric[]) k(n, net, cost, book, parts, points) WHERE l.doc = $1 AND l.n = k.n",
        ref,
        *[[x[c] for x in lines] for c in ("n", "net", "cost", "book")],
        [{"rows": x["batches"], "tracking": x["tracking"]} for x in lines],
        [x["points"] for x in lines],
    )
    if k.owe:
        after = await move_party(w, d["party"], d["total"] * k.owe, d["type"], d["date"], doc=ref)
        if d["type"] == "sale" and after is not None:
            await check_credit(w, d["party"], after - d["paid"] - d["redeem"])
    await w.db.execute(
        "UPDATE doc SET status = 'done', cost = $2, approver = $3, points=$4, approved_at = now(), version = version + 1 WHERE id = $1",
        ref,
        total_cost,
        w.account,
        points,
    )
    if d["redeem"]:
        await post_cash(
            w,
            type="redeem",
            key=f"{d['key']}#{d['version']}-balance",
            day=d["date"],
            party=d["party"],
            funds=[],
            amount=d["redeem"],
            allocs=[(ref, d["redeem"])],
            doc=ref,
        )
    if d["expenses"]:
        await w.db.fetch(
            "SELECT id FROM fund WHERE id=ANY($1) OR id=$2 OR ($2 IS NULL AND is_default) ORDER BY id FOR NO KEY UPDATE",
            d["accounts"],
            d["paid_fund"],
        )
        await expense_cash(w, d)
    if k.owe < 0 and d["src"]:
        await offset(w, d)
    if d["paid"] and k.pays:
        await _pay_now(w, d, k)
    if k.owe > 0 and d["paid"] + d["redeem"] < d["total"]:
        await use_prepaid(w, d)
    hidden = (
        k.module == "buy" or d["type"] == "debt" and await w.db.fetchval("SELECT kind FROM party WHERE id = $1", d["party"]) == "supplier"
    )
    await w.log("审核" + k.name, d["no"], f"合计 {yuan(d['total'])}" if k.owe else "", hidden)
    return d


SOURCE_TYPES = {to for all_to in TURNS.values() for to in all_to}


async def check_credit(w: Work, party: int, owed: Decimal):
    p = await w.db.fetchrow("SELECT name, credit_limit FROM party WHERE id = $1", party)
    if p["credit_limit"] is not None and owed > p["credit_limit"] and not w.can("credit.over"):
        if w.partial_ledger:
            raise Stop(409, "本次开单将超过客户欠款额度，请联系财务核实", code="credit")
        raise Stop(409, f"{p['name']} 欠款会到 {yuan(owed)}，超过额度 {yuan(p['credit_limit'])}", code="credit")


async def book_then(w: Work, warehouse: int, lines: list[dict]):
    """清点时的账面。主、副数量分别按实物流转还原，忽略别的盘点产生的调整。"""
    amounts = await w.db.fetch(
        """SELECT k.n,
        CASE WHEN k.b='' THEN
           coalesce((SELECT qty FROM stock WHERE warehouse=$1 AND product=k.p),0)
           - coalesce((SELECT sum(qty) FROM stock_move WHERE warehouse=$1 AND product=k.p AND at>k.t AND kind<>'count'),0)
        ELSE coalesce(s.qty,0)-coalesce(m.qty,0) END AS book,
        coalesce(s.secondary,0)-coalesce(m.secondary,0) AS secondary
        FROM unnest($2::int[],$3::bigint[],$4::text[],$5::timestamptz[],$6::bool[]) k(n,p,b,t,tracked)
        LEFT JOIN trace_stock s ON k.tracked AND (s.product,s.warehouse,s.batch)=(k.p,$1,k.b)
        LEFT JOIN LATERAL (SELECT sum(qty) qty,sum(secondary) secondary FROM trace_move
                WHERE k.tracked AND product=k.p AND warehouse=$1 AND batch=k.b AND at>k.t AND kind<>'count') m ON true""",
        warehouse,
        [x["n"] for x in lines],
        [x["product"] for x in lines],
        [x["tracking"].get("batch", "") for x in lines],
        [x["counted_at"] for x in lines],
        [bool(x["tracking"]) for x in lines],
    )
    by_number = {x["n"]: x for x in lines}
    for n, book, secondary in amounts:
        x = by_number[n]
        x["book"] = book
        if x["tracking"].get("dual"):
            x["tracking"]["secondary_book"] = show(secondary)


async def _stock(w: Work, d, k, lines, origin) -> Decimal:
    pools = await lock_pools(w, {x["product"] for x in lines})
    # 拿到成本池的锁后再核对一次，防止商品改了追溯方式，旧草稿仍能入账。
    modes = {
        r["id"]: r
        for r in await w.db.fetch("SELECT id,active,batched,serialized,secondary_unit FROM product WHERE id=ANY($1)", list(pools))
    }
    for x in lines:
        p, info = modes[x["product"]], x["tracking"]
        if not p["active"]:
            raise Stop(409, "单据中的商品已停用，请核对后再审核")
        if (p["batched"], p["serialized"], bool(p["secondary_unit"])) != tuple(
            info.get(k, False) for k in ("batched", "serialized", "dual")
        ):
            raise Stop(409, "商品追溯方式已变，请重新填写批次、串码和副数量")
    moves, total = [], ZERO
    if d["type"] == "count":
        await book_then(w, d["warehouse"], lines)
    secondary = await _trace(w, d, lines, origin)
    if d["type"] in CONVERSIONS:
        return await _convert(w, d, lines, pools, secondary)
    for x in lines:
        wh = x["warehouse"] or d["warehouse"]
        pool, p, qty = pools[x["product"]], x["product"], x["base"]
        if d["type"] == "purchase":
            x["cost"] = x["net"] + x["expense"]
            pool.put(qty, x["cost"], price=x["net"] > 0)
            moves.append((p, wh, qty, x["cost"]))
        elif d["type"] == "purchase_return":
            x["cost"] = x["net"]
            if o := origin.get(x["src_line"]):
                x["cost"] = split_original(o, "cost", o["done"], qty)
                o["done"] += qty
            pool.remove(qty, x["cost"])
            moves.append((p, wh, -qty, -x["cost"]))
        elif d["type"] == "sale_return":
            if o := origin.get(x["src_line"]):  # 有原单就按当时的成本退回来，分几次退加起来也一分不差
                was, o["done"] = o["done"], o["done"] + qty
                # 销售时花掉的运费不随退货变成存货。
                x["cost"] = split_original({"cost": o["cost"] - o["expense"], "base": o["base"]}, "cost", was, qty)
            else:
                x["cost"] = cents(pool.unit() * qty)
            pool.put(qty, x["cost"])
            moves.append((p, wh, qty, x["cost"]))
        elif d["type"] == "stock_in":
            x["cost"] = x["amount"]
            pool.put(qty, x["cost"], price=x["amount"] > 0)
            moves.append((p, wh, qty, x["cost"]))
        elif d["type"] in ("sale", "stock_out"):
            inventory = pool.take(qty)
            x["cost"] = inventory + x["expense"]
            moves.append((p, wh, -qty, -inventory))
        elif d["type"] == "transfer":  # 全公司一个成本，调拨只换地方
            x["cost"] = cents(pool.unit() * qty)
            moves += [(p, wh, -qty, -x["cost"]), (p, d["to_warehouse"], qty, x["cost"])]
        elif d["type"] == "count":
            diff = qty - x["book"]
            if diff > 0:
                x["cost"] = cents(pool.unit() * diff)
                pool.put(diff, x["cost"])
            elif diff < 0:
                x["cost"] = -pool.take(-diff)
            if diff:
                moves.append((p, wh, diff, x["cost"]))
        total += x["cost"]
    await move_stock(w, d, moves, pools, secondary)
    return total


async def _convert(w, d, lines, pools, secondary):
    outputs = [x for x in lines if x["output"]]
    moves, amount = [], ZERO
    for x in lines:
        if not x["output"]:
            x["cost"] = pools[x["product"]].take(x["base"])
            amount += x["cost"]
            moves.append((x["product"], x["warehouse"], -x["base"], -x["cost"]))
    for x, part in zip(outputs, spread(amount, [x["weight"] for x in outputs])):
        x["cost"] = part
        pools[x["product"]].put(x["base"], part)
        moves.append((x["product"], x["warehouse"], x["base"], part))
    await move_stock(w, d, moves, pools, secondary)
    return amount


async def unapprove(w: Work, ref: int):
    d = await lock_doc(w, ref)
    if d["status"] == "draft":  # 网络断了重试，上一次已经办好
        return d
    if d["type"] == "transfer":
        # 反向调拨要能从调入仓扣货。查询同时复核两端当前门店并锁定至事务结束。
        ends = [d["warehouse"], d["to_warehouse"]]
        w.in_warehouse(*ends)
        w.allowed("transfer", *ends)
        if len(await w.db.fetch("SELECT id FROM warehouse WHERE id=ANY($1) ORDER BY id FOR SHARE", ends)) != 2:
            raise Stop(403, "调拨仓库不在你的范围内")
    if d["status"] == "void":
        raise Stop(409, "这张单已作废")
    check_day(w, d["date"])
    k = DOCS[d["type"]]
    child = await w.db.fetchrow("SELECT type, no, maker, prepared_by, salesman FROM doc WHERE src = $1 AND status = 'done' AND id <> $1 LIMIT 1", ref)
    if child:
        if not mine(w, child) or not w.can(DOCS[child["type"]].module + ".view"):
            raise Stop(409, "已有后续业务，请由有权限的人先处理")
        raise Stop(409, f"已经有后续的{DOCS[child['type']].name} {child['no']}，要先处理它")
    if d["type"] in ("sale", "purchase"):
        from .invoices import ensure_doc_not_invoiced
        await ensure_doc_not_invoiced(w, ref)
    lines = [dict(x) for x in await w.db.fetch("SELECT * FROM doc_line WHERE doc = $1 ORDER BY n", ref)]
    if any(x["done"] for x in lines):
        raise Stop(409, "已有后续业务，请由有权限的人先处理")
    if d["expense"]:
        w.need_cost()
        w.need("cash.edit")
    # 定金和支出不一定有核销记录。核对审核人的可见范围，避免漏冲挂在原单下的款项。
    if "employees" in w.scopes and (d["paid"] or d["expense"] or d["redeem"]) and d["approver"] != w.account:
        w.allowed("employees", d["approver"])
    linked = await w.db.fetch("SELECT id,type,accounts FROM cash WHERE doc=$1 AND status='done' ORDER BY id", ref)
    if d["paid"] or d["redeem"] or d["expense"]:
        expected = Counter(d["type"] + "_fee" for _ in d["expenses"])
        if d["paid"] and k.pays:
            expected[k.pays] += 1
        if d["redeem"]:
            expected["redeem"] += 1
        if expected - Counter(r["type"] for r in linked):
            raise Stop(403, "单据关联款项超出授权范围，不能反审核")
    if (w.scopes or w.warehouses is not None) and await w.db.fetchval(
        """SELECT 1 FROM alloc a LEFT JOIN cash c ON a.cash=c.id
        WHERE a.doc=$1 AND c.id IS NULL LIMIT 1""",
        ref,
    ):
        raise Stop(403, "已结款项超出授权范围")
    if d["src"] and d["type"] in SOURCE_TYPES:
        await use_source(w, d, lines, -1)
    if k.stock or d["type"] in ("transfer", "count", *CONVERSIONS):
        pools, moves = await lock_pools(w, {x["product"] for x in lines}), []
        secondary = await _trace(w, d, lines, {}, undo=True)
        for x in lines:
            pool, p, qty, cost = pools[x["product"]], x["product"], x["base"], x["cost"]
            if d["type"] == "sale":
                cost -= x["expense"]
            if d["type"] == "transfer":
                moves += [(p, d["to_warehouse"], -qty, -cost), (p, d["warehouse"], qty, cost)]
                continue
            if d["type"] == "count":
                change = qty - x["book"]
            else:
                direction = (1 if x["output"] else -1) if d["type"] in CONVERSIONS else k.stock
                change = qty * direction
                cost *= direction
            if not change:
                continue
            pool.remove(change, cost)
            moves.append((p, x["warehouse"] or d["warehouse"], -change, -cost))
        if d["type"] in ("purchase", "stock_in"):  # 最近进价退回到上一次进货的价，没进过货就用资料里的进价
            for r in await w.db.fetch(
                """SELECT p.id, coalesce((SELECT round(m.cost / m.qty, $3) FROM stock_move m
                WHERE m.product = p.id AND m.kind IN ('purchase', 'stock_in') AND NOT m.undo AND m.cost > 0 AND m.doc <> $2
                AND NOT EXISTS(SELECT FROM stock_move u WHERE u.doc=m.doc AND u.undo AND u.id>m.id)
                ORDER BY m.at DESC, m.id DESC LIMIT 1), p.buy_price) AS last FROM product p WHERE p.id = ANY($1)""",
                list(pools),
                ref,
                max(6, w.price_digits),
            ):
                pools[r["id"]].last = r["last"]
        await move_stock(w, d, moves, pools, secondary, undo=True)
    if k.owe:
        await free_doc(w, ref, k.owe)
    # 多笔支出与随单款按实际过账账户统一加锁，系统默认账户可能已变更。
    if len(linked) > 1:
        accounts = sorted({i for c in linked for i in c["accounts"]})
        await w.db.fetch("SELECT id FROM fund WHERE id=ANY($1) ORDER BY id FOR NO KEY UPDATE", accounts)
    for c in linked:
        await void_cash(w, c["id"], by_doc=True)
    if k.owe:
        await move_party(w, d["party"], -d["total"] * k.owe, d["type"], d["date"], doc=ref, undo=True)
    await change_wallet(w, d["party"], d["date"], d["redeem"], -d["points"], doc=ref, undo=True)
    await w.db.execute("UPDATE doc_line SET net = 0, cost = 0, points=0, batches = '[]' WHERE doc = $1", ref)
    await w.db.execute(
        "UPDATE doc SET status = 'draft', cost = 0, points=0, approver = NULL, approved_at = NULL, version = version + 1 WHERE id = $1",
        ref,
    )
    await w.log("反审核" + k.name, d["no"])
    return d


async def void_doc(w: Work, ref: int):
    d = await lock_doc(w, ref)
    if d["status"] == "void":
        return d
    if d["status"] == "done":
        await unapprove(w, ref)
    await w.db.execute("UPDATE doc SET status = 'void', version = version + 1 WHERE id = $1", ref)
    await w.log("作废" + DOCS[d["type"]].name, d["no"])
    return d


# ---------- 钱 ----------

async def _pay_now(w: Work, d, k):
    """开单时当场收付的钱，自动生成一张收付款单并核销到这张单上。"""
    fund = await w.db.fetchval("SELECT id FROM fund WHERE active AND ($1::bigint IS NULL OR id = $1) ORDER BY is_default DESC, id LIMIT 1", d["paid_fund"])
    if fund is None:
        raise Stop(409, "这张单选的资金账户已停用，请换一个" if d["paid_fund"] else "还没有资金账户，先去新建一个")
    part = min(d["paid"], d["total"]) if k.owe else ZERO        # 订单上收的是定金，先留作预收
    return await post_cash(w, type=k.pays, key=f"{d['key']}#{d['version']}", day=d["date"], party=d["party"], funds=[(fund, d["paid"])],
                           allocs=[(d["id"], part)] if part else [], doc=d["id"])


SPARE = [t for t, k in CASHES.items() if k.owe < 0]       # 用不完会留作预收或预付的几种钱


async def spare_of(w: Work, party: int) -> Decimal:
    """还有多少预收（预付）能用：没用完的收款，减去已经退给他的。"""
    available = "greatest(coalesce(sum((amount+discount-used) * CASE WHEN type=ANY($2) THEN 1 ELSE -1 END),0),0)"
    if w.partial_ledger:
        available = f"least({available}, coalesce((SELECT available FROM prepaid_cap WHERE party=$1),0))"
    return await w.db.fetchval(f"SELECT {available} FROM cash WHERE party=$1 AND status='done'", party, SPARE)


async def deposit_of(w: Work, d) -> Decimal:
    """这张订单自己收（付）的定金，还有多少没用。"""
    return min(await w.db.fetchval("SELECT coalesce(sum(amount + discount - used), 0) FROM cash WHERE doc = $1 AND type = ANY($2) AND status = 'done'", d["id"], SPARE), await spare_of(w, d["party"]))


async def use_prepaid(w: Work, d):
    """以前多付的钱，自动抵到新单上：原订单的定金先用，然后先收到的先用。散客是很多人合用的，只认这张单自己的定金。"""
    spare = await spare_of(w, d["party"])
    due = d["total"] - d["paid"] - d["redeem"]
    need = min(due, spare)
    if d["deposit"] is not None:
        if d["deposit"] > need:
            raise Stop(409, "可用定金不足")
        need = d["deposit"]
    for c in await w.db.fetch(
        """SELECT id, type, used, amount + discount AS value FROM cash WHERE party = $1 AND type = ANY($2) AND status = 'done' AND used < amount + discount
        AND (doc = $3 OR ($4 AND NOT (SELECT walkin FROM party WHERE id = $1))) ORDER BY coalesce(doc = $3, false) DESC, id""",
        d["party"],
        SPARE,
        d["src"],
        d["deposit"] is None and w.settings.get("auto_prepaid", True),
    ):
        if need <= 0:
            break
        part = min(need, c["value"] - c["used"])
        await settle(w, c["id"], d["party"], c["value"], CASHES[c["type"]], [(d["id"], part)])
        need -= part
    if need > 0 and d["deposit"] is not None:
        raise Stop(409, "原订单可用定金不足")


async def offset(w: Work, d):
    """退货先抵原单还没收（付）的钱，多出来的才是该退给他的。记成一笔金额为 0 的核销，跟着退货单走。"""
    part = await w.db.fetchval("SELECT min(total - settled) FROM doc WHERE id IN ($1, $2)", d["id"], d["src"])
    if d["paid"] > d["total"] - part:
        raise Stop(409, "退货须先抵原单欠款，请刷新后核对本次退款")
    if part > 0:
        await post_cash(w, type="offset_in" if d["type"] == "sale_return" else "offset_out", key=f"{d['key']}#{d['version']}=", day=d["date"], party=d["party"], funds=[],
                        allocs=[(d["src"], part), (d["id"], part)], doc=d["id"])


async def free_doc(w: Work, ref: int, owe: int):
    """单据要退回草稿了：已经核销给它的钱还回去，留作预收或预付。"""
    if await w.db.fetchval("SELECT 1 FROM voucher_split WHERE doc=$1 LIMIT 1",ref):
        raise Stop(409,"这张单已有核销凭证，请先反审核核销单")
    for a in await w.db.fetch(
        """SELECT a.cash,a.amount,c.used,c.amount + c.discount AS value,c.type,
            (SELECT coalesce(sum(amount),0) FROM voucher_split s WHERE s.cash=a.cash) AS reserved
            FROM alloc a JOIN cash c ON c.id=a.cash WHERE a.doc=$1 AND c.doc IS DISTINCT FROM $1 ORDER BY a.cash""", ref):
        rest = a["used"] - a["amount"] * owe * -CASHES[a["type"]].owe
        # 退货抵减不能占用另一张核销凭证的份额，否则其后反审核会产生负的已用额。
        if a["reserved"] <= rest <= a["value"]:
            await w.db.execute("DELETE FROM alloc WHERE cash = $1 AND doc = $2", a["cash"], ref)
            await w.db.execute("UPDATE cash SET used = $2, allocation_version=allocation_version+1, last_manual=NULL WHERE id = $1", a["cash"], rest)
            await w.db.execute("UPDATE doc SET settled = settled - $2 WHERE id = $1", ref, a["amount"])
        else:           # 这笔钱是和退货单一起算的，拆开就不平了，整笔重来
            await release(w, a["cash"])


async def post_cash(w: Work, *, type: str, key: str, day: dt.date, funds: list[tuple[int, Decimal]], amount: Decimal | None = None, party=None, item=None, discount=ZERO,
                    allocs: list[tuple[int, Decimal]] = (), auto=False, doc=None, note="", hash="", voucher=None, newest=False, quick=False) -> int:
    """记一笔钱。funds 的金额都填正数，进出由单据种类决定；账户互转时第一项转出、第二项转入。期初预收预付不动账户，直接给 amount。"""
    k = CASHES[type]
    check_day(w, day)
    if amount is None:
        amount = funds[0][1] if type == "move" else sum((a for _, a in funds), ZERO)
    ref = await w.db.fetchval("SELECT business_id()")
    if k.party and (await lock_party(w, party)).get(party) != k.party:
        raise Stop(409, "往来单位不对")
    no = await next_no(w, type, k.prefix, day)
    await w.db.execute("""INSERT INTO cash(company, id, type, no, key, date, party, item, amount, discount, doc, note, maker, hash, accounts, voucher)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16)""", w.company, ref, type, no, key, day, party, item, amount, discount, doc, note, w.account, hash, [f for f, value in funds if value],voucher)
    if k.party:
        await settle(w, ref, party, amount + discount, k, allocs, auto or (quick and not allocs),newest,quick)
        await move_party(w, party, (amount + discount) * k.owe, type, day, cash=ref)
    signs = (-1, 1) if type == "move" else (k.flow,) * len(funds)
    for (fund, a), s in sorted(zip(funds, signs), key=lambda x: x[0][0]):
        if not a:
            continue
        await w.db.execute("INSERT INTO cash_fund VALUES ($1, $2, $3, $4)", w.company, ref, fund, a * s)
        await move_fund(w, fund, a * s, type, day, cash=ref, note=note)
    if not doc:
        await w.log("登记" + k.name, no, yuan(amount) + (f"，优惠 {yuan(discount)}" if discount else ""), k.party == "supplier")
    return ref


async def settle(w: Work, cash: int, party: int, value: Decimal, k, allocs, auto=False, newest=False, quick=False, *, manual_mark=None):
    """把一笔钱分到未结清的单上。欠款单占用这笔钱，退货单抵减，剩下的留作预收或预付。往来单位要先锁好。"""
    now = await w.db.fetchrow("SELECT used, status FROM cash WHERE id = $1", cash)
    if not now or now["status"] != "done":          # 等锁的时候别人刚作废了它
        raise Stop(409, "这张收付款单已作废")
    docs = await w.db.fetch("SELECT id, type, date, total - settled AS open FROM doc WHERE party = $1 AND status = 'done' AND total > settled AND ($2 OR id = ANY($3)) ORDER BY id", party, auto or quick, [i for i, _ in allocs])
    side = {d["id"]: DOCS[d["type"]].owe * -k.owe for d in docs}        # 1 是这笔钱要去结清的，-1 是反过来抵减的
    left = {d["id"]: d["open"] for d in docs}
    free = value - now["used"]
    if quick and free > sum((left[i]*side[i] for i in left),ZERO):
        raise Stop(409,"便捷收付款不能超过未结算金额")
    if auto:
        queue = sorted(docs, key=lambda d: (d["date"], d["id"]),reverse=newest)
        owed = sum((left[d["id"]] for d in queue if side[d["id"]] > 0), ZERO)
        back = sum((left[d["id"]] for d in queue if side[d["id"]] < 0), ZERO)
        use = min(free + back, owed)
        quota = {1: use, -1: max(ZERO, use - free)}
        allocs = []
        for d in queue:
            s = side[d["id"]]
            if s and (part := min(quota[s], left[d["id"]])) > 0:
                allocs.append((d["id"], part))
                quota[s] -= part
    used = ZERO
    for ref, amount in allocs:
        if amount <= 0:
            raise Stop(422, "核销金额要大于 0")
        if ref not in left or not side[ref]:
            raise Stop(409, "要核销的单不存在、没审核或已经结清")
        if amount > left[ref]:
            raise Stop(409, f"所选单据只剩 {yuan(left[ref])} 没结清")
        left[ref] -= amount
        used += amount * side[ref]
    if quick and used != free:
        raise Stop(409, "便捷收付款需全部分配，不留余款")
    if used < 0 or used > free:
        raise Stop(409, f"核销合计 {yuan(used)} 超过了这笔钱 {yuan(free)}" if used >= 0 else "只选了退货单，没有可抵减的欠款单")
    if allocs:
        await w.db.execute("INSERT INTO alloc(company, cash, payment_date, doc, amount) SELECT $1, $2, (SELECT date FROM cash WHERE id=$2), * FROM unnest($3::bigint[], $4::numeric[]) ON CONFLICT (company, edition, cash, doc) DO UPDATE SET amount = alloc.amount + excluded.amount",
                           w.company, cash, [i for i, _ in allocs], [a for _, a in allocs])
        await w.db.execute("UPDATE doc d SET settled = d.settled + k.a FROM unnest($1::bigint[], $2::numeric[]) k(i, a) WHERE d.id = k.i", [i for i, _ in allocs], [a for _, a in allocs])
        await w.db.execute(
            "UPDATE cash SET used=used+$2, allocation_version=allocation_version+1, last_manual=$3 WHERE id=$1",
            cash, used, manual_mark,
        )
    return len(allocs)


async def release(w: Work, cash: int):
    """取消这笔钱的全部核销，单据恢复成未结清。往来单位要先锁好。"""
    if await w.db.fetchval("SELECT 1 FROM voucher_split WHERE cash=$1 LIMIT 1", cash):
        raise Stop(409, "这笔款项已有核销凭证，请先反审核核销单")
    if (w.scopes or w.warehouses is not None) and await w.db.fetchval("SELECT 1 FROM alloc a LEFT JOIN doc d ON d.id=a.doc WHERE a.cash=$1 AND d.id IS NULL", cash):
        raise Stop(403, "部分已核销单据超出你的范围")
    rows = await w.db.fetch("DELETE FROM alloc WHERE cash = $1 RETURNING doc, amount", cash)
    if rows:
        await w.db.execute(
            "UPDATE doc d SET settled = d.settled - k.a FROM unnest($1::bigint[], $2::numeric[]) k(i, a) WHERE d.id = k.i",
            [r["doc"] for r in rows],
            [r["amount"] for r in rows],
        )
        await w.db.execute("UPDATE cash SET used=0, allocation_version=allocation_version+1, last_manual=NULL WHERE id=$1", cash)
    return len(rows)


async def void_cash(w: Work, ref: int, *, by_doc=False, allocation_version=None):
    c = await w.db.fetchrow("SELECT party FROM cash WHERE id = $1", ref)
    if c is None:
        raise Stop(404, "找不到这张单")
    await lock_party(w, c["party"])
    c = await w.db.fetchrow("SELECT * FROM cash WHERE id = $1 FOR NO KEY UPDATE", ref)
    if not c:
        raise Stop(409, "这笔款项已变动，请刷新后核对")
    if c["status"] == "void":
        return c
    if allocation_version is not None and c["allocation_version"] != allocation_version:
        raise Stop(409, "核销记录已变化，请刷新后核对", code="changed")
    if c["voucher"] and not by_doc:
        raise Stop(409,"这笔钱是凭证审核时生成的，请对原凭证反审核")
    if c["doc"] and not by_doc:
        raise Stop(409, "这笔钱是开单时一起收付的，请对那张单反审核")
    check_day(w, c["date"])
    k = CASHES[c["type"]]
    await release(w, ref)
    if k.party:
        await move_party(w, c["party"], -(c["amount"] + c["discount"]) * k.owe, c["type"], c["date"], cash=ref, undo=True)
    for f in await w.db.fetch("SELECT fund, amount FROM cash_fund WHERE cash = $1 ORDER BY fund", ref):
        await move_fund(w, f["fund"], -f["amount"], c["type"], c["date"], cash=ref, undo=True)
    await w.db.execute("UPDATE cash SET status='void', allocation_version=allocation_version+1, last_manual=NULL WHERE id=$1", ref)
    if not by_doc:
        await w.log("作废" + k.name, c["no"])
    return c


# ---------- 批次、副库存和串码。调用时已按商品顺序锁住 product_cost ----------

async def _serials(w, d, lines, undo):
    tracked = [x for x in lines if x["tracking"].get("serialized")]
    if not tracked:
        return
    typ, ref = d["type"], d["id"]
    if undo:
        # 一张单可能已多次反审核。只撤本次有效步骤，且不得越过下游单据。
        rows = await w.db.fetch(
            """SELECT s.*, c.step, prev.warehouse AS old_wh, prev.state AS old_state
            FROM serial_step s JOIN serial_card c ON c.code=s.code LEFT JOIN serial_step prev ON prev.id=s.prior
            WHERE s.doc=$1 AND s.id > coalesce((SELECT max(id) FROM serial_step WHERE doc=$1 AND undo),0)
            ORDER BY s.code FOR NO KEY UPDATE OF c""",
            ref,
        )
        if any(r["step"] != r["id"] for r in rows):
            raise Stop(409, "串码已有后续业务，请先撤销后续单据")
        if rows:
            await w.db.executemany(
                """INSERT INTO serial_step(company,code,product,batch,warehouse,state,doc,n,prior,undo)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,true)""",
                [
                    (
                        w.company,
                        r["code"],
                        r["product"],
                        r["batch"],
                        r["old_wh"] or r["warehouse"],
                        r["old_state"] or "void",
                        ref,
                        r["n"],
                        r["id"],
                    )
                    for r in rows
                ],
            )
            await w.db.executemany("UPDATE serial_card SET step=$2 WHERE code=$1", [(r["code"], r["prior"]) for r in rows])
        return
    codes = sorted(code for x in tracked for code in x["tracking"]["serials"])
    found = defaultdict(set)
    if typ == "count":
        args = (d["warehouse"], [x["product"] for x in tracked], [x["tracking"]["batch"] for x in tracked])
        if await w.db.fetchval(
            """SELECT 1 FROM unnest($2::bigint[],$3::text[],$4::timestamptz[]) k(p,b,t)
                JOIN serial_step s ON (s.product,s.batch)=(k.p,k.b) AND s.at>k.t AND s.doc<>$5
                LEFT JOIN serial_step old ON old.id=s.prior WHERE s.warehouse=$1 OR old.warehouse=$1 LIMIT 1""",
            *args,
            [x["counted_at"] for x in tracked],
            ref,
        ):
            raise Stop(409, "盘点期间串码有变动，请重新清点")
        for r in await w.db.fetch(
            """SELECT s.product,s.batch,s.code FROM unnest($2::bigint[],$3::text[]) k(p,b)
                JOIN serial_step s ON (s.product,s.batch)=(k.p,k.b) JOIN serial_card c ON c.step=s.id
                WHERE s.warehouse=$1 AND s.state='in'""",
            *args,
        ):
            found[r["product"], r["batch"]].add(r["code"])
        codes = sorted(set(codes).union(*found.values()))
    if not codes:
        return
    await w.db.execute(
        """INSERT INTO serial_card(company,code) SELECT $1, code FROM unnest($2::text[]) t(code)
        ORDER BY code ON CONFLICT DO NOTHING""",
        w.company,
        codes,
    )
    now = {
        r["code"]: r
        for r in await w.db.fetch(
            """SELECT c.code,c.step,s.state,s.product,s.batch,s.doc,s.n,s.warehouse
        FROM serial_card c LEFT JOIN serial_step s ON c.step=s.id WHERE c.code=ANY($1) ORDER BY c.code FOR NO KEY UPDATE OF c""",
            codes,
        )
    }
    purchased = set()
    if typ == "purchase_return" and d["src"]:
        purchased = {
            (r["n"], r["code"])
            for r in await w.db.fetch(
                """SELECT n,code FROM serial_step WHERE doc=$1
            AND NOT undo AND id>coalesce((SELECT max(id) FROM serial_step WHERE doc=$1 AND undo),0)""",
                d["src"],
            )
        }
    moves = []
    for x in tracked:
        p, text, wh = x["product"], x["tracking"], x["warehouse"] or d["warehouse"]
        batch = text["batch"]
        desired = set(text["serials"])
        old = found[p, batch]
        for code in sorted(desired ^ old):
            card = now[code]
            if card["step"] and (card["product"] != p or card["batch"] != batch):
                raise Stop(409, f"串码 {code} 和商品或批号不一致")
            state, dest = "in", wh
            if typ == "count" and code not in desired:
                state = "out"
            elif typ in ("purchase", "stock_in") or x["output"] or typ == "count":
                if card["step"] and not (typ == "count" and card["state"] == "out"):
                    raise Stop(409, f"串码 {code} 已登记，不能重复入库")
            elif typ == "sale_return":
                if card["state"] != "sold" or (d["src"] and (card["doc"], card["n"]) != (d["src"], x["src_line"])):
                    raise Stop(409, f"串码 {code} 与售出记录不一致")
            else:
                if card["state"] != "in" or card["warehouse"] != wh:
                    raise Stop(409, f"串码 {code} 不在此仓库")
                if typ == "purchase_return" and d["src"] and (x["src_line"], code) not in purchased:
                    raise Stop(409, "串码不属于原进货单")
                if typ == "transfer":
                    dest = d["to_warehouse"]
                else:
                    state = "sold" if typ == "sale" else "out"
            moves.append((w.company, code, p, batch, dest, state, ref, x["n"], card["step"]))
    if moves:
        await w.db.executemany(
            """WITH added AS (
            INSERT INTO serial_step(company,code,product,batch,warehouse,state,doc,n,prior,undo)
            VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,false) RETURNING id)
            UPDATE serial_card SET step=(SELECT id FROM added) WHERE code=$2""",
            moves,
        )


async def _trace(w, d, lines, origin, undo=False):
    """按实际批次逐行分配。主、副数量独立核算。退货扣除同一原单已经退过的部分。"""
    tracked = [x for x in lines if x["tracking"]]
    if not tracked:
        return {}
    ref, typ = d["id"], d["type"]
    await _serials(w, d, tracked, undo)
    products = sorted({x["product"] for x in tracked})
    whs = sorted({x["warehouse"] or d["warehouse"] for x in tracked} | ({d["to_warehouse"]} if typ == "transfer" else set()))
    balance, weights = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    for p, wh, batch, qty, weight in await w.db.fetch(
        """SELECT product,warehouse,batch,qty,secondary FROM trace_stock
            WHERE product=ANY($1) AND warehouse=ANY($2) AND (qty>0 OR secondary>0)""",
        products,
        whs,
    ):
        balance[p, wh, batch] = qty
        weights[p, wh, batch] = weight
    changed, steps = set(), []

    def change(n, p, wh, batch, qty, weight):
        if not qty and not weight:
            return
        key = (p, wh, batch)
        if not w.can_query_stock(wh) and (balance[key] + qty < 0 or weights[key] + weight < 0):
            raise Stop(409, "库存不够，请核对批次及主、副数量", code="short", products=[p])
        if balance[key] + qty < 0:
            raise Stop(409, f"{'批次 ' + batch if batch else '副数量'} 库存只有 {show(balance[key])}，无法扣减 {show(-qty)}")
        if weights[key] + weight < 0:
            label = f"批号 {batch} " if batch else ""
            raise Stop(409, f"{label}副数量只有 {show(weights[key])}，无法扣减 {show(-weight)}")
        balance[key] += qty
        weights[key] += weight
        changed.add(key)
        steps.append((w.company, ref, n, p, wh, batch, qty, weight, undo, typ))

    if undo:
        for row in await w.db.fetch(
            """SELECT n,product,warehouse,batch,-sum(qty),-sum(secondary) FROM trace_move WHERE doc=$1
            GROUP BY n,product,warehouse,batch ORDER BY n DESC""",
            ref,
        ):
            change(*row)
    else:
        meta = {
            (r["product"], r["batch"]): (r["made"], r["expires"])
            for r in await w.db.fetch("SELECT product,batch,made,expires FROM lot WHERE product=ANY($1)", products)
        }
        returns, returned_weight = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
        for x in tracked:
            p, wh, n = x["product"], x["warehouse"] or d["warehouse"], x["n"]
            info, q = x["tracking"], x["base"]
            batch, x["batches"] = info["batch"], []
            inbound = typ in ("purchase", "stock_in", "sale_return") or x["output"]
            direction = 1 if inbound else -1
            if typ == "count":
                if info["batched"]:
                    if (p, batch) not in meta:
                        raise Stop(422, "盘点请选已有批号，新批次请从入库单录入")
                    x["batches"].append({"batch": batch, "qty": show(q), "secondary": show(x["secondary"])})
                change(
                    n, p, wh, batch, q - x["book"] if info["batched"] else ZERO, x["secondary"] - Decimal(info.get("secondary_book", 0))
                )
                continue
            if not info["batched"]:
                if info["dual"]:
                    change(n, p, wh, "", ZERO, direction * x["secondary"])
                    if typ == "transfer":
                        change(n, p, d["to_warehouse"], "", ZERO, x["secondary"])
                continue
            source = origin.get(x["src_line"]) if typ.endswith("_return") else None
            if source:
                options = []
                for part in source["batches"]:
                    code = part["batch"]
                    if not batch or code == batch:
                        key = x["src_line"], code
                        options.append((code, Decimal(part["qty"]) - returns[key], Decimal(part["secondary"]) - returned_weight[key]))
            elif inbound:
                if not batch or (not info["expires"] and info.get("require_expiry", True)):
                    raise Stop(422, "入库必须有批号和到期日")
                dates = tuple(dt.date.fromisoformat(t) if t else None for t in (info["made"], info["expires"]))
                if (p, batch) in meta:
                    made, end = meta[p, batch]
                    if dates[1] != end or dates[0] and dates[0] != made:
                        raise Stop(409, f"同一商品批号 {batch} 的日期不能改变，录错日期请先撤销相关单据，再用新批号入库")
                else:
                    await w.db.execute("INSERT INTO lot VALUES ($1,$2,$3,$4,$5)", w.company, p, batch, *dates)
                    meta[p, batch] = dates
                options = [(batch, q, x["secondary"])]
            elif batch:
                options = [(batch, balance[p, wh, batch], weights[p, wh, batch])]
            else:
                keys = [b for (item, loc, b), v in balance.items() if item == p and loc == wh and b and v > 0]
                options = [
                    (b, balance[p, wh, b], weights[p, wh, b]) for b in sorted(keys, key=lambda b: (meta[p, b][1] or dt.date.max, b))
                ]
            remaining, weight = q, x["secondary"]
            for code, cap, max_weight in options:
                if remaining <= 0:
                    break
                if (p, code) not in meta:
                    raise Stop(409, f"批号 {code} 不存在")
                made, end = meta[p, code]
                if not inbound and typ != "stock_out" and end is not None and end < w.today:
                    if batch:
                        raise Stop(409, f"批号 {code} 已过期，请用其他出库处理")
                    continue
                take = min(cap, remaining, remaining if inbound else balance[p, wh, code])
                if take <= 0:
                    continue
                # 跨批次整批先扣实际副数，尾批扣用户填写的余数，不按主数量猜重量。
                use = weight if take == remaining else max_weight
                if not inbound and take == balance[p, wh, code] and use != weights[p, wh, code]:
                    if not w.can_query_stock(wh):
                        raise Stop(409, "请核对批次及主、副数量")
                    raise Stop(409, f"批号 {code} 的库存将清零，请同时扣完副数量 {show(weights[p, wh, code])}")
                if use > max_weight or use > weight or (take == cap and use != max_weight):
                    if not w.can_query_stock(wh):
                        raise Stop(409, "请核对批次及主、副数量")
                    raise Stop(409, f"请核对批号 {code} 的副数量，整批需填 {show(max_weight)}，也可按批号分行录入")
                if source:
                    returns[x["src_line"], code] += take
                    returned_weight[x["src_line"], code] += use
                change(n, p, wh, code, direction * take, direction * use)
                if typ == "transfer":
                    change(n, p, d["to_warehouse"], code, take, use)
                weight -= use
                x["batches"].append(
                    {
                        "batch": code,
                        "qty": show(take),
                        "secondary": show(use),
                        "made": made.isoformat() if made else None,
                        "expires": end.isoformat() if end else None,
                    }
                )
                remaining -= take
            if remaining:
                if not w.can_query_stock(wh):
                    raise Stop(409, "库存不够，请核对批次和数量", code="short", products=[p])
                raise Stop(
                    409, f"{x['name']} 批号 {batch or '可用'} 只有 {show(q - remaining)}，需要 {show(q)}", code="short", products=[p]
                )
    if steps:
        await w.db.executemany(
            """INSERT INTO trace_stock(company,product,warehouse,batch,qty,secondary) VALUES ($1,$2,$3,$4,$5,$6)
            ON CONFLICT(company,edition,product,warehouse,batch) DO UPDATE SET qty=excluded.qty,secondary=excluded.secondary""",
            [(w.company, *k, balance[k], weights[k]) for k in sorted(changed)],
        )
        await w.db.executemany(
            "INSERT INTO trace_move(company,doc,n,product,warehouse,batch,qty,secondary,undo,kind) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
            steps,
        )
    return {(wh, p): weight for (p, wh, lot), weight in weights.items() if not lot and weight}


# ---------- 客户储值与积分，所有写入前均已锁住同一个往来单位 ----------


async def wallet_of(w, party):
    row = await w.db.fetchrow("SELECT balance,score FROM wallet_move WHERE party=$1 ORDER BY id DESC LIMIT 1", party)
    return tuple(row) if row else (ZERO, ZERO)


async def change_wallet(w, party, day, delta, points, *, doc=None, cash=None, bonus=ZERO, note="", undo=False):
    if not delta and not points:
        return
    balance, score = await wallet_of(w, party)
    if balance + delta < 0:
        raise Stop(409, "客户储值余额不足，请核对已使用的金额")
    await w.db.execute(
        """INSERT INTO wallet_move(company,party,date,delta,bonus,points,balance,score,doc,cash,maker,undo,note)
        VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)""",
        w.company,
        party,
        day,
        delta,
        bonus,
        points,
        balance + delta,
        score + points,
        doc,
        cash,
        w.account,
        undo,
        note,
    )





def split_original(source, field, start, qty):
    amount = source[field]
    return cents(amount * (start + qty) / source["base"]) - cents(amount * start / source["base"])


async def membership(w, d, lines, origin):
    if d["type"] not in ("sale", "sale_return"):
        return ZERO
    if d["redeem"] and not w.settings.get("wallet_enabled"):
        raise Stop(409, "还没有启用储值抵扣")
    if await w.db.fetchval("SELECT walkin FROM party WHERE id=$1", d["party"]):
        if d["redeem"]:
            raise Stop(422, "散客不能抵扣余额，请选择已建档的客户")
        return ZERO
    if d["type"] == "sale":
        points = cents(Decimal(str(w.settings.get("points_rate", 0))) * d["total"])
        for x, share in zip(lines, spread(points, [x["net"] for x in lines])):
            x["points"] = share
    else:
        # 仅凭原单扣回积分，按原行已退比例切分，最后一次消除分币尾差。
        taken = {n: r["done"] for n, r in origin.items()}
        points = ZERO
        for x in lines:
            n = x["src_line"]
            if n in origin:
                x["points"] = -split_original(origin[n], "points", taken[n], x["base"])
                taken[n] += x["base"]
                points += x["points"]
    await change_wallet(w, d["party"], d["date"], -d["redeem"], points, doc=d["id"])
    return points


async def expense_cash(w, d):
    if not d["expenses"]:
        return
    w.need("cash.edit")
    w.need_cost()
    for i, x in enumerate(d["expenses"]):
        if not await w.db.fetchval("SELECT active FROM fund WHERE id=$1", x["fund"]) or not await w.db.fetchval(
            "SELECT active FROM cash_item WHERE kind='expense' AND id=$1", x["item"]
        ):
            raise Stop(409, "支出账户或项目已停用")
        await post_cash(
            w,
            type=d["type"] + "_fee",
            key=f"{d['key']}#{d['version']}-fee-{i}",
            day=d["date"],
            funds=[(x["fund"], Decimal(x["amount"]))],
            item=x["item"],
            doc=d["id"],
            note=x["note"],
        )


# ---------- 专门的核销单及其他收支凭证 ----------


async def void_old_recharge(w, ref, party):
    """旧版直接充值没有凭证，按原实收和赠送额一起冲回。与抵扣同样先锁客户。"""
    await lock_party(w, party)
    entry = await w.db.fetchrow(
        """SELECT c.status,c.date,m.delta,m.bonus FROM cash c JOIN wallet_move m ON m.cash=c.id
           WHERE c.id=$1 AND c.voucher IS NULL AND c.type='recharge' AND m.party=$2
             AND m.doc IS NULL AND NOT m.undo FOR NO KEY UPDATE OF c""", ref, party)
    if not entry:
        raise Stop(409, "原充值记录已变动，请刷新后核对")
    if entry["status"] == "done":
        check_day(w, entry["date"])
        await change_wallet(w, party, entry["date"], -entry["delta"], ZERO,
                            cash=ref, bonus=-entry["bonus"], undo=True)
        await void_cash(w, ref)


async def voucher(w, v, *, undo):
    ref, party = v["id"], v["party"]
    await lock_party(w, party)
    if v["type"] == "recharge":
        bonus = Decimal(v["entries"]["bonus"])
        if undo:
            if not v["cash"]:
                raise Stop(409, "找不到原储值资金单，请核对权限")
            await change_wallet(w, party, v["date"], -v["amount"] - bonus, ZERO, cash=v["cash"], bonus=-bonus, undo=True)
            await void_cash(w, v["cash"], by_doc=True)
        else:
            if not await w.db.fetchval("SELECT active AND NOT walkin AND kind='customer' FROM party WHERE id=$1", party):
                raise Stop(409, "请选择已建档且在用的客户")
            payment = await post_cash(
                w,
                type="recharge",
                key=f"voucher:{ref}:{v['version']}",
                day=v["date"],
                funds=[(v["fund"], v["amount"])],
                note=v["note"],
                voucher=ref,
            )
            await change_wallet(w, party, v["date"], v["amount"] + bonus, ZERO, cash=payment, bonus=bonus, note=v["note"])
        return
    if v["type"] != "match":
        if undo:
            if not v["cash"]:
                raise Stop(409, "找不到原凭证的资金单，请核对权限")
            await void_cash(w, v["cash"], by_doc=True)
        elif v["type"] in ("receive", "pay"):
            from .money import CashIn, validate

            body = CashIn(key=f"voucher:{ref}:{v['version']}", date=v["date"], type=v["type"], party=party, **v["entries"])
            day, funds = await validate(w, body)
            await post_cash(
                w,
                type=body.type,
                key=body.key,
                day=day,
                funds=funds,
                party=party,
                discount=body.discount,
                allocs=[(x.doc, x.amount) for x in body.allocs],
                auto=body.auto,
                newest=body.newest,
                quick=body.quick,
                note=v["note"],
                voucher=ref,
            )
        else:
            if not await w.db.fetchval("SELECT active FROM fund WHERE id=$1", v["fund"]) or not await w.db.fetchval(
                "SELECT active FROM cash_item WHERE id=$1 AND kind=$2", v["item"], v["type"]
            ):
                raise Stop(409, "资金账户或收支项目已停用")
            await post_cash(
                w,
                type=v["type"],
                key=f"voucher:{ref}:{v['version']}",
                day=v["date"],
                funds=[(v["fund"], v["amount"])],
                item=v["item"],
                note=v["note"],
                voucher=ref,
            )
        return

    # 有往来锁后，两侧余额和分配额都稳定。只撤本凭证的份额。
    debits = {x["doc"]: Decimal(x["amount"]) for x in v["entries"]["bills"]}
    credits = {x["cash"]: Decimal(x["amount"]) for x in v["entries"]["credits"]}
    bills = await w.db.fetch(
        """SELECT id,type,total-settled AS rest,warehouse FROM doc
        WHERE id=ANY($1) AND party=$2 AND status='done' ORDER BY id FOR NO KEY UPDATE""",
        list(debits),
        party,
    )
    receipts = await w.db.fetch(
        """SELECT id,type,used,amount+discount-used AS rest FROM cash
        WHERE id=ANY($1) AND party=$2 AND status='done' ORDER BY id FOR NO KEY UPDATE""",
        list(credits),
        party,
    )
    if len(bills) != len(debits) or len(receipts) != len(credits):
        raise Stop(409, "单据已作废、尚未审核或不在同一往来单位")
    w.in_warehouse(*(r["warehouse"] for r in bills))
    if undo:
        if any(c["used"] < credits[c["id"]] for c in receipts):
            raise Stop(409, "已核销金额不足，请先核对这笔款项的退货抵减")
        await w.db.execute(
            """DELETE FROM alloc a USING voucher_split s WHERE s.voucher=$1
             AND (s.cash,s.doc,s.amount)=(a.cash,a.doc,a.amount)""",
            ref,
        )
        await w.db.execute(
            """UPDATE alloc a SET amount=a.amount-s.amount FROM voucher_split s WHERE s.voucher=$1
             AND (s.cash,s.doc)=(a.cash,a.doc)""",
            ref,
        )
        await w.db.execute("DELETE FROM voucher_split WHERE voucher=$1", ref)
    else:
        if any(DOCS[r["type"]].owe != 1 or r["rest"] < debits[r["id"]] for r in bills):
            raise Stop(409, "应收应付单据类型不符或余额不足")
        if any(r["type"] not in SPARE or r["rest"] < credits[r["id"]] for r in receipts) or v["amount"] > await spare_of(w, party):
            raise Stop(409, "可用预收预付不足")
        amounts, docs, cash = [], [], []
        ordered = iter(debits.items())
        doc, need = next(ordered)
        for payment, available in credits.items():
            while available:
                if not need:
                    doc, need = next(ordered)
                share = min(available, need)
                amounts.append(share)
                cash.append(payment)
                docs.append(doc)
                need -= share
                available -= share
        await w.db.execute(
            """WITH added AS (
            INSERT INTO voucher_split(company,voucher,cash,doc,amount)
            SELECT $1,$2,* FROM unnest($3::bigint[],$4::bigint[],$5::numeric[]) RETURNING cash,doc,amount)
            INSERT INTO alloc(company,cash,doc,amount,payment_date) SELECT $1,a.cash,a.doc,a.amount,c.date FROM added a JOIN cash c ON c.id=a.cash
            ON CONFLICT (company,edition,cash,doc) DO UPDATE SET amount=alloc.amount+excluded.amount""",
            w.company,
            ref,
            cash,
            docs,
            amounts,
        )
    sign = -1 if undo else 1
    await w.db.execute(
        "UPDATE doc SET settled=settled+t.a FROM unnest($1::bigint[],$2::numeric[]) t(i,a) WHERE id=t.i",
        list(debits),
        [x * sign for x in debits.values()],
    )
    await w.db.execute(
        "UPDATE cash SET used=used+t.a, allocation_version=allocation_version+1, last_manual=NULL FROM unnest($1::bigint[],$2::numeric[]) t(i,a) WHERE id=t.i",
        list(credits),
        [x * sign for x in credits.values()],
    )


# ---------- 账套切换。外层持有排他企业锁，切换与新账套期初在同一事务完成 ----------


async def switch_book(w, plan):
    previous = w.me["edition"]
    if await w.db.fetchval("SELECT 1 FROM print_job WHERE state='claimed' AND expires_at>now() LIMIT 1"):
        raise Stop(409, "还有打印任务在发送，请等待回执后再切换账套")
    # 切换前终止尚未领取的任务，避免恢复后突然出纸。已领取而过期的任务只保留未知状态。
    await w.db.execute("""UPDATE print_job SET state=CASE WHEN state='queued' THEN 'expired' ELSE 'unknown' END,
        payload=NULL WHERE state IN ('queued','claimed')""")
    await w.db.execute(
        """INSERT INTO ledger_book(company,id,mode,created_at,maker,archived_at,totals)
        SELECT id,$2,'initial',created_at,$3,now(),$4 FROM tenant WHERE id=$1
        ON CONFLICT(company,id) DO UPDATE SET archived_at=now(),totals=excluded.totals""",
        w.company,
        previous,
        w.account,
        plan["totals"],
    )
    if plan["mode"] == "restore":
        target = await w.db.fetchval(
            """UPDATE ledger_book SET archived_at=NULL WHERE id=$1 AND id<>$2
            AND archived_at IS NOT NULL RETURNING id""",
            plan["target"],
            previous,
        )
        if target is None:
            raise Stop(409, "归档账套不可用")
    else:
        target = await w.db.fetchval("SELECT business_id()")
        await w.db.execute(
            "INSERT INTO ledger_book(company,id,mode,maker) VALUES($1,$2,$3,$4)", w.company, target, plan["mode"], w.account
        )
        await w.db.execute("SELECT set_config('app.destination',$1,true)", str(target))
        keep = plan["mode"] == "keep"
        # 只复制资料。ID 保持稳定，原来的人员数据范围继续有效。往来和账户从零开账。
        tables = ["warehouse", "fund", "party"] + (["category", "product", "product_unit"] if keep else [])
        for table in tables:
            cols = await w.db.fetch(
                """SELECT attname FROM pg_attribute WHERE attrelid=$1::text::regclass
                AND attnum>0 AND NOT attisdropped AND attname<>'edition' ORDER BY attnum""",
                table,
            )
            names = [r[0] for r in cols]
            columns = ",".join(f'"{k}"' for k in names)
            zero = {"balance": "0", "opening_date": "current_date", "version": "1"}
            data = ",".join(zero.get(k, f'"{k}"') for k in names)
            await w.db.execute(f"INSERT INTO {table}({columns},edition) SELECT {data},$1 FROM {table}", target)
        if keep:
            await w.db.execute(
                """INSERT INTO product_cost(company,product,last,edition)
                SELECT company,id,buy_price,$1 FROM product""",
                target,
            )
        await w.db.execute("SELECT set_config('app.destination','',true)")
    generation = await w.db.fetchval(
        """UPDATE tenant SET edition=$2,generation=business_id(),pending=NULL
        WHERE id=$1 RETURNING generation""",
        w.company,
        target,
    )
    await w.db.execute("SELECT set_config('app.edition',$1,true)", str(target))
    await w.log({"keep": "新开账套并保留商品", "all": "新开空白账套", "restore": "恢复账套"}[plan["mode"]], f"{previous} → {target}")
    return {"edition": target, "generation": generation}
