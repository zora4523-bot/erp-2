"""审核、反审核、收付款、核销。库存、成本、往来和资金只在这里变动。

加锁顺序固定为：往来单位 → 单据 → 商品成本 → 仓库库存 → 收付款单 → 资金账户，同时开单也不会互相卡死。
动到某个客户的账，第一步就锁住这个客户：他的单、收款和核销一笔一笔排队处理，所以改“已结”和“已用”时不用再单独加锁。
锁用 FOR NO KEY UPDATE：新单据引用客户、商品时会轻轻锁住它们，用更重的锁会互相等。
"""
import datetime as dt
from collections import defaultdict
from decimal import Decimal

from .db import Work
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


async def next_no(w: Work, name: str, prefix: str, day: dt.date) -> str:
    n = await w.db.fetchval("""INSERT INTO counter VALUES ($1, $2, $3, 1)
        ON CONFLICT (company, name, day) DO UPDATE SET n = counter.n + 1 RETURNING n""", w.company, name, day)
    return f"{prefix}{day:%y%m%d}-{n:03d}"


# ---------- 流水 ----------

async def move_party(w: Work, party: int, amount: Decimal, kind: str, day: dt.date, *, doc=None, cash=None, undo=False):
    """停用的客户、账户、商品又有了余额或库存时自动恢复使用，免得这笔钱或货从列表里消失。"""
    if not amount:
        return None
    after = await w.db.fetchval("UPDATE party SET balance = balance + $2, active = active OR balance + $2 <> 0 WHERE id = $1 RETURNING balance", party, amount)
    await w.db.execute("INSERT INTO party_move(company, date, party, kind, amount, after, doc, cash, undo) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
                       w.company, day, party, kind, amount, after, doc, cash, undo)
    return after


async def lock_party(w: Work, *refs: int | None) -> dict:
    """碰往来单位的账之前先调用它。"""
    return {r["id"]: r["kind"] for r in await w.db.fetch("SELECT id, kind FROM party WHERE id = ANY($1) ORDER BY id FOR NO KEY UPDATE", [x for x in refs if x])}


async def move_fund(w: Work, fund: int, amount: Decimal, kind: str, day: dt.date, *, cash=None, note="", undo=False):
    after = await w.db.fetchval("UPDATE fund SET balance = balance + $2, active = active OR balance + $2 <> 0 WHERE id = $1 RETURNING balance", fund, amount)
    if after is None:
        raise Stop(404, "找不到这个资金账户")
    await w.db.execute("INSERT INTO fund_move(company, date, fund, kind, amount, after, cash, note, undo) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
                       w.company, day, fund, kind, amount, after, cash, note, undo)


async def lock_pools(w: Work, products: set[int]) -> dict[int, Pool]:
    rows = await w.db.fetch("SELECT product, qty, value, last FROM product_cost WHERE product = ANY($1) ORDER BY product FOR NO KEY UPDATE", sorted(products))
    return {r["product"]: Pool(r["qty"], r["value"], r["last"]) for r in rows}


async def move_stock(w: Work, doc, moves: list[tuple[int, int, Decimal, Decimal]], pools: dict[int, Pool], *, undo=False):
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
    if not w.settings["allow_negative"]:
        short = [k for k in keys if have[k] < 0 and have[k] < start[k]]
        if short:
            names = {r["id"]: r["name"] for r in await w.db.fetch("SELECT id, name FROM product WHERE id = ANY($1)", [k[1] for k in short])}
            stores = {r["id"]: r["name"] for r in await w.db.fetch("SELECT id, name FROM warehouse WHERE id = ANY($1)", [k[0] for k in short])}
            tips = [f"{names[p]} 在{stores[wh]}只有 {show(start[wh, p])}，要出 {show(start[wh, p] - have[wh, p])}" for wh, p in short[:5]]
            raise Stop(409, "库存不够：" + "；".join(tips), code="short", products=[k[1] for k in short])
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
    return d


async def use_source(w: Work, d, lines, sign: int) -> dict[int, dict]:
    """订单转销售、销售转退货：在原单的行上累计已经处理了多少，不能超。返回原单的行，里面的 done 是这次之前的数。"""
    src = await w.db.fetchrow("SELECT id, no, type, status, closed, party FROM doc WHERE id = $1 FOR NO KEY UPDATE", d["src"])
    if src is None or d["type"] not in TURNS.get(src["type"], ()):
        raise Stop(409, "原单和这张单对不上")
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
    rows = {r["n"]: dict(r) for r in await w.db.fetch("SELECT n, product, name, base, done, cost FROM doc_line WHERE doc = $1 AND n = ANY($2)", src["id"], list(want))}
    for x in lines:
        if x["src_line"] is not None and (x["src_line"] not in rows or rows[x["src_line"]]["product"] != x["product"]):
            raise Stop(409, f"原单 {src['no']} 里没有这一行：{x['name']}")
    for n, qty in want.items():
        r = rows[n]
        if sign > 0 and r["done"] + qty > r["base"]:
            raise Stop(409, f"{r['name']} 在原单 {src['no']} 里只剩 {show(r['base'] - r['done'])}，这次填了 {show(qty)}")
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
    origin = await use_source(w, d, lines, 1) if d["src"] and d["type"] in SOURCE_TYPES else {}
    for x, net in zip(lines, spread(d["total"] - d["goods"], [x["amount"] or ZERO for x in lines])):
        x["net"] = x["amount"] + net
    if retail_refunds is not None:
        if d["type"] != "sale_return" or len(retail_refunds) != len(lines) or sum(retail_refunds) != d["total"]:
            raise Stop(409, "退款与原单分摊金额不符")
        for x, value in zip(lines, retail_refunds):
            x["net"] = value
    total_cost = ZERO
    if k.stock or d["type"] in ("transfer", "count"):
        total_cost = await _stock(w, d, k, lines, origin)
    await w.db.execute("UPDATE doc_line l SET net = k.net, cost = k.cost, book = k.book FROM unnest($2::int[], $3::numeric[], $4::numeric[], $5::numeric[]) k(n, net, cost, book) WHERE l.doc = $1 AND l.n = k.n",
                       ref, *[[x[c] for x in lines] for c in ("n", "net", "cost", "book")])
    if k.owe:
        after = await move_party(w, d["party"], d["total"] * k.owe, d["type"], d["date"], doc=ref)
        if d["type"] == "sale" and after is not None:
            await check_credit(w, d["party"], after - d["paid"])
    await w.db.execute("UPDATE doc SET status = 'done', cost = $2, approver = $3, approved_at = now(), version = version + 1 WHERE id = $1", ref, total_cost, w.account)
    if d["paid"] and k.pays:
        await _pay_now(w, d, k)
    if k.owe > 0 and d["paid"] < d["total"]:
        await use_prepaid(w, d)
    if k.owe < 0 and d["src"]:
        await offset(w, d)
    hidden = k.module == "buy" or d["type"] == "debt" and await w.db.fetchval("SELECT kind FROM party WHERE id = $1", d["party"]) == "supplier"
    await w.log("审核" + k.name, d["no"], f"合计 {yuan(d['total'])}" if k.owe else "", hidden)
    return d


SOURCE_TYPES = {to for all_to in TURNS.values() for to in all_to}


async def check_credit(w: Work, party: int, owed: Decimal):
    p = await w.db.fetchrow("SELECT name, credit_limit FROM party WHERE id = $1", party)
    if p["credit_limit"] is not None and owed > p["credit_limit"] and not w.can("credit.over"):
        raise Stop(409, f"{p['name']} 欠款会到 {yuan(owed)}，超过额度 {yuan(p['credit_limit'])}", code="credit")


async def book_then(w: Work, warehouse: int, counted: list[tuple[int, dt.datetime]]) -> dict[int, Decimal]:
    """数货那一刻，账上这个仓库该有多少：现在的数，减去数完以后进出的。数货前后卖掉的不会算成盘亏，两个人先后盘同一个货架也不会重复调整。"""
    rows = await w.db.fetch("""SELECT k.p, coalesce((SELECT s.qty FROM stock s WHERE s.warehouse = $1 AND s.product = k.p), 0)
        - coalesce((SELECT sum(m.qty) FROM stock_move m WHERE m.product = k.p AND m.at > k.t AND m.warehouse = $1 AND m.kind <> 'count'), 0) AS book FROM unnest($2::bigint[], $3::timestamptz[]) k(p, t)""",
                            warehouse, [p for p, _ in counted], [t for _, t in counted])
    return {r["p"]: r["book"] for r in rows}


async def _stock(w: Work, d, k, lines, origin) -> Decimal:
    pools = await lock_pools(w, {x["product"] for x in lines})
    moves, total = [], ZERO
    book = await book_then(w, d["warehouse"], [(x["product"], x["counted_at"]) for x in lines]) if d["type"] == "count" else {}
    for x in lines:
        pool, p, qty = pools[x["product"]], x["product"], x["base"]
        if d["type"] == "purchase":
            x["cost"] = x["net"]
            pool.put(qty, x["cost"], price=x["net"] > 0)
            moves.append((p, d["warehouse"], qty, x["cost"]))
        elif d["type"] == "purchase_return":
            x["cost"] = x["net"]
            pool.remove(qty, x["cost"])
            moves.append((p, d["warehouse"], -qty, -x["cost"]))
        elif d["type"] == "sale_return":
            if o := origin.get(x["src_line"]):       # 有原单就按当时的成本退回来，分几次退加起来也一分不差
                was, o["done"] = o["done"], o["done"] + qty
                x["cost"] = cents(o["cost"] * o["done"] / o["base"]) - cents(o["cost"] * was / o["base"])
            else:
                x["cost"] = cents(pool.unit() * qty)
            pool.put(qty, x["cost"])
            moves.append((p, d["warehouse"], qty, x["cost"]))
        elif d["type"] == "stock_in":
            x["cost"] = x["amount"]
            pool.put(qty, x["cost"], price=x["amount"] > 0)
            moves.append((p, d["warehouse"], qty, x["cost"]))
        elif d["type"] in ("sale", "stock_out"):
            x["cost"] = pool.take(qty)
            moves.append((p, d["warehouse"], -qty, -x["cost"]))
        elif d["type"] == "transfer":           # 全公司一个成本，调拨只换地方
            x["cost"] = cents(pool.unit() * qty)
            moves += [(p, d["warehouse"], -qty, -x["cost"]), (p, d["to_warehouse"], qty, x["cost"])]
        elif d["type"] == "count":
            x["book"] = book[p]
            diff = qty - x["book"]
            if diff > 0:
                x["cost"] = cents(pool.unit() * diff)
                pool.put(diff, x["cost"])
            elif diff < 0:
                x["cost"] = -pool.take(-diff)
            if diff:
                moves.append((p, d["warehouse"], diff, x["cost"]))
        total += x["cost"]
    await move_stock(w, d, moves, pools)
    return total


async def unapprove(w: Work, ref: int):
    d = await lock_doc(w, ref)
    if d["status"] == "draft":        # 网络断了重试，上一次已经办好
        return d
    if d["status"] == "void":
        raise Stop(409, "这张单已作废")
    check_day(w, d["date"])
    k = DOCS[d["type"]]
    child = await w.db.fetchrow("SELECT type, no FROM doc WHERE src = $1 AND status = 'done' AND id <> $1 LIMIT 1", ref)
    if child:
        raise Stop(409, f"已经有后续的{DOCS[child['type']].name} {child['no']}，要先处理它")
    if d["type"] in ("sale", "purchase"):
        from .invoices import ensure_doc_not_invoiced
        await ensure_doc_not_invoiced(w, ref)
    lines = [dict(x) for x in await w.db.fetch("SELECT * FROM doc_line WHERE doc = $1 ORDER BY n", ref)]
    if d["src"] and d["type"] in SOURCE_TYPES:
        await use_source(w, d, lines, -1)
    if k.stock or d["type"] in ("transfer", "count"):
        pools, moves = await lock_pools(w, {x["product"] for x in lines}), []
        for x in lines:
            pool, p, qty, cost = pools[x["product"]], x["product"], x["base"], x["cost"]
            if d["type"] == "transfer":
                moves += [(p, d["to_warehouse"], -qty, -cost), (p, d["warehouse"], qty, cost)]
                continue
            if d["type"] == "count":
                change = qty - x["book"]
            else:
                change = qty * k.stock
                cost *= k.stock
            if not change:
                continue
            pool.remove(change, cost)
            moves.append((p, d["warehouse"], -change, -cost))
        if d["type"] in ("purchase", "stock_in"):       # 最近进价退回到上一次进货的价，没进过货就用资料里的进价
            for r in await w.db.fetch("""SELECT p.id, coalesce((SELECT round(m.cost / m.qty, 6) FROM stock_move m JOIN doc o ON o.id = m.doc WHERE m.product = p.id AND m.kind IN ('purchase', 'stock_in') AND NOT m.undo AND m.cost > 0
                AND m.doc <> $2 AND o.status = 'done' ORDER BY m.at DESC, m.id DESC LIMIT 1), p.buy_price) AS last FROM product p WHERE p.id = ANY($1)""", list(pools), ref):
                pools[r["id"]].last = r["last"]
        await move_stock(w, d, moves, pools, undo=True)
    if k.owe:
        await free_doc(w, ref, k.owe)
    for c in await w.db.fetch("SELECT id FROM cash WHERE doc = $1 AND status = 'done'", ref):
        await void_cash(w, c["id"], by_doc=True)
    if k.owe:
        await move_party(w, d["party"], -d["total"] * k.owe, d["type"], d["date"], doc=ref, undo=True)
    await w.db.execute("UPDATE doc_line SET net = 0, cost = 0 WHERE doc = $1", ref)
    await w.db.execute("UPDATE doc SET status = 'draft', cost = 0, approver = NULL, approved_at = NULL, version = version + 1 WHERE id = $1", ref)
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
    return await w.db.fetchval("SELECT greatest(coalesce(sum((amount + discount - used) * CASE WHEN type = ANY($2) THEN 1 ELSE -1 END), 0), 0) FROM cash WHERE party = $1 AND status = 'done'", party, SPARE)


async def deposit_of(w: Work, d) -> Decimal:
    """这张订单自己收（付）的定金，还有多少没用。"""
    return min(await w.db.fetchval("SELECT coalesce(sum(amount + discount - used), 0) FROM cash WHERE doc = $1 AND type = ANY($2) AND status = 'done'", d["id"], SPARE), await spare_of(w, d["party"]))


async def use_prepaid(w: Work, d):
    """以前多付的钱，自动抵到新单上：原订单的定金先用，然后先收到的先用。散客是很多人合用的，只认这张单自己的定金。"""
    need = min(d["total"] - min(d["paid"], d["total"]), await spare_of(w, d["party"]))
    for c in await w.db.fetch("""SELECT id, type, used, amount + discount AS value FROM cash WHERE party = $1 AND type = ANY($2) AND status = 'done' AND used < amount + discount
        AND (doc = $3 OR NOT (SELECT is_default FROM party WHERE id = $1)) ORDER BY coalesce(doc = $3, false) DESC, id""", d["party"], SPARE, d["src"]):
        if need <= 0:
            break
        part = min(need, c["value"] - c["used"])
        await settle(w, c["id"], d["party"], c["value"], CASHES[c["type"]], [(d["id"], part)])
        need -= part


async def offset(w: Work, d):
    """退货先抵原单还没收（付）的钱，多出来的才是该退给他的。记成一笔金额为 0 的核销，跟着退货单走。"""
    part = await w.db.fetchval("SELECT min(total - settled) FROM doc WHERE id IN ($1, $2)", d["id"], d["src"])
    if part > 0:
        await post_cash(w, type="offset_in" if d["type"] == "sale_return" else "offset_out", key=f"{d['key']}#{d['version']}=", day=d["date"], party=d["party"], funds=[],
                        allocs=[(d["src"], part), (d["id"], part)], doc=d["id"])


async def free_doc(w: Work, ref: int, owe: int):
    """单据要退回草稿了：已经核销给它的钱还回去，留作预收或预付。"""
    for a in await w.db.fetch("SELECT a.cash, a.amount, c.used, c.amount + c.discount AS value, c.type FROM alloc a JOIN cash c ON c.id = a.cash WHERE a.doc = $1 AND c.doc IS DISTINCT FROM $1 ORDER BY a.cash", ref):
        rest = a["used"] - a["amount"] * owe * -CASHES[a["type"]].owe
        if 0 <= rest <= a["value"]:
            await w.db.execute("DELETE FROM alloc WHERE cash = $1 AND doc = $2", a["cash"], ref)
            await w.db.execute("UPDATE cash SET used = $2 WHERE id = $1", a["cash"], rest)
            await w.db.execute("UPDATE doc SET settled = settled - $2 WHERE id = $1", ref, a["amount"])
        else:           # 这笔钱是和退货单一起算的，拆开就不平了，整笔重来
            await release(w, a["cash"])


async def post_cash(w: Work, *, type: str, key: str, day: dt.date, funds: list[tuple[int, Decimal]], amount: Decimal | None = None, party=None, item=None, discount=ZERO,
                    allocs: list[tuple[int, Decimal]] = (), auto=False, doc=None, note="", hash="") -> int:
    """记一笔钱。funds 的金额都填正数，进出由单据种类决定；账户互转时第一项转出、第二项转入。期初预收预付不动账户，直接给 amount。"""
    k = CASHES[type]
    check_day(w, day)
    if amount is None:
        amount = funds[0][1] if type == "move" else sum((a for _, a in funds), ZERO)
    ref = await w.db.fetchval("SELECT nextval('id_seq')")
    if k.party and (await lock_party(w, party)).get(party) != k.party:
        raise Stop(409, "往来单位不对")
    no = await next_no(w, type, k.prefix, day)
    await w.db.execute("""INSERT INTO cash(company, id, type, no, key, date, party, item, amount, discount, doc, note, maker, hash)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)""", w.company, ref, type, no, key, day, party, item, amount, discount, doc, note, w.account, hash)
    if k.party:
        await settle(w, ref, party, amount + discount, k, allocs, auto)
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


async def settle(w: Work, cash: int, party: int, value: Decimal, k, allocs, auto=False):
    """把一笔钱分到未结清的单上。欠款单占用这笔钱，退货单抵减，剩下的留作预收或预付。往来单位要先锁好。"""
    now = await w.db.fetchrow("SELECT used, status FROM cash WHERE id = $1", cash)
    if now["status"] != "done":          # 等锁的时候别人刚作废了它
        raise Stop(409, "这张收付款单已作废")
    docs = await w.db.fetch("SELECT id, no, type, date, total - settled AS open FROM doc WHERE party = $1 AND status = 'done' AND total > settled AND ($2 OR id = ANY($3)) ORDER BY id", party, auto, [i for i, _ in allocs])
    side = {d["id"]: DOCS[d["type"]].owe * -k.owe for d in docs}        # 1 是这笔钱要去结清的，-1 是反过来抵减的
    left = {d["id"]: d["open"] for d in docs}
    free = value - now["used"]
    if auto:
        queue = sorted(docs, key=lambda d: (d["date"], d["id"]))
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
            raise Stop(409, f"{next(d['no'] for d in docs if d['id'] == ref)} 只剩 {yuan(left[ref])} 没结清")
        left[ref] -= amount
        used += amount * side[ref]
    if used < 0 or used > free:
        raise Stop(409, f"核销合计 {yuan(used)} 超过了这笔钱 {yuan(free)}" if used >= 0 else "只选了退货单，没有可抵减的欠款单")
    if allocs:
        await w.db.execute("INSERT INTO alloc(company, cash, doc, amount) SELECT $1, $2, * FROM unnest($3::bigint[], $4::numeric[]) ON CONFLICT (company, cash, doc) DO UPDATE SET amount = alloc.amount + excluded.amount",
                           w.company, cash, [i for i, _ in allocs], [a for _, a in allocs])
        await w.db.execute("UPDATE doc d SET settled = d.settled + k.a FROM unnest($1::bigint[], $2::numeric[]) k(i, a) WHERE d.id = k.i", [i for i, _ in allocs], [a for _, a in allocs])
        await w.db.execute("UPDATE cash SET used = used + $2 WHERE id = $1", cash, used)


async def release(w: Work, cash: int):
    """取消这笔钱的全部核销，单据恢复成未结清。往来单位要先锁好。"""
    rows = await w.db.fetch("DELETE FROM alloc WHERE cash = $1 RETURNING doc, amount", cash)
    if rows:
        await w.db.execute("UPDATE doc d SET settled = d.settled - k.a FROM unnest($1::bigint[], $2::numeric[]) k(i, a) WHERE d.id = k.i", [r["doc"] for r in rows], [r["amount"] for r in rows])
        await w.db.execute("UPDATE cash SET used = 0 WHERE id = $1", cash)
    return len(rows)


async def void_cash(w: Work, ref: int, *, by_doc=False):
    c = await w.db.fetchrow("SELECT party FROM cash WHERE id = $1", ref)
    if c is None:
        raise Stop(404, "找不到这张单")
    await lock_party(w, c["party"])
    c = await w.db.fetchrow("SELECT * FROM cash WHERE id = $1 FOR NO KEY UPDATE", ref)
    if c["status"] == "void":
        return c
    if c["doc"] and not by_doc:
        no = await w.db.fetchval("SELECT no FROM doc WHERE id = $1", c["doc"])
        raise Stop(409, f"这笔钱是跟着 {no} 一起收付的，请对那张单反审核")
    check_day(w, c["date"])
    k = CASHES[c["type"]]
    await release(w, ref)
    if k.party:
        await move_party(w, c["party"], -(c["amount"] + c["discount"]) * k.owe, c["type"], c["date"], cash=ref, undo=True)
    for f in await w.db.fetch("SELECT fund, amount FROM cash_fund WHERE cash = $1 ORDER BY fund", ref):
        await move_fund(w, f["fund"], -f["amount"], c["type"], c["date"], cash=ref, undo=True)
    await w.db.execute("UPDATE cash SET status = 'void' WHERE id = $1", ref)
    if not by_doc:
        await w.log("作废" + k.name, c["no"])
    return c
