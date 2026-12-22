"""货单接口：开单、修改、审核、反审核、作废、查询、转单。"""
import datetime as dt
import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from . import attachments, directory, engine, kit_sales, tracking
from .customer_prices import tier_prices_for_doc
from .auth import route
from .db import Args, Work
from .report_scope import DOC_HANDLERS, DOC_MAKER, MEMBERS, mine, person_filter
from .rules import CASHES, CENT, DOCS, STOCK_IN_REASONS, STOCK_OUT_REASONS, TURNS, ZERO, Stop, cents, rounded, spread, unit_price

router = APIRouter(prefix="/api")
Qty = Annotated[Decimal, Field(ge=0, max_digits=17, decimal_places=8)]
Price = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=8)]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
Key = Annotated[str, Field(min_length=8, max_length=64)]
Serials = list[Annotated[str, Field(min_length=1, max_length=100)]]
HIDE = ("tax","deposit","points","redeem","paid_fund","paid_fund_name","goods", "discount", "fee", "total", "paid", "settled", "cost", "open")
FULL = Decimal(100)         # 不打折


class ExpenseIn(BaseModel):
    item: int
    fund: int
    amount: Money
    note: str = Field("", max_length=200)


class LineIn(BaseModel):
    bundle: str = Field("", max_length=60)
    tax_rate: Decimal | None = Field(None, ge=0, le=100, decimal_places=4)
    tax_included: bool | None = None
    warehouse: int | None = None
    batch: str = Field("", max_length=80)
    made: dt.date | None = None
    expires: dt.date | None = None
    serials: Serials = Field([], max_length=1000)
    secondary: Qty = ZERO
    output: bool = False
    weight: Qty | None = None
    product: int
    unit: str = ""
    qty: Qty
    price: Price = ZERO
    rate: Annotated[Decimal, Field(ge=0, le=100, decimal_places=4)] = FULL
    gift: bool = False
    note: str = Field(default="", max_length=200)
    src_line: int | None = None
    previous: int | None = Field(None, ge=1, le=500)  # 编辑前在这张草稿中的行号
    ago: Annotated[float, Field(ge=0, le=1e9)] = 0  # 盘点：这个数是多少秒以前数的。只传过了多久，手机时间不准也不要紧


class DocIn(BaseModel):
    invoice: str = Field("",max_length=200)
    attachments: list[int] = Field([],max_length=9)
    price_level: Literal["","trade","retail"] = ""
    delivery: str = Field("", max_length=200)
    redeem: Money = ZERO
    deposit: Money | None = None
    expenses: list[ExpenseIn] | None = Field(None,max_length=30)
    key: Key
    type: str
    date: dt.date | None = None
    party: int | None = None
    warehouse: int | None = None
    to_warehouse: int | None = None
    salesman: int | None = None
    prepared_by: int | None = Field(None, gt=0)
    lines: list[LineIn] = Field(min_length=1, max_length=500)
    kits: list[kit_sales.KitGroup] = Field(default_factory=list, max_length=500)
    discount: Money = ZERO
    fee: Money = ZERO
    paid: Money = ZERO
    paid_fund: int | None = None
    src: int | None = None
    reason: str = Field(default="", max_length=20)
    address: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=500)
    approve: bool = False
    version: int | None = None


def digest(body: BaseModel, *, omit=(), omit_line=()) -> str:
    """内容摘要，用来分清是网络断了重试，还是改过内容又提交。"""
    exclude = dict.fromkeys(("key", *omit), True)
    exclude["lines"] = {"__all__": {"ago", *omit_line}}
    if not getattr(body, "kits", None):
        exclude["kits"] = True  # 保持无套餐的原有货单和小票摘要不变
    return hashlib.blake2b(body.model_dump_json(exclude=exclude).encode(), digest_size=8).hexdigest()


def same_doc(stored: str, mark: str, body: DocIn | None) -> bool:
    """兼容升级前已写入的货单和小票。请求带有任何新增字段时不能走旧格式。"""
    if stored == mark:
        return True
    head = {"invoice", "attachments", "price_level", "delivery", "redeem", "deposit", "expenses", "prepared_by"}
    line = {"bundle", "tax_rate", "tax_included", "warehouse", "batch", "made", "expires", "serials",
            "secondary", "output", "weight", "previous"}
    if body is None or head & body.model_fields_set or any(line & x.model_fields_set for x in body.lines):
        return False
    return stored == digest(body, omit=head, omit_line=line)


def again(seen, mark: str, body: DocIn | None = None) -> dict:
    """同一个编号又来了：内容一样就告诉他已经存好；内容改过就不能这么说，让他去那张单上改。"""
    if not seen:
        raise Stop(409,"操作编号重复，请核对已保存的记录")
    if not same_doc(seen["hash"], mark, body):
        raise Stop(409, f"刚才那次已经保存成 {seen['no']}，这次改的内容没有存进去，请在那张单上改", code="repeated", id=seen["id"], no=seen["no"])
    return {"id": seen["id"], "no": seen["no"], "status": seen["status"], "repeated": True}


def secret(type: str) -> bool:
    """进货类的价格就是成本。"""
    return DOCS[type].module == "buy" or DOCS[type].module == "stock"


def blind(w: Work, type: str) -> bool:
    """没有成本权限的人看不到也填不了这种单的价格。"""
    return not w.cost and secret(type)


# ---------- 价格 ----------

def price_like(line, factor: Decimal, digits: int) -> Decimal:
    """原单位保留当时单价，换单位至少保留原有的四位换算精度。"""
    if line["factor"] == factor:
        return line["price"]
    return rounded(line["price"] * factor / line["factor"], max(4, digits, -line["price"].normalize().as_tuple().exponent))


def price_history_allowed(w: Work, kind: str) -> bool:
    module = "buy" if kind == "purchase" else "sale"
    return w.can(module + ".view") or w.can(module + ".edit")


async def last_prices(w: Work, type: str, party: int | None, products: list[int]):
    """上次和他成交的价，折扣已经算进去。只翻他最近 1000 张单，单据再多也一样快。大单位的倍数后来改过，以前的价就不再参考。"""
    if party is None or not w.settings["price_memory"] or not price_history_allowed(w, type):
        return []
    args = Args(party, type, products, w.price_digits)
    # 成交价是获准客户的共享开单条件，原单、热销和常购排名仍按经手权限过滤。
    scope = ""
    if type == "sale":
        salesperson = f" AND (p.salesman IS NULL OR p.salesman = {args(w.account)})" if w.own else ""
        scope = f" AND EXISTS (SELECT 1 FROM party p WHERE p.id=$1 AND p.kind='customer' AND NOT p.walkin{salesperson})"
    elif w.own:
        scope = f" AND {args(w.account)} IN ({DOC_HANDLERS})"
    return await w.db.fetch(f"""SELECT DISTINCT ON (l.product, l.unit) l.product, l.unit, round(l.price * l.rate / 100, $4) AS price
        FROM (SELECT id FROM doc d WHERE party = $1 AND type = $2 AND status = 'done'{scope} ORDER BY date DESC, id DESC LIMIT 1000) d
        CROSS JOIN LATERAL (SELECT * FROM doc_line WHERE doc = d.id AND product = ANY($3) AND NOT gift AND price > 0 AND rate > 0 OFFSET 0) l      -- OFFSET 0：一张单一张单地查明细，别去扫整张明细表
        LEFT JOIN product_unit u ON u.product = l.product AND u.name = l.unit WHERE l.factor = coalesce(u.factor, 1)
        AND NOT EXISTS (SELECT 1 FROM doc_kit k WHERE k.doc=d.id AND l.n BETWEEN k.first_line AND k.last_line)
        ORDER BY l.product, l.unit, d.id DESC""", *args.values)


@dataclass
class Origin:
    """从哪张单转来：它的行，和还没带走的优惠、运费、货值。"""
    lines: dict[int, dict] = field(default_factory=dict)
    discount: Decimal = ZERO
    fee: Decimal = ZERO
    worth: Decimal = ZERO

    def share(self, lines: list[dict]) -> Decimal:
        """这次处理了剩下货的几成，就带走几成优惠。最后一次正好带完。"""
        worth = sum((o["amount"] * x["base"] / o["base"] for x in lines if (o := self.lines.get(x["src_line"]))), ZERO)
        return cents(self.discount * min(worth / self.worth, Decimal(1))) if self.worth else ZERO


async def rest_of(w: Work, src: int, to: str) -> dict:
    """原单还没带走的优惠、运费和货值。退货不退运费。"""
    r = await w.db.fetchrow("""SELECT greatest(d.discount - coalesce(sum(c.discount), 0), 0) AS discount, greatest(d.fee - coalesce(sum(c.fee), 0), 0) AS fee,
        (SELECT coalesce(sum(l.amount * (l.base - l.done) / l.base), 0) FROM doc_line l WHERE l.doc = d.id) AS worth
        FROM doc d LEFT JOIN doc c ON c.src = d.id AND c.status = 'done' WHERE d.id = $1 GROUP BY d.id, d.discount, d.fee""", src)
    return dict(r) | ({"fee": ZERO} if to.endswith("_return") else {})


async def origin_of(w: Work, b: DocIn, old) -> Origin:
    """核对原单：种类、客户、每一行都要对得上。有原单的退货单只能退原单里的货，不然同一件货能退两次。"""
    if old and old["src"] and old["src"] != b.src:
        # 旧草稿原单被撤权时，不能借清空或替换来源绕开原单校验。
        previous = await w.db.fetchrow("SELECT type, maker, prepared_by, salesman FROM doc WHERE id=$1", old["src"])
        if not previous or not mine(w, previous):
            raise Stop(403, "原单不在你的范围内")
        w.need(DOCS[previous["type"]].module + ".view")
    if b.src is None:
        return Origin()
    d = await w.db.fetchrow("SELECT no, type, party, maker, prepared_by, salesman, warehouse FROM doc WHERE id = $1", b.src)
    if d is None or b.type not in TURNS.get(d["type"], ()) or d["party"] != b.party:
        raise Stop(409, "原单和这张单对不上")
    w.need(DOCS[d["type"]].module + ".view")
    if not mine(w, d):
        raise Stop(403, "原单不是你经手的")
    await engine.check_source_range(w, b.src, d["warehouse"])
    lines = {r["n"]: dict(r) for r in await w.db.fetch("SELECT n, product, unit, factor, price, rate, gift, qty, base, done, amount, tracking, tax_rate, tax_included, bundle FROM doc_line WHERE doc = $1", b.src)}
    for n, x in enumerate(b.lines, 1):
        if x.src_line is None and b.type.endswith("_return"):
            raise Stop(409, f"第 {n} 行不是原单 {d['no']} 里的货。要退别的货，请另开一张退货单")
        if x.src_line is not None and (x.src_line not in lines or lines[x.src_line]["product"] != x.product):
            raise Stop(409, f"第 {n} 行和原单 {d['no']} 对不上")
    return Origin(lines, **await rest_of(w, b.src, b.type))


# ---------- 核对一张单 ----------

async def preparer(w: Work, b: DocIn, old):
    """委托制单改变制单归属与职员查看范围，保留实际录入人、审核人和操作日志。"""
    actor = old["maker"] if old else w.account
    current = old["prepared_by"] if old else None
    if "prepared_by" not in b.model_fields_set:
        return current
    target = None if b.prepared_by == actor else b.prepared_by
    if target == current:
        return current
    if not w.settings.get("choose_preparer") or w.own:
        raise Stop(403, "当前不可指定其他制单人")
    w.need("doc.assign")
    await directory.check_person(w, target)
    return target


async def build(w: Work, b: DocIn, old=None, *, retail_refunds=None) -> tuple[dict, list[dict]]:
    """核对一张单的内容，算出每行金额和合计。价格、单位都以服务器上的资料为准。old 是正在修改的草稿。"""
    k = DOCS[b.type]
    day = b.date or (old["date"] if old else w.today)
    if day > w.today + dt.timedelta(days=1):
        raise Stop(422, "单据日期不能是将来")
    engine.check_day(w, day)
    party = None
    if k.party:
        party = await w.db.fetchrow("SELECT id, kind, name, active, salesman, is_default, walkin, profile, level FROM party WHERE id = $1", b.party)
        if party is None or party["kind"] != k.party:
            raise Stop(422, "请选择" + ("客户" if k.party == "customer" else "供应商"))
        if not party["active"]:
            raise Stop(409, f"{party['name']} 已停用")
        if w.own and k.party == "customer" and party["salesman"] not in (None, w.account):
            raise Stop(403, "这个客户不归你管")
    for i in {b.warehouse, b.to_warehouse if b.type == "transfer" else None} - {None}:
        if not await w.db.fetchval("SELECT active FROM warehouse WHERE id = $1", i):
            raise Stop(422, "仓库不存在或已停用")
    if b.warehouse is None:
        raise Stop(422, "请选择仓库")
    w.in_warehouse(b.warehouse)        # 调拨只看调出的仓库：可以把自己仓的货调给别的仓，不能去别的仓拿
    if b.type == "transfer" and (b.to_warehouse is None or b.to_warehouse == b.warehouse):
        raise Stop(422, "调出和调入要选两个不同的仓库")
    if b.type == "transfer":
        w.allowed("transfer", b.warehouse, b.to_warehouse)
    reasons = {"stock_in": STOCK_IN_REASONS, "stock_out": STOCK_OUT_REASONS}.get(b.type)
    if reasons and b.reason not in reasons:
        raise Stop(422, "请选择出入库类型")

    await tracking.check_lines(w, b)
    origin = await origin_of(w, b, old)
    lines = await build_lines(w, b, old, origin, party)
    goods, share = sum((x["amount"] for x in lines), ZERO), origin.share(lines)
    if not k.party:
        discount = fee = ZERO
    elif blind(w, b.type):             # 看不到价格的人改数量，别人填好的优惠和运费不能丢
        discount, fee = (old["discount"], old["fee"]) if old else (share, origin.fee)
        discount = min(discount, goods + fee)
    else:
        discount, fee = b.discount, b.fee
    total = goods - discount + fee
    if total < 0:
        raise Stop(422, "优惠不能比货款还多")
    if b.type == "sale_return" and b.src and retail_refunds is None:
        if await w.db.fetchval("SELECT 1 FROM retail_ticket WHERE doc=$1 AND kind='sale'", b.src):
            raise Stop(409, "这张单是零售小票，请到零售退货办理")
    if k.module == "sale" and retail_refunds is None:
        check_discount(w, b, old, lines, goods, discount, fee, share)
    paid, fund = await check_paid(w, b, old, party, total)
    head = {"date": day, "party": b.party if k.party else None, "warehouse": b.warehouse, "to_warehouse": b.to_warehouse if b.type == "transfer" else None,
            "salesman": b.salesman or (party["salesman"] if party and k.module == "sale" else None) or (w.account if k.module == "sale" else None),
            "goods": goods, "discount": discount, "fee": fee, "total": total, "paid": paid, "paid_fund": fund if paid else None,
            "src": b.src, "reason": b.reason, "address": b.address, "note": b.note}
    head["store"] = await w.db.fetchval("SELECT store FROM warehouse WHERE id=$1", b.warehouse)
    head["prepared_by"] = await preparer(w, b, old)
    head["line_warehouses"] = sorted({x["warehouse"] for x in lines if x.get("warehouse") and x["warehouse"] != b.warehouse})
    await directory.check_person(w,head["salesman"])
    if b.type in ("sale", "sale_order") and party and not head["address"] and not old:
        head["address"] = next((a["address"] for a in party["profile"].get("addresses",[]) if a.get("default")), "")
    await trade_fields(w, b, old, head, lines)
    if retail_refunds is not None:
        # 小票的每行都按原单剩余含税净额退，末次退清税额尾差。
        for line, refund in zip(lines, retail_refunds, strict=True):
            line["tax"] = refund.tax
        head["tax"] = sum((x.tax for x in retail_refunds), ZERO)
    head["price_auto"] = not b.price_level
    if k.module=="sale" and not b.price_level:
        head["price_level"] = party["level"]
    return head, lines


async def trade_fields(w, b, old, head, lines):
    if b.expenses is None or (blind(w, b.type) and not b.expenses):
        expenses = old["expenses"] if old else []
    else:
        expenses = [x.model_dump(mode="json") for x in b.expenses]
    if expenses or old and old["expenses"]:
        if b.type not in ("sale", "purchase"):
            raise Stop(422, "实际支出只能在进货和销售单登记")
        if not old or old["expenses"] != expenses:
            w.need("cash.edit")
            w.need_cost()
        valid_funds = {f[0] for f in await w.db.fetch("SELECT id FROM fund WHERE active")}
        valid_items = {i[0] for i in await w.db.fetch("SELECT id FROM cash_item WHERE active AND kind='expense'")}
        if any(x["fund"] not in valid_funds or x["item"] not in valid_items or Decimal(x["amount"]) <= 0 for x in expenses):
            raise Stop(422, "支出请选择有效账户、费用项目，并填写正数金额")
    expense = sum((Decimal(x["amount"]) for x in expenses), ZERO)
    deposit = old["deposit"] if old and blind(w, b.type) else b.deposit
    if deposit is not None and (not b.src or b.type not in ("sale", "purchase")):
        raise Stop(422, "只能抵扣原订单定金")
    if b.redeem and (b.type != "sale" or not w.settings.get("wallet_enabled")):
        raise Stop(422, "请先开启销售储值抵扣")
    if b.type.endswith("_order") and head["paid"] > head["total"]:
        raise Stop(422, "定金不能超过订单总计")
    if (b.redeem or deposit is not None) and head["paid"] + b.redeem + (deposit or ZERO) > head["total"]:
        raise Stop(422, "定金、余额抵扣及实收实付之和不能超过总计")
    amounts = [x["amount"] for x in lines]
    for x, discount, share in zip(lines, spread(head["discount"], amounts), spread(expense, amounts)):
        x["expense"] = share
        x["tax"] = cents(max(ZERO, x["amount"] - discount) * x["tax_rate"] / (100 + x["tax_rate"]))
    head.update(
        deposit=deposit,
        redeem=b.redeem,
        expenses=expenses,
        accounts=sorted({x["fund"] for x in expenses} | ({head["paid_fund"]} if head["paid_fund"] else set())),
        tax=sum((l["tax"] for l in lines), ZERO),
        expense=expense,
        invoice=b.invoice,
        attachments=b.attachments,
        delivery=b.delivery,
        price_level=b.price_level,
    )


def line_tax(w, b, x, o, was):
    side = DOCS[b.type].module
    if side not in ("sale", "buy"):
        return ZERO, False
    prefix = "sale" if side == "sale" else "purchase"
    mode = w.settings.get(prefix + "_tax", "off")
    preset = Decimal(str(w.settings.get(prefix + "_rate", 0))) if mode != "off" else ZERO
    original = o or was
    if original:
        preset, mode = original["tax_rate"], "gross" if original["tax_included"] else "net"
    rate = x.tax_rate if x.tax_rate is not None else preset
    included = x.tax_included if x.tax_included is not None else mode == "gross"
    if blind(w, b.type):
        return preset, mode == "gross"
    if not w.can("price.edit") and (rate != preset or rate and included != (mode == "gross")):
        raise Stop(403, "没有改价权限，不能变更税率或含税方式")
    if w.settings.get(prefix + "_tax", "off") == "off" and rate and (
        not original or rate != preset or included != original["tax_included"]
    ):
        raise Stop(422, "请先在系统参数启用税率")
    return rate, included


def line_amount(qty, price, rate, tax_rate, tax_included):
    amount = cents(qty * price * rate / 100)
    return amount + cents(amount * tax_rate / 100) if tax_rate and not tax_included else amount


async def build_lines(w: Work, b: DocIn, old, origin: Origin, party=None) -> list[dict]:
    k, ids = DOCS[b.type], sorted({x.product for x in b.lines})
    goods = {r["id"]: r for r in await w.db.fetch("SELECT * FROM product WHERE id = ANY($1)", ids)}
    units = {(r["product"], r["name"]): r for r in await w.db.fetch("SELECT * FROM product_unit WHERE product = ANY($1)", ids)}
    verified = await kit_sales.validate(w, b)
    check_tiers = not w.can("price.edit") or any(x.price != round(x.price, w.price_digits) for x in b.lines)
    tiers = await tier_prices_for_doc(w, party, goods, units) if k.module == "sale" and check_tiers else {}
    last = (
        {(r["product"], r["unit"]): r["price"] for r in await last_prices(w, "sale", b.party, ids)}
        if k.module == "sale" and not w.can("price.edit")
        else {}
    )
    drafted = defaultdict(list)  # 草稿里原来的价：改数量的人没有改价权限，就沿用它
    for r in (
        await w.db.fetch(
            "SELECT n, src_line, product, unit, factor, price, rate, gift, qty, base, tax_rate, tax_included FROM doc_line l WHERE doc = $1 "
            "AND NOT EXISTS (SELECT 1 FROM doc_kit k WHERE k.doc=$1 AND l.n BETWEEN k.first_line AND k.last_line) ORDER BY n",
            old["id"],
        )
        if old and (k.module != "sale" or old["party"] == b.party)
        else []
    ):
        drafted[r["product"], r["gift"]].append(r)
    if b.type == "count" and len({(x.product, x.batch.strip()) for x in b.lines}) != len(b.lines):
        raise Stop(422, "盘点单同一商品同一批号只能有一行")
    out, seen = [], set()
    for n, x in enumerate(b.lines, 1):
        p, o = goods.get(x.product), origin.lines.get(x.src_line)
        if p is None:
            raise Stop(422, f"第 {n} 行的商品不存在")
        if not p["active"]:
            raise Stop(409, f"{p['name']} 已停用")
        unit = x.unit or p["unit"]
        u = None if unit == p["unit"] else units.get((x.product, unit))
        if o and o["unit"] == unit:  # 原单开出以后改过倍数的，还按原单那时候的算
            factor = o["factor"]
        elif unit == p["unit"] or u:
            factor = u["factor"] if u else Decimal(1)
        else:
            raise Stop(422, f"{p['name']} 没有“{unit}”这个单位")
        if x.qty <= 0 and b.type != "count":
            raise Stop(422, f"{p['name']} 的数量要大于 0")
        same = drafted[x.product, x.gift]
        # 同一商品可以分多行不同价。优先按原行匹配；旧客户端按来源、单位和当时价格依次匹配。
        was = None
        if same:
            if x.previous is not None:
                was = next((r for r in same if r["n"] == x.previous), None)
            else:
                was = max(same, key=lambda r: (r["src_line"] == x.src_line, r["unit"] == unit,
                          r["price"] == x.price and r["rate"] == x.rate, r["tax_rate"] == x.tax_rate, r["n"] == n))
            if was:
                same.remove(was)
        # 收紧小数位不重写原单。继续草稿、转单或退完尾数时，只有原值才能例外。
        prior = [r for r in (o, was) if r]
        kept = next((r for r in prior if r["factor"] == factor and r["qty"] == x.qty), None)
        rest = o and x.qty * factor == o["base"] - o["done"]
        # 已核验的套餐按整组分摊，等级价也可能比当前手工输入精度更细。
        tier = tiers.get((x.product, unit))
        exact_tier = tier and (x.price, x.rate) == (tier["price"], tier["rate"])
        if n not in verified and x.qty != round(x.qty, w.qty_digits) and not kept and not rest:
            raise Stop(422, f"第 {n} 行数量最多 {w.qty_digits} 位小数")
        if (n not in verified and not exact_tier and x.price != round(x.price, w.price_digits)
                and not any(x.price == price_like(r, factor, w.price_digits) for r in prior)):
            raise Stop(422, f"第 {n} 行单价最多 {w.price_digits} 位小数")
        if kept:
            base = kept["base"]
        elif rest:
            base = o["base"] - o["done"]
        else:
            base = rounded(x.qty * factor, max(6, w.qty_digits))
        if not base and b.type != "count":
            raise Stop(422, "换算成基本单位后数量太小")
        if o and b.type.endswith("_return") and not x.batch and o["tracking"].get("serialized"):
            x = x.model_copy(update={"batch": o["tracking"]["batch"]})
        if x.gift and not w.settings.get("gifts", True) and not o and not was:
            raise Stop(422, "未开启赠品")
        tracking_info = tracking.validate(w, b, p, x, base, seen)
        price, rate, floor = price_of(w, b, x, p, u, factor, base, o, was, last.get((x.product, unit)), tier, in_kit=n in verified)
        tax_rate, tax_included = line_tax(w, b, x, o, was)
        amount = line_amount(x.qty, price, rate, tax_rate, tax_included)
        above = b.type in ("sale", "sale_order") and w.settings.get("above_buy") and not x.gift
        out.append(
            {
                "n": n,
                "bundle": verified[n][1] if n in verified else o["bundle"] if o else x.bundle.strip(),
                "tax_rate": tax_rate,
                "tax_included": tax_included,
                "warehouse": x.warehouse or b.warehouse,
                "secondary": x.secondary,
                "tracking": tracking_info,
                "weight": x.weight if x.weight is not None else base,
                "output": x.output,
                "product": x.product,
                "name": p["name"],
                "spec": p["spec"],
                "unit": unit,
                "factor": factor,
                "qty": x.qty,
                "base": base,
                "price": price,
                "rate": rate,
                "amount": amount,
                "gift": x.gift,
                "book": None,
                "counted_at": None,
                "src_line": x.src_line if origin.lines else None,
                "note": verified[n][0] if n in verified else x.note,
                "floor": floor * x.qty,
                "buy_floor": cents(base * p["buy_price"]) if above else ZERO,
            }
        )
    if b.type == "count":
        now = await w.db.fetchval("SELECT now()")
        for x, i in zip(out, b.lines):
            x["counted_at"] = now - dt.timedelta(seconds=i.ago)
        await engine.book_then(w, b.warehouse, out)
    return out


def price_of(w: Work, b: DocIn, x: LineIn, p, u, factor: Decimal, base: Decimal, o, was, last, tier=None, *, in_kit=False) -> tuple[Decimal, Decimal, Decimal]:
    """这一行按什么价、打几折，以及单价最低能到多少。o 是原单的那一行，was 是草稿里原来的那一行。"""
    if b.type in ("transfer", "stock_out", "count", *tracking.CONVERSIONS):
        return ZERO, FULL, ZERO
    if blind(w, b.type):
        like = was or o
        return (ZERO, FULL, ZERO) if x.gift else (price_like(like, factor, w.price_digits), like["rate"], ZERO) if like else (unit_price(p, u, "buy_price", w.price_digits), FULL, ZERO)
    if DOCS[b.type].module != "sale":
        return (ZERO, FULL, ZERO) if x.gift else (x.price, x.rate, ZERO)
    free, back = w.can("price.edit"), b.type == "sale_return"
    if x.gift:
        if not (free or back or (o and o["gift"]) or (was and base <= was["base"])):
            raise Stop(403, f"{p['name']} 不能设成赠品，你没有给优惠的权限")
        return ZERO, FULL, ZERO
    agreed = [(price_like(r, factor, w.price_digits), r["rate"]) for r in (o, was) if r and not r["gift"]]        # 原单和草稿上的价，是有权限的人定过的
    listed = [v for f in ("trade_price", "retail_price") if (v := unit_price(p, u, f, w.price_digits))]
    if in_kit:
        usual = [(x.price, x.rate)]  # 整套已通过服务端重新分摊，仍检查最低售价和整单优惠
    elif back and o:
        usual = agreed[:1]                                                                        # 按原单退货，只能按当时卖的价退
    elif tier is not None:
        usual = agreed + [(tier["price"], tier["rate"])]
    else:
        usual = agreed + [(v, FULL) for v in (*listed, last)]
    if not free and (listed or o or tier is not None) and (x.price, x.rate) not in usual:
        raise Stop(403, f"{p['name']} 的价格和{'原单' if back and o else '客户等级价' if tier is not None else '资料里'}不一样，你没有改价的权限")
    floor = ZERO
    if p["min_price"] and not back and not w.can("price.low"):
        floor = min([p["min_price"] * factor, *(v * r / 100 for v, r in agreed)])
        if x.price * x.rate / 100 < floor:
            raise Stop(409, f"{p['name']} 低于最低售价", code="low")
    return x.price, x.rate, floor


def check_discount(w: Work, b: DocIn, old, lines, goods, discount, fee, share):
    """整单优惠也是降价：没有改价权限的人，只能照原单的优惠来，再抹掉不到 1 元的零头。"""
    free = w.can("price.edit")
    if b.type == "sale_return":
        if not free and discount + CENT < share:
            raise Stop(403, f"原单优惠过，这次退的钱要扣掉 {engine.yuan(share)}")
        if not free and fee > (old["fee"] if old else ZERO):
            raise Stop(403, "你没有改价的权限，退货单不能加其他费用")
        return
    if old and old["goods"]:
        share = max(share, cents(old["discount"] * min(goods / old["goods"], Decimal(1))))
    if w.settings.get("above_buy"):
        cuts = spread(discount, [x["amount"] for x in lines])
        if any(x["amount"] - cut < x["buy_floor"] for x, cut in zip(lines, cuts)):
            raise Stop(409, "售价低于企业允许的下限")
    rounding = max(goods - share + fee, ZERO) % 1
    extra = discount - share - rounding
    if extra > CENT and not free:
        raise Stop(403, "你没有给优惠的权限，只能抹掉不到 1 元的零头")
    if extra > 0 and goods:
        # 允许沿用已授权的原优惠。再次加优惠时按累计金额校验，不能靠多次存草稿逐步压低售价。
        cut = discount - rounding
        low = next((x for x in lines if x["amount"] * (goods - cut) / goods + CENT < x["floor"]), None)
        if low:
            raise Stop(409, f"优惠以后，{low['name']} 低于最低售价", code="low")


async def check_paid(w: Work, b: DocIn, old, party, total: Decimal) -> tuple[Decimal, int | None]:
    """开单时当场收付的钱。退款不能超过退货金额；没有收付款权限的人，收款也不能超过这张单。"""
    k, was = DOCS[b.type], old["paid"] if old else ZERO
    if not k.pays:
        return ZERO, None
    if blind(w, b.type):
        return (min(was, total) if k.owe < 0 else was), old["paid_fund"] if old else None
    if b.paid != was and k.module != "sale" and not w.can("cash.edit"):
        raise Stop(403, "你没有登记付款的权限")
    if b.paid > total:
        if k.owe < 0:
            raise Stop(422, "退的钱不能比这张退货单多")
        if k.party == "customer" and party["walkin"]:
            raise Stop(422, "散客收的钱不能比这张单多")
        if b.paid != was and not w.can("cash.edit"):
            raise Stop(403, "收的钱不能比这张单多，多收的请让有收付款权限的人来记")
    if not b.paid:
        return ZERO, None
    if k.owe < 0 and b.src:
        owing = await w.db.fetchval("SELECT total-settled FROM doc WHERE id=$1", b.src)
        if b.paid > max(ZERO, total - owing):
            raise Stop(422, "退货须先抵原单欠款，实退不能超过剩余应退金额")
    fund = b.paid_fund
    if not w.can("cash.edit") and k.module == "buy":
        fund = old["paid_fund"]
    actual = await w.db.fetchval(
        "SELECT id FROM fund WHERE active AND ($1::bigint IS NULL OR id=$1) ORDER BY is_default DESC, id LIMIT 1", fund
    )
    if actual is None:
        raise Stop(422, "资金账户不存在或已停用")
    return b.paid, actual


async def put_lines(w: Work, ref: int, lines: list[dict]):
    cols = (
        "n",
        "product",
        "name",
        "spec",
        "unit",
        "factor",
        "qty",
        "base",
        "price",
        "rate",
        "amount",
        "gift",
        "book",
        "counted_at",
        "src_line",
        "note",
        "warehouse",
        "secondary",
        "output",
        "weight",
        "tracking",
        "tax_rate",
        "tax_included",
        "tax",
        "expense",
        "bundle",
    )
    await w.db.execute(
        f"""INSERT INTO doc_line(company, doc, {", ".join(cols)}) SELECT $1, $2, * FROM unnest($3::int[], $4::bigint[], $5::text[], $6::text[], $7::text[], $8::numeric[],
        $9::numeric[], $10::numeric[], $11::numeric[], $12::numeric[], $13::numeric[], $14::boolean[], $15::numeric[], $16::timestamptz[], $17::int[], $18::text[],
        $19::bigint[], $20::numeric[], $21::boolean[], $22::numeric[],  $23::jsonb[], $24::numeric[], $25::boolean[], $26::numeric[], $27::numeric[], $28::text[])""",
        w.company,
        ref,
        *[[x[c] for x in lines] for c in cols],
    )


def may_approve(w: Work, type: str) -> bool:
    """开了“保存就生效”，会开单的人保存时直接审核；关掉以后只有能审核的人才行。"""
    m = DOCS[type].module
    policy = w.settings.get(type + "_review", "default")
    auto = w.settings["auto_approve"] if policy == "default" else policy == "auto"
    return w.can(m + ".approve") or (auto and w.can(m + ".edit"))


def open_type(type: str):
    if type not in DOCS or type == "debt":
        raise Stop(422, "没有这种单据")
    return DOCS[type]


@route(router, "POST", "/docs")
async def create(w: Work, body: DocIn):
    return await save_new(w, body)


async def prior_doc(w: Work, body: DocIn):
    # 只重放本人同类单据，冲突时也不泄露其他岗位的编号。
    return await w.db.fetchrow(
        "SELECT id, no, status, hash FROM doc WHERE key=$1 AND maker=$2 AND type=$3",
        body.key, w.account, body.type,
    )


async def save_new(w: Work, body: DocIn, *, retail_refunds=None):
    """原单退款金额只由零售服务核定，普通开单不能指定。"""
    k = open_type(body.type)
    w.need(k.module + ".edit")
    w.check_count(body.type, body.warehouse)
    mark = digest(body)
    seen = await prior_doc(w, body)
    if seen:
        return again(seen, mark, body)
    head, lines = await build(w, body, retail_refunds=retail_refunds)
    if body.approve and head["party"]:
        await engine.lock_party(w, head["party"])
    ref = await w.db.fetchval("SELECT business_id()")
    series = body.type
    if series in ("sale","sale_return") and head["price_level"]=="retail" and series+"_retail" in w.settings.get("numbers",{}):
        series+="_retail"
    no = await engine.next_no(w, series, k.prefix, head["date"],head["party"])
    cols = list(head)
    made = await w.db.fetchval(f"INSERT INTO doc(company, id, type, no, key, hash, maker, {', '.join(cols)}) VALUES ($1, $2, $3, $4, $5, $6, $7, {', '.join(f'${i + 8}' for i in range(len(cols)))}) ON CONFLICT (company, edition, key) DO NOTHING RETURNING id",
                               w.company, ref, body.type, no, body.key, mark, w.account, *head.values())
    if made is None:          # 同一个编号两次请求同时到，另一次先写好了
        return again(await prior_doc(w, body), mark, body)
    await attachments.link(w,body.attachments,k.module,ref)
    await put_lines(w, ref, lines)
    if body.kits:
        await kit_sales.save(w, ref, body.kits)
    info = [f"合计 {engine.yuan(head['total'])}"] if k.party else []
    if head["prepared_by"]:
        info.append(f"制单职员 #{head['prepared_by']}")
    await w.log("新开" + k.name, no, "，".join(info), secret(body.type))
    if body.approve:
        if not may_approve(w, body.type):
            raise Stop(403, "你没有审核的权限，请先存草稿")
        await engine.approve(w, ref, retail_refunds=[x.net for x in retail_refunds] if retail_refunds else None)
    return {"id": ref, "no": no, "status": "done" if body.approve else "draft"}


@route(router, "PUT", "/docs/{ref}")
async def update(w: Work, ref: int, body: DocIn):
    d = await engine.lock_doc(w, ref, body.party)
    k = open_type(d["type"])
    w.need(k.module + ".edit")
    w.check_count(d["type"], d["warehouse"])
    w.check_count(body.type, body.warehouse)
    if not mine(w, d):
        raise Stop(403, "这张单不是你经手的")
    if await w.db.fetchval("SELECT 1 FROM retail_ticket WHERE doc=$1", ref):
        raise Stop(409, "零售和兑换单据不能直接改，请作废后重新开单")
    if body.type != d["type"]:
        raise Stop(422, "单据种类不能改")
    mark = digest(body)
    if (body.version or d["version"]) < d["version"] and same_doc(d["hash"], mark, body):        # 上一次其实存好了，只是没收到回复
        return {"id": ref, "no": d["no"], "status": d["status"], "repeated": True}
    if d["status"] != "draft":
        raise Stop(409, "已审核的单不能改，要先反审核" if d["status"] == "done" else "这张单已作废")
    if body.version is not None and body.version != d["version"]:
        raise Stop(409, "这张单刚被别人改过，请刷新后再改", code="stale")
    engine.check_day(w, d["date"])
    head, lines = await build(w, body, d)
    head["hash"] = mark
    sets = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(head))
    await w.db.execute(f"UPDATE doc SET {sets}, version = version + 1 WHERE id = $1", ref, *head.values())
    await w.db.execute("DELETE FROM doc_line WHERE doc = $1", ref)
    await attachments.link(w,body.attachments,k.module,ref)
    await put_lines(w, ref, lines)
    if body.type == "sale":
        await kit_sales.save(w, ref, body.kits, replacing=True)
    info = []
    if d["total"] != head["total"]:
        info.append(f"合计 {engine.yuan(d['total'])} → {engine.yuan(head['total'])}")
    if d["prepared_by"] != head["prepared_by"]:
        info.append(f"制单职员 #{d['prepared_by'] or d['maker']} → #{head['prepared_by'] or d['maker']}")
    await w.log("修改" + k.name, d["no"], "，".join(info), secret(d["type"]))
    if body.approve:
        if not may_approve(w, d["type"]):
            raise Stop(403, "你没有审核的权限，请先存草稿")
        await engine.approve(w, ref)
    return {"id": ref, "no": d["no"], "status": "done" if body.approve else "draft"}


class Act(BaseModel):
    do: str


@route(router, "POST", "/docs/{ref}/act")
async def act(w: Work, ref: int, body: Act):
    d = await w.db.fetchrow("SELECT type, no, status, maker, prepared_by, salesman, warehouse, to_warehouse, closed FROM doc WHERE id = $1", ref)
    if d is None:
        raise Stop(404, "找不到这张单")
    k = open_type(d["type"])
    w.check_count(d["type"], d["warehouse"])
    if body.do == "printed":
        w.sees_warehouse(d["warehouse"], d["to_warehouse"])
    else:
        w.in_warehouse(d["warehouse"])
    w.need(k.module + (".view" if body.do == "printed" else ".edit"))
    if not mine(w, d):
        raise Stop(403, "这张单不是你经手的")
    if body.do != "printed":
        kind = await w.db.fetchval("SELECT kind FROM retail_ticket WHERE doc=$1", ref)
        if kind == "exchange":
            raise Stop(409, "请从积分兑换页操作这张单")
        if kind and body.do != "void":
            raise Stop(409, "零售已结清，要更正请先作废再重新收银")
    if body.do == "approve":
        if not may_approve(w, d["type"]):
            w.need(k.module + ".approve")
        await engine.approve(w, ref)
    elif body.do == "unapprove":
        w.need(k.module + ".approve")
        await engine.unapprove(w, ref)
    elif body.do == "void":
        if d["status"] == "done":
            w.need(k.module + ".approve")
        await engine.void_doc(w, ref)
    elif body.do in ("close", "reopen") and not k.stock and k.party:
        held = await engine.lock_doc(w, ref)
        if held["status"] != "done":
            raise Stop(409, "只有已审核的订单才能终止或恢复")
        closed = body.do == "close"
        if held["closed"] != closed:
            await w.db.execute("UPDATE doc SET closed = $2, version = version + 1 WHERE id = $1", ref, closed)
            await w.log(("终止" if closed else "恢复") + k.name, d["no"])
    elif body.do == "printed":
        await w.db.execute("UPDATE doc SET printed = printed + 1 WHERE id = $1", ref)
    else:
        raise Stop(422, "不支持这个操作")
    return await detail(w, ref)


def may_read(w: Work, d):
    """能不能看这张单。详情和按编号查单共用，免得一处收紧、另一处还露着单号。"""
    w.need(DOCS[d["type"]].module + ".view")
    w.check_count(d["type"], d["warehouse"])
    w.sees_warehouse(d["warehouse"], d["to_warehouse"])
    if not mine(w, d):
        raise Stop(403, "这张单不是你经手的")
    if d["type"] == "debt" and d["party_kind"] == "supplier":
        w.need_cost()


async def detail(w: Work, ref: int) -> dict:
    d = await w.db.fetchrow(
        f"""SELECT d.*, p.name AS party_name, p.phone AS party_phone, p.address AS party_address, p.contact AS party_contact, p.balance AS party_balance, p.kind AS party_kind, p.walkin AS party_default, wh.name AS warehouse_name,
        tw.name AS to_warehouse_name, m.name AS maker_name, actual.name AS entered_by_name, coalesce(sp.name,s.name,CASE WHEN d.salesman IS NOT NULL THEN '业务员不在当前范围' END) AS salesman_name, a.name AS approver_name, o.no AS src_no, o.type AS src_type, f.name AS paid_fund_name, d.total - d.settled AS open
        FROM doc d LEFT JOIN party p ON p.id = d.party LEFT JOIN warehouse wh ON wh.id = d.warehouse LEFT JOIN warehouse tw ON tw.id = d.to_warehouse LEFT JOIN {MEMBERS} m ON m.account = coalesce(d.prepared_by,d.maker)
        LEFT JOIN {MEMBERS} actual ON actual.account=d.maker
        LEFT JOIN {MEMBERS} s ON s.account = d.salesman LEFT JOIN salesperson sp ON sp.id=d.salesman LEFT JOIN {MEMBERS} a ON a.account = d.approver LEFT JOIN doc o ON o.id = d.src
        AND ($2::bigint IS NULL OR $2 IN (o.maker,o.prepared_by,o.salesman))
        LEFT JOIN fund f ON f.id = d.paid_fund WHERE d.id = $1""",
        ref, w.account if w.own else None,
    )
    if d is None:
        if w.warehouses is not None or w.scopes:
            raise Stop(403, "单据不存在或不在你的范围内")
        raise Stop(404, "找不到这张单")
    may_read(w, d)
    k = DOCS[d["type"]]
    lines = [
        dict(x)
        for x in await w.db.fetch(
            "SELECT l.*, extract(epoch FROM now() - l.counted_at)::float8 AS ago, p.code, p.barcode, p.image, p.attributes, p.family, p.brand, p.location, p.secondary_unit, wh.name AS warehouse_name, p.unit AS base_unit FROM doc_line l JOIN product p ON p.id = l.product LEFT JOIN warehouse wh ON wh.id=l.warehouse WHERE l.doc = $1 ORDER BY l.n",
            ref,
        )
    ]
    after = [
        dict(x)
        for x in await w.db.fetch(
            """SELECT id, type, no, date, status, total FROM doc WHERE src=$1 AND status<>'void'
            AND ($2::bigint IS NULL OR $2 IN (maker,prepared_by,salesman)) ORDER BY id""", ref, w.account if w.own else None
        )
    ]
    money = [
        dict(x)
        for x in await w.db.fetch(
            "SELECT c.id, c.type, c.no, c.date, a.amount, c.doc=$2 AS from_source FROM alloc a JOIN cash c ON c.id = a.cash WHERE a.doc = $1 ORDER BY c.id",
            ref,
            d["src"],
        )
    ]
    out = dict(d) | {
        "type_name": k.name,
        "lines": lines,
        "after": [x | {"type_name": DOCS[x["type"]].name} for x in after],
        "money": [x | {"type_name": CASHES[x["type"]].name} for x in money] if w.can("cash.view") else [],
    }
    out.pop("company"), out.pop("key"), out.pop("hash"), out.pop("accounts")
    if not w.cost:
        out.pop("cost"), out.pop("expense"), out.pop("expenses")
        for x in lines:
            x.pop("cost"), x.pop("expense")
    for x in lines:
        x.pop("company"), x.pop("doc"), x.pop("counted_at")
        x.update(x.pop("tracking"))
        if d["type"] != "transfer":
            w.in_warehouse(x["warehouse"])
    if blind(w, d["type"]):
        out["masked"] = True
        for f in HIDE:
            out.pop(f, None)
        out["money"] = []
        for x in lines:
            for f in ("price", "amount", "net", "rate", "tax", "tax_rate", "tax_included", "points"):
                x.pop(f, None)
        for x in out["after"]:
            x.pop("total", None)
    if d["type"] in ("sale", "purchase") and not out.get("masked") and out.get("src_type", "") in ("sale_order", "purchase_order"):
        out["deposit_applied"] = sum((x["amount"] for x in money if x["from_source"]), ZERO) if d["status"] == "done" else d["deposit"]
    if d["type"].endswith("_order") and not out.get("masked"):
        out["deposit_left"] = await engine.deposit_of(w, d)
    if w.partial_ledger or (w.own and d["party_default"]) or not w.debts(d["party_kind"]):
        out.pop("party_balance")
    hidden_source = d["src"] is not None and d["src_no"] is None
    if hidden_source:
        out["src"] = None
    ours = d["type"] != "debt" and (w.warehouses is None or d["warehouse"] in w.warehouses)  # 调入方能看到调拨单，但不能改
    if d["type"] == "transfer":
        # 调出可以只管起点，撤销会从终点拿货，还要能操作调入仓。门店隔离下不可见的仓库名称为空。
        ours = ours and d["warehouse_name"] is not None and d["to_warehouse_name"] is not None
        if d["status"] == "done" and w.warehouses is not None:
            ours = ours and d["to_warehouse"] in w.warehouses
    out["can"] = {
        "edit": ours and not hidden_source and d["status"] == "draft" and w.can(k.module + ".edit"),
        "approve": ours and not hidden_source and d["status"] == "draft" and may_approve(w, d["type"]),
        "unapprove": ours and not hidden_source and d["status"] == "done" and w.can(k.module + ".approve"),
        "void": ours and (not hidden_source or d["status"] == "draft") and d["status"] != "void"
        and w.can(k.module + (".approve" if d["status"] == "done" else ".edit")),
        "turn": [
            t
            for t in TURNS.get(d["type"], ())
            if d["status"] == "done" and not d["closed"] and w.can(k.module + ".edit") and any(x["done"] < x["base"] for x in lines)
        ],
    }
    if d["type"] == "sale":
        out["kits"] = await kit_sales.saved(w, ref)
    if d["type"] in ("sale", "sale_return", "stock_out"):
        ticket = await w.db.fetchval("SELECT kind FROM retail_ticket WHERE doc=$1", ref)
        if ticket:
            out["ticket_kind"] = ticket
            can = out["can"]
            can["retail_return"] = ticket == "sale" and "sale_return" in can["turn"] and may_approve(w, "sale_return")
            can["exchange"] = ticket == "exchange" and all(w.can(p) for p in ("sale.view", "sale.edit", "stock.view", "stock.edit"))
            can.update(turn=[], edit=False, approve=False, unapprove=False,
                       void=ticket != "exchange" and can["void"] and w.can("sale.edit"))
    return out


@route(router, "GET", "/docs/{ref}")
async def read(w: Work, ref: int):
    return await detail(w, ref)


@route(router, "GET", "/docs")
async def listing(
    w: Work,
    type: str,
    q: str = "",
    status: str = "",
    party: int | None = None,
    warehouse: int | None = None,
    salesman: int | None = None,
    product: int | None = None,
    since: dt.date | None = None,
    until: dt.date | None = None,
    pay: str = "",
    progress: str = "",
    reason: str = "",
    from_warehouse: int | None = None,
    to_warehouse: int | None = None,
    batch: str = "",
    serial: str = "",
    employee: int | None = None,
    store: int | None = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    size: Annotated[int, Query(ge=1, le=200)] = 20,
):
    kinds = [t for t in type.split(",") if t]
    if not kinds or any(t not in DOCS for t in kinds):
        raise Stop(422, "没有这种单据")
    for t in kinds:
        w.need(DOCS[t].module + ".view")
    a = Args(kinds)
    where = ["d.type = ANY($1)"]
    if "count" in kinds and w.stock_warehouses is not None:
        where.append(f"(d.type <> 'count' OR d.warehouse=ANY({a(w.stock_warehouses)}))")
    if status:
        where.append(f"d.status = {a(status)}")
    else:
        where.append("d.status <> 'void'")
    if q := q.strip():
        like = a(f"%{q}%")
        where.append(
            f"(d.no ILIKE {like} OR d.note ILIKE {like} OR p.name ILIKE {like} OR p.pinyin ILIKE {like} OR EXISTS (SELECT 1 FROM doc_line l WHERE l.doc = d.id AND l.name ILIKE {like}))"
        )
    if batch:
        value = a(batch)
        where.append(f"""EXISTS(SELECT FROM doc_line l WHERE l.doc=d.id AND
            (l.tracking->>'batch'={value} OR EXISTS(SELECT FROM jsonb_array_elements(l.batches) b WHERE b->>'batch'={value})))""")
    if serial:
        where.append(f"EXISTS(SELECT FROM doc_line l WHERE l.doc=d.id AND l.tracking->'serials' ? {a(serial)})")
    if salesman is not None:
        where.append(person_filter(a, "d.salesman", salesman, sales=True))
    if employee is not None:
        where.append(person_filter(a, DOC_MAKER, employee))
    for col, v in (("d.party", party), ("d.store", store)):
        if v is not None:
            where.append(f"{col} = {a(v)}")
    if warehouse is not None:
        wh = a(warehouse)
        where.append(
            f"({wh} IN (d.warehouse, d.to_warehouse) OR EXISTS (SELECT 1 FROM doc_line l WHERE l.doc=d.id AND l.warehouse={wh}))"
        )
    if reason:
        where.append(f"d.reason={a(reason)}")
    if from_warehouse is not None:
        v = a(from_warehouse)
        where.append(f"""CASE WHEN d.type IN ('assemble','disassemble') THEN
            EXISTS(SELECT FROM doc_line l WHERE l.doc=d.id AND NOT l.output AND l.warehouse={v})
            ELSE d.warehouse={v} END""")
    if to_warehouse is not None:
        v = a(to_warehouse)
        where.append(f"""CASE WHEN d.type IN ('assemble','disassemble') THEN
            EXISTS(SELECT FROM doc_line l WHERE l.doc=d.id AND l.output AND l.warehouse={v})
            ELSE d.to_warehouse={v} END""")
    if product is not None:
        where.append(f"EXISTS (SELECT 1 FROM doc_line l WHERE l.doc = d.id AND l.product = {a(product)})")
    if since:
        where.append(f"d.date >= {a(since)}")
    if until:
        where.append(f"d.date <= {a(until)}")
    if pay:
        if any(blind(w, t) for t in kinds):
            w.need_cost()
        where.append(
            {
                "open": "d.status = 'done' AND d.settled < d.total",
                "part": "d.status = 'done' AND d.settled > 0 AND d.settled < d.total",
                "paid": "d.status = 'done' AND d.settled = d.total",
            }[pay if pay in ("open", "part", "paid") else "open"]
        )
    if progress == "open":
        where.append("d.status = 'done' AND NOT d.closed AND EXISTS (SELECT 1 FROM doc_line l WHERE l.doc = d.id AND l.done < l.base)")
    if w.own:
        where.append(f"{a(w.account)} IN ({DOC_HANDLERS})")
    if w.warehouses is not None:
        allowed = a(w.warehouses)
        where.append(f"(d.warehouse IS NULL OR {allowed} && ARRAY[d.warehouse, d.to_warehouse])")
    if "debt" in kinds and not w.cost:
        where.append("(d.type <> 'debt' OR p.kind = 'customer')")
    base = f"FROM doc d LEFT JOIN party p ON p.id = d.party WHERE {' AND '.join(where)}"
    done = "" if status else " FILTER (WHERE d.status = 'done')"  # 草稿还没生效，不算进合计
    sums = await w.db.fetchrow(
        f"SELECT count(*) AS count, coalesce(sum(d.total){done}, 0) AS total, coalesce(sum(d.settled), 0) AS settled, coalesce(sum(d.cost), 0) AS cost {base}",
        *a.values,
    )
    orders = any(DOCS[t].pays and not DOCS[t].owe for t in kinds)
    rows = await w.db.fetch(
        f"""SELECT d.id, d.type, d.no, d.date, d.status, d.closed, d.party, p.name AS party_name, wh.name AS warehouse_name, tw.name AS to_warehouse_name, coalesce(sp.name,s.name,CASE WHEN d.salesman IS NOT NULL THEN '业务员不在当前范围' END) AS salesman_name, m.name AS maker_name,
        d.total, d.settled, d.paid, d.cost, d.note, d.reason, d.created_at, d.printed, x.brief, x.count AS lines, x.qty{", x.left" if orders else ""}
        FROM (SELECT d.id {base} ORDER BY d.date DESC, d.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}) pick JOIN doc d ON d.id = pick.id
        LEFT JOIN party p ON p.id = d.party LEFT JOIN warehouse wh ON wh.id = d.warehouse LEFT JOIN warehouse tw ON tw.id = d.to_warehouse LEFT JOIN {MEMBERS} s ON s.account = d.salesman LEFT JOIN salesperson sp ON sp.id=d.salesman LEFT JOIN {MEMBERS} m ON m.account = coalesce(d.prepared_by,d.maker)
        LEFT JOIN LATERAL (SELECT string_agg(l.name, '、' ORDER BY l.n) FILTER (WHERE l.n <= 3) AS brief, count(*) AS count, sum(l.base) AS qty, sum(greatest(l.base - l.done, 0)) AS left FROM doc_line l WHERE l.doc = d.id) x ON true
        ORDER BY d.date DESC, d.id DESC""",
        *a.values,
    )
    out = []
    for r in rows:
        x = dict(r) | {"type_name": DOCS[r["type"]].name}
        if not w.cost:
            x.pop("cost")
        if blind(w, r["type"]):
            for f in HIDE:
                x.pop(f, None)
        out.append(x)
    total = dict(sums)
    if not w.cost:
        total.pop("cost")
    if any(blind(w, t) for t in kinds):
        total = {"count": total["count"]}
    return {"rows": out, "page": page, "size": size, **total}


@route(router, "GET", "/docs/{ref}/turn")
async def turn(w: Work, ref: int, to: str):
    """把订单转成销售单、把销售单转成退货单：带出剩下没处理的行，人确认后再保存。"""
    d = await detail(w, ref)
    if to not in d["can"]["turn"]:
        raise Stop(409, "这张单不能这样转，可能已经全部处理完")
    hidden, lines = blind(w, to), []
    # remaining_source 会把 base 改为余量。货值要按最初基本数量分摊，不能重复带出整行原价。
    original = {r["n"]: r["base"] for r in d["lines"] if r["base"] > r["done"]}
    await engine.remaining_source(w, ref, {r["n"]: r for r in d["lines"] if r["n"] in original})
    for x in d["lines"]:
        left = x["base"] - x["done"]
        if left > 0:
            whole = left % x["factor"] == 0
            factor = x["factor"] if whole else Decimal(1)
            lines.append({"product": x["product"], "name": x["name"], "spec": x["spec"], "code": x["code"], "base_unit": x["base_unit"], "unit": x["unit"] if whole else x["base_unit"], "factor": factor, "qty": left / factor, "max": left,
                          "price": None if hidden else price_like(x, factor, w.price_digits), "rate": FULL if hidden else x["rate"], "worth": None if hidden else x["amount"] * left / original[x["n"]], "gift": x["gift"], "src_line": x["n"],
                          "bundle":x["bundle"],"tax_rate":x.get("tax_rate"),"tax_included":x.get("tax_included"),
                          "warehouse":x.get("warehouse"),"secondary":x["secondary"],
                          "batch":x["batches"][0]["batch"] if len(x["batches"]) == 1 else "",
                          "batches":x["batches"],"serials":x.get("serials",[])})
    money = {} if hidden else await rest_of(w, ref, to) | {"open": d["open"], "deposit": await engine.deposit_of(w, d)}
    return {"type": to, "src": ref, "src_no": d["no"], "party": d["party"], "party_name": d["party_name"], "walkin": d["party_default"], "warehouse": d["warehouse"], "salesman": d["salesman"], "address": d["address"], "invoice":d["invoice"],"delivery":d["delivery"],"price_level":d["price_level"], "price_auto": d["price_auto"], "lines": lines, **money}
