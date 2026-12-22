"""企业隔离：拿着别家的编号，走遍每张业务表和每个接口。

表从库里列，接口从接口说明里列，新加了没写进来就不通过。每个请求只把一个编号换成别家的，
必须被拒；再由本家用自己的编号原样发一次，必须成功，证明被拒不是因为请求本身写错了。
"""
import asyncio
import datetime as dt
import hashlib
import io
import json
import re
import secrets
import unittest
import uuid
import zipfile
from types import SimpleNamespace

import asyncpg
from openpyxl import load_workbook

from .support import DB, Client, Fail, Shop, app, check

from erp.move import tables_of  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


class Ids(SimpleNamespace):
    """一家企业里各样东西的编号。"""

    @property
    def key(self):
        return uuid.uuid4().hex

    @property
    def phone(self):
        return "139" + str(uuid.uuid4().int)[:8]


# 这些不是编号，换成别家的也没有意义
PLAIN = {"key", "phone", "today", "mark", "tier_version", "goods_version", "lots_version", "price_version", "sale_sheet", "gift_sheet", "back_sheet"}


class Used:
    """记下一个请求用到了哪些编号。"""

    def __init__(self, ids):
        self.__dict__.update(_ids=ids, names=[])

    def __getattr__(self, name):
        if name not in PLAIN and name not in self.names:
            self.names.append(name)
        return getattr(self._ids, name)


BARCODE = "690900000001"      # 两家用同一个条码，各查各的
DISCOUNT = {"base": "retail", "rate": "70", "mode": "price"}
KIT = {"sets": "1", "price_type": "retail", "version": 1, "first_line": 1, "last_line": 1}


def pair(s, name):
    """绑一台打印盒子，并让它上线。"""
    secret = secrets.token_urlsafe(32)
    ref = s.post("/print/boxes", {"name": name, "pair": f"erp2:print:{s.id}:{hashlib.sha256(secret.encode()).hexdigest()}"})["id"]
    device = Client()
    device.http.headers["Authorization"] = "Box " + secret
    device.post("/print/claim", {"company": s.id})
    return device, ref


def filled(name) -> Shop:
    """每张业务表都有数据的企业。所有名称和备注都带上企业名，别家看到一处就算漏了。"""
    s = Shop(name)
    o = s.ids = Ids(mark=name, today=s.today, company=s.id, wh=s.wh, fund=s.funds["现金"], bank=s.funds["银行卡"], owner=s.account)
    post = lambda path, **body: s.post(path, body)["id"]  # noqa: E731
    # 新开一本再换回 0 号账套：有一本归档的可以引用，又和多数企业一样都在 0 号，不会被账套那道规则顺带挡住
    for want in ({"mode": "keep"}, {"mode": "restore", "target": 0}):
        plan = s.post("/books/preview", want)
        s.http.headers["X-ERP-Book"] = str(s.post("/books/apply", {"name": plan["name"], "challenge": plan["challenge"]})["generation"])
    o.book = next(r["id"] for r in s.get("/books")["rows"] if r["mode"] != "current")
    s.put("/settings", {"wallet_enabled": True, "points_rate": "1", "choose_preparer": True})

    o.picture, o.logo, o.photo, o.paper, o.scan = (s.call("POST", "/files" + q, content=PNG)["id"] for q in ("", "", "?purpose=cash", "?purpose=cash", "?purpose=sale"))
    o.category, o.shelf, o.spare_category = (post("/categories", name=name + n) for n in ("分类", "货架", "空分类"))
    o.store = post("/stores", name=name + "门店")
    o.rep = post("/salespeople", name=name + "业务员", store=o.store)
    o.wh2 = post("/warehouses", name=name + "二仓", store=o.store)
    o.spare_fund = post("/funds", name=name + "备用账户")
    o.item, o.spare_item = (post("/cash-items", kind="income", name=name + n) for n in ("收入", "空项目"))
    o.brand = post("/directory", kind="brand", name=name + "品牌")
    o.customer = s.party("customer", name + "客户", note=name)
    o.supplier = s.party("supplier", name + "供货商")
    price = dict(retail_price="10", trade_price="9", buy_price="3")
    o.goods = s.product(name + "商品", code="00001", category=o.category, image=o.picture, note=name, brand=name + "品牌", **price,
                        units=[{"name": "箱", "factor": "12"}], opening=[{"warehouse": s.wh, "qty": "100", "price": "3"}])
    o.lots = s.product(name + "串码商品", batched=True, serialized=True)
    later = (dt.date.fromisoformat(s.today) + dt.timedelta(days=30)).isoformat()
    s.doc("stock_in", [dict(product=o.lots, qty=2, batch=name + "批", serials=[name + "A1", name + "A2"], expires=later, price=80)], reason="opening")
    refs = [{"id": r["id"], "version": r["version"]} for r in s.get("/products/batch/items", q=name + "串码商品")["rows"]]
    s.post("/products/batch/apply", {"key": o.key, "action": "category", "category": o.category, "items": refs})
    o.goods_version, o.lots_version = (s.get(f"/products/{p}")["version"] for p in (o.goods, o.lots))

    o.tier = post("/customer-prices/tiers", name=name + "等级")
    s.put(f"/customer-prices/customers/{o.customer}", {"tier": o.tier})
    s.put(f"/customer-prices/tiers/{o.tier}/items", {"items": [{"product": o.goods, "price": "8"}]})
    seen = s.post(f"/customer-prices/tiers/{o.tier}/discount/preview", DISCOUNT | {"products": [o.goods]})
    o.tier_version = seen["tier"]["version"]
    s.post(f"/customer-prices/tiers/{o.tier}/discount/apply", DISCOUNT | {"key": o.key, "tier_version": o.tier_version, "items": [
        {"product": o.goods, "product_version": o.goods_version, "item_version": 1, "old_price": "8", "old_mode": "price", "expected_price": "7"}]})
    o.kit, o.spare_kit = (post("/product-kits", name=name + n, barcode=code, trade_price="18", retail_price="20", items=[{"product": o.goods, "qty": "2"}])
                          for n, code in (("套餐", BARCODE), ("空套餐", "")))

    line = [(o.goods, 2, 10)]
    s.doc("purchase", [(o.goods, 10, 3)], party=o.supplier, note=name)
    o.order = s.doc("sale_order", line, party=o.customer, note=name)
    o.sale = s.doc("sale", line, party=o.customer, paid=5, note=name, salesman=o.rep)
    o.draft = s.doc("sale", line, party=o.customer, note=name, approve=False)
    parts = s.post(f"/product-kits/{o.kit}/expand", {"price_type": "retail", "sets": "1", "warehouse": s.wh})["lines"]
    s.doc("sale", parts, party=o.customer, note=name, kits=[KIT | {"kit": o.kit}])
    o.ticket = post("/retail/checkout", key=o.key, type="sale", party=o.customer, warehouse=s.wh, paid="100", paid_fund=o.fund, note=name,
                    lines=[dict(product=o.goods, qty="10", price="10")])
    o.exchanged = s.exchange(o.customer, o.goods, note=name)
    o.invoice, o.spare_invoice = (post("/invoices", key=o.key, side="sales", party=o.customer, no=name + n, items=[dict(doc=o.sale, amount=1)]) for n in "甲乙")
    o.receipt = s.cash("receive", 6, o.customer, note=name)
    o.advance = s.cash("receive", 5, o.customer, note=name)
    o.transfer = s.cash("move", 0, funds=[dict(fund=o.fund, amount=1), dict(fund=o.bank, amount=1)], note=name)
    voucher = dict(type="receive", party=o.customer, funds=[dict(fund=o.fund, amount=3)], note=name)
    o.voucher = post("/vouchers", key=o.key, attachments=[o.paper], **voucher)
    post("/vouchers", **match(o), approve=True, note=name)
    o.recharge = post("/wallet", key=o.key, party=o.customer, amount=10, fund=o.fund, note=name)
    o.plan = post("/commission/plans", account=o.rep, basis="sales", rate=3, effective_from=s.today, note=name)
    o.notice = post("/content", kind="notice", title=name + "通知", body=name)
    o.clerk = s.staff("sales", note=name).account
    o.device = s.post("/devices", {"name": name + "手机"})["id"]
    s.printer, o.box = pair(s, name + "盒子")
    o.spare_box = pair(s, name + "旧盒子")[1]
    o.job = post("/print/jobs", key=o.key, box=o.box, doc=o.sale, title=name)
    s.printer.post("/print/claim", {"company": s.id})
    s.printer.post("/print/ack", {"company": s.id, "job": o.job, "success": True})
    now = s.post(f"/customer-prices/tiers/{o.tier}/discount/preview", DISCOUNT | {"products": [o.goods]})
    o.tier_version, o.price_version = now["tier"]["version"], now["rows"][0]["item_version"]
    o.sale_sheet, o.gift_sheet = sheet(s.get("/line-import/template", type="sale")), sheet(s.get("/exchange-import/template"))
    o.back_sheet = sheet(s.get("/return-import/template", src=o.ticket), last=1)
    return s


def sheet(raw, last="照着填好了") -> bytes:
    """模板第一行数据的最后一格填上，就能导入。"""
    book = load_workbook(io.BytesIO(raw))
    book.active.cell(row=3, column=book.active.max_column).value = last
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def bill(o, **kw):
    """一行商品的销售单。"""
    return goods(o, type="sale", party=o.customer, **kw)


def goods(o, **kw):
    return dict(key=o.key, warehouse=o.wh, lines=[dict(product=o.goods, qty="1", price="10")]) | kw


def match(o):
    """拿预收款抵一张单。"""
    return dict(key=o.key, type="match", party=o.customer, credits=[dict(cash=o.advance, amount="1")], bills=[dict(doc=o.sale, amount="1")])


def pay(o, **kw):
    return dict(key=o.key, type="receive", party=o.customer, funds=[dict(fund=o.fund, amount="1")]) | kw


# 每个会改数据的接口，和每个网址里带编号的查询。编号都从 o 里取，测试才知道哪些要换。
# 本家要按这个顺序全部做成功，所以先改名、后停用、最后撤销
CASES = [
    ("GET", lambda o: f"/cash/{o.receipt}"),
    ("GET", lambda o: f"/docs/{o.sale}"),
    ("GET", lambda o: f"/docs/{o.order}/turn?to=sale"),
    ("GET", lambda o: f"/exchanges/{o.exchanged}"),
    ("GET", lambda o: f"/export/statement/{o.customer}?since={o.today}&until={o.today}"),
    ("GET", lambda o: f"/files/{o.picture}"),
    ("GET", lambda o: f"/files/{o.paper}"),
    ("GET", lambda o: f"/invoices/{o.invoice}"),
    ("GET", lambda o: f"/parties/{o.customer}?with_open=true"),
    ("GET", lambda o: f"/parties/{o.customer}/statement?since={o.today}&until={o.today}"),
    ("GET", lambda o: f"/product-kits/{o.kit}"),
    ("GET", lambda o: f"/products/{o.goods}"),
    ("GET", lambda o: f"/retail/points/{o.customer}"),
    ("GET", lambda o: f"/transfers/{o.transfer}"),
    ("GET", lambda o: f"/vouchers/{o.voucher}"),
    ("GET", lambda o: f"/wallet/{o.customer}"),
    ("POST", lambda o: f"/print/jobs/{o.job}/repeat", lambda o: dict(key=o.key)),
    ("POST", lambda o: f"/line-import/preview?type=sale&warehouse={o.wh}&party={o.customer}", lambda o: o.sale_sheet),
    ("POST", lambda o: f"/exchange-import/preview?warehouse={o.wh}&party={o.customer}", lambda o: o.gift_sheet),
    ("POST", lambda o: f"/return-import/preview?src={o.ticket}", lambda o: o.back_sheet),
    ("POST", lambda o: f"/customer-prices/tiers/{o.tier}/discount/apply", lambda o: DISCOUNT | dict(rate="60", key=o.key, tier_version=o.tier_version, items=[
        dict(product=o.goods, product_version=o.goods_version, item_version=o.price_version, old_price="7", old_mode="price", expected_price="6")])),
    ("POST", lambda o: "/vouchers", match),
    ("PUT", lambda o: f"/categories/{o.category}", lambda o: dict(name=o.mark + "新分类")),
    ("PUT", lambda o: f"/directory/{o.brand}", lambda o: dict(kind="brand", name=o.mark + "新品牌")),
    ("PUT", lambda o: f"/stores/{o.store}", lambda o: dict(name=o.mark + "新门店")),
    ("PUT", lambda o: f"/salespeople/{o.rep}", lambda o: dict(name=o.mark + "新业务员", store=o.store)),
    ("POST", lambda o: "/salespeople", lambda o: dict(name=o.mark + "小李", store=o.store)),
    ("PUT", lambda o: f"/warehouses/{o.wh2}", lambda o: dict(name=o.mark + "新二仓", store=o.store)),
    ("POST", lambda o: "/warehouses", lambda o: dict(name=o.mark + "三仓", store=o.store)),
    ("PUT", lambda o: f"/funds/{o.bank}", lambda o: dict(name=o.mark + "新账户")),
    ("POST", lambda o: f"/funds/{o.bank}/adjust", lambda o: dict(balance="88", note="盘点")),
    ("POST", lambda o: f"/funds/{o.spare_fund}/remove"),
    ("PUT", lambda o: f"/cash-items/{o.item}", lambda o: dict(kind="income", name=o.mark + "新收入")),
    ("POST", lambda o: f"/cash-items/{o.spare_item}/remove"),
    ("PUT", lambda o: f"/parties/{o.customer}", lambda o: dict(kind="customer", name=o.mark + "新客户", salesman=o.clerk)),
    ("POST", lambda o: "/parties", lambda o: dict(kind="customer", name=o.mark + "又一家", salesman=o.clerk)),
    ("PUT", lambda o: f"/members/{o.clerk}", lambda o: dict(name="小王", role="sales", warehouses=[o.wh], store=o.store, scopes={"customers": [o.customer], "funds": [o.fund]})),
    ("POST", lambda o: f"/members/{o.clerk}/password", lambda o: dict(password="changed1234")),
    ("PUT", lambda o: f"/products/{o.goods}", lambda o: dict(name=o.mark + "新商品", unit="瓶", category=o.category, image=o.logo, retail_price="10", trade_price="9", units=[dict(name="箱", factor="12")])),
    ("POST", lambda o: "/products", lambda o: dict(name=o.mark + "又一样", unit="瓶", category=o.category, image=o.picture, opening=[dict(warehouse=o.wh, qty="1", price="1")])),
    ("POST", lambda o: "/variants", lambda o: dict(products=[dict(name=o.mark + "多规格", unit="瓶", category=o.category, image=o.picture, attributes={"颜色": "白"}, opening=[dict(warehouse=o.wh, qty="1", price="1")])])),
    ("POST", lambda o: "/products/batch/preview", lambda o: dict(action="category", category=o.shelf, items=[dict(id=o.lots, version=o.lots_version)])),
    ("POST", lambda o: "/products/batch/apply", lambda o: dict(key=o.key, action="category", category=o.shelf, items=[dict(id=o.lots, version=o.lots_version)])),
    ("PUT", lambda o: f"/customer-prices/tiers/{o.tier}", lambda o: dict(name=o.mark + "新等级")),
    ("PUT", lambda o: f"/customer-prices/customers/{o.customer}", lambda o: dict(tier=o.tier)),
    ("POST", lambda o: "/customer-prices/customers/batch", lambda o: dict(parties=[o.customer], tier=o.tier)),
    ("PUT", lambda o: f"/customer-prices/tiers/{o.tier}/items", lambda o: dict(items=[dict(product=o.goods, price="8")])),
    ("POST", lambda o: f"/customer-prices/tiers/{o.tier}/discount/preview", lambda o: DISCOUNT | dict(products=[o.goods])),
    ("DELETE", lambda o: f"/customer-prices/tiers/{o.tier}/items/{o.goods}"),
    ("PUT", lambda o: f"/product-kits/{o.kit}", lambda o: dict(name=o.mark + "新套餐", category=o.category, image=o.picture, retail_price="20", trade_price="18", items=[dict(product=o.goods, qty="2")])),
    ("POST", lambda o: "/product-kits", lambda o: dict(name=o.mark + "又一套", category=o.category, image=o.picture, retail_price="20", trade_price="18", items=[dict(product=o.goods, qty="2")])),
    ("POST", lambda o: f"/product-kits/{o.kit}/expand", lambda o: dict(warehouse=o.wh)),
    ("POST", lambda o: f"/product-kits/{o.spare_kit}/status", lambda o: dict(active=False)),
    ("POST", lambda o: f"/product-kits/{o.spare_kit}/remove", lambda o: dict(confirm=True, version=2)),
    ("POST", lambda o: "/docs", lambda o: bill(o, paid="1", paid_fund=o.fund, salesman=o.rep, prepared_by=o.clerk, attachments=[o.scan], approve=True)),
    ("POST", lambda o: "/docs", lambda o: goods(o, type="transfer", to_warehouse=o.wh2)),
    ("POST", lambda o: "/docs", lambda o: bill(o, src=o.order, lines=[dict(product=o.goods, qty="1", price="10", src_line=1, warehouse=o.wh)])),
    ("POST", lambda o: "/docs", lambda o: bill(o, lines=[dict(product=o.goods, qty="2", price="10", unit="瓶")], kits=[KIT | dict(kit=o.kit, version=2)])),
    ("PUT", lambda o: f"/docs/{o.draft}", lambda o: bill(o)),
    ("POST", lambda o: f"/docs/{o.draft}/act", lambda o: dict(do="approve")),
    ("POST", lambda o: "/retail/checkout", lambda o: bill(o, paid="10", paid_fund=o.fund, approve=True)),
    ("POST", lambda o: "/retail/return/preview", lambda o: dict(key=o.key, src=o.ticket, lines=[dict(src_line=1, qty="1")])),
    ("POST", lambda o: "/retail/return", lambda o: dict(key=o.key, src=o.ticket, lines=[dict(src_line=1, qty="1")], paid="10", paid_fund=o.fund)),
    ("POST", lambda o: "/exchanges", lambda o: dict(key=o.key, party=o.customer, warehouse=o.wh, lines=[dict(product=o.goods, qty="1", unit_points="1")])),
    ("POST", lambda o: "/invoices", lambda o: dict(key=o.key, side="sales", party=o.customer, no=o.mark + "丙", items=[dict(doc=o.sale, amount="1")])),
    ("POST", lambda o: "/cash", lambda o: pay(o, allocs=[dict(doc=o.sale, amount="1")])),
    ("POST", lambda o: "/cash", lambda o: dict(key=o.key, type="move", funds=[dict(fund=o.fund, amount="1"), dict(fund=o.bank, amount="1")])),
    ("POST", lambda o: "/cash", lambda o: dict(key=o.key, type="income", item=o.item, funds=[dict(fund=o.fund, amount="1")])),
    ("POST", lambda o: "/wallet", lambda o: dict(key=o.key, party=o.customer, amount="1", fund=o.fund)),
    ("POST", lambda o: "/vouchers", lambda o: pay(o, attachments=[o.photo], allocs=[dict(doc=o.sale, amount="1")])),
    ("PUT", lambda o: f"/vouchers/{o.voucher}", lambda o: pay(o, version=1)),
    ("POST", lambda o: f"/vouchers/{o.voucher}/act", lambda o: dict(do="approve")),
    ("POST", lambda o: "/commission/plans", lambda o: dict(key=o.key, account=o.clerk, basis="sales", rate="2", effective_from=o.today)),
    ("POST", lambda o: f"/commission/plans/{o.plan}/disable", lambda o: {}),
    ("POST", lambda o: "/members", lambda o: dict(phone=o.phone, name="新人", password="test1234", role="sales", warehouses=[o.wh], store=o.store, scopes={"customers": [o.customer]})),
    ("POST", lambda o: "/print/render", lambda o: dict(doc=o.sale, protocol="escpos")),
    ("POST", lambda o: "/print/render", lambda o: dict(labels=[dict(product=o.goods)], warehouse=o.wh, by_stock=True, protocol="tspl")),
    ("POST", lambda o: "/print/jobs", lambda o: dict(key=o.key, box=o.box, doc=o.sale)),
    ("POST", lambda o: "/books/preview", lambda o: dict(mode="restore", target=o.book)),
    ("POST", lambda o: "/choose", lambda o: dict(company=o.company)),
    ("DELETE", lambda o: f"/categories/{o.spare_category}"),
    ("POST", lambda o: f"/content/{o.notice}/withdraw"),
    ("POST", lambda o: f"/cash/{o.receipt}/release"),
    ("POST", lambda o: f"/cash/{o.receipt}/settle", lambda o: dict(allocs=[dict(doc=o.sale, amount="1")])),
    ("POST", lambda o: f"/cash/{o.receipt}/void"),
    ("POST", lambda o: "/invoices/void", lambda o: dict(side="sales", ids=[o.invoice, o.spare_invoice])),
    ("POST", lambda o: f"/wallet/{o.recharge}/void"),
    ("POST", lambda o: f"/exchanges/{o.exchanged}/act", lambda o: dict(do="void")),
    ("DELETE", lambda o: f"/devices/{o.device}"),
    ("POST", lambda o: f"/print/boxes/{o.spare_box}/disable"),
]

# 这几个不报错：删已经没有的东西照样答成功，批量预览把不能改的列出来。别家的东西一样没动
SILENT = {"DELETE /categories/{}", "DELETE /customer-prices/tiers/{}/items/{}", "POST /products/batch/preview"}

# 不带企业里任何编号的写入接口：登录和账号自己的事、只按内容处理的、凭打印盒子自己的钥匙来的
NO_IDS = {
    "POST /login", "POST /login/device", "POST /logout", "POST /signup", "POST /password", "POST /join", "POST /app/report",
    "POST /qr/start", "POST /qr/poll", "POST /qr/info", "POST /qr/decide", "POST /reminders", "DELETE /reminders", "POST /devices",
    "POST /categories", "POST /stores", "POST /directory", "POST /funds", "POST /cash-items", "POST /customer-prices/tiers", "POST /content", "POST /content/read",
    "POST /recognize", "POST /files", "POST /products/import", "POST /parties/import", "PUT /settings", "POST /settings/preview", "PUT /print/labels",
    "POST /print/boxes", "POST /print/claim", "POST /print/ack", "POST /books/apply",
}

# 列表和报表的筛选条件里，哪些是编号、指的是什么
FILTERS = dict(warehouse="wh", from_warehouse="wh", to_warehouse="wh", warehouses="wh", locations="wh", party="customer", product="goods", products="goods", ids="goods",
               category="category", fund="fund", from_fund="fund", to_fund="fund", item="item", account="clerk", salesman="clerk", maker="owner", employee="rep",
               store="store", doc="sale", src="ticket", tier="tier")
# 是数字，但不是编号
NUMBERS = {"page", "size", "days", "min_days", "max_days", "within"}
# 答复里没有企业自己起的名称：公开信息、空模板，和只有数字的
NAMELESS = {"/app/check", "/open", "/public/info", "/health", "/products/template", "/parties/template", "/line-import/template", "/exchange-import/template",
            "/books", "/home/reminders", "/reports/profit", "/reports/sales-activity"}


def endpoints():
    """接口说明里客户用的接口，网址里的编号写成 {}。"""
    for path, item in app.openapi()["paths"].items():
        if not path.startswith(("/api/vendor", "/api/ops")):
            for method, op in item.items():
                yield method.upper(), path.removeprefix("/api"), op


def shown(r) -> str:
    """答复里看得到的全部文字，表格和压缩包拆开看。"""
    if r.content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            return "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist())
    return json.dumps(r.json(), ensure_ascii=False) if r.headers.get("content-type", "").startswith("application/json") else r.text


def prints(company) -> dict[str, str]:
    """这家企业每张表的指纹，动过一个字都会变。"""
    async def go():
        biz, plat = await asyncpg.connect(DB.url("postgres", "biz0")), await asyncpg.connect(DB.url("postgres", "platform"))
        try:
            digest = "SELECT count(*) || ' 行 ' || md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM {} x WHERE {} "
            out = {t: await biz.fetchval(digest.format(f'"{t}"', f"{'id' if t == 'tenant' else 'company'} = $1"), company) for t in await tables_of(biz)}
            mine = "account IN (SELECT account FROM membership WHERE company = $1)"
            for t, where in (("company", "id = $1"), ("membership", "company = $1"), ("account", mine.replace("account IN", "id IN")), ("device", mine)):
                out["平台 " + t] = await plat.fetchval(digest.format(t, where), company)
            return out
        finally:
            await biz.close()
            await plat.close()
    return asyncio.run(go())


def send(s, case, ids):
    method, path, body = case[0], case[1](ids), case[2](ids) if len(case) > 2 else None
    return s.http.request(method, path, **{"content" if isinstance(body, bytes) else "json": body})


class Isolation(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.a, self.b = filled("甲家机密"), filled("乙家自有")

    def test_every_request_refuses_the_ids_of_others(self):
        a, b = self.a, self.b
        blank = SimpleNamespace(**dict.fromkeys(vars(a.ids), "{}"))
        label = {id(c): f"{c[0]} {c[1](blank).split('?')[0]}" for c in CASES}
        listed = {*label.values()} | NO_IDS
        known = {f"{m} {re.sub(r'{[^}]+}', '{}', p)}" for m, p, _ in endpoints() if m != "GET" or "{" in p}
        self.assertEqual((known - listed, listed - known), (set(), set()), "前一组要写进 CASES 或 NO_IDS，后一组已经没有了")

        before, tried, wrong = [prints(s.id) for s in (a, b)], 0, []
        for quiet in (False, True):
            for case in CASES:
                if (label[id(case)] in SILENT) != quiet:
                    continue
                used = Used(b.ids)
                case[1](used), len(case) > 2 and case[2](used)
                self.assertTrue(used.names, label[id(case)])
                for name in used.names:
                    r = send(b, case, Ids(**vars(b.ids) | {name: getattr(a.ids, name)}))
                    tried += 1
                    if r.status_code not in (403, 404, 409, 422, *([200] if quiet else [])) or a.ids.mark in shown(r):
                        wrong.append(f"{label[id(case)]} 的 {name} 换成别家的 → {r.status_code} {r.text[:200]}")
            self.assertEqual(wrong, [])
            self.assertEqual(prints(a.id), before[0], "别家的数据被动过")
            if not quiet:
                self.assertEqual(prints(b.id), before[1], "被拒的请求留下了痕迹")
        self.assertGreater(tried, 150)

        for case in CASES:
            r = send(a, case, a.ids)
            self.assertLess(r.status_code, 400, f"本家自己发也没成功，上面那次被拒说明不了问题：{r.request.method} {r.request.url} {r.text[:200]}")
        for s in (a, b):
            check(self, s.id)

    def test_one_person_in_two_companies(self):
        """两家都给了店长权限的人，看得到哪家只看他选了哪家。盒子的钥匙也只能取自己那家的任务。"""
        a, b = self.a, self.b
        phone = a.ids.phone
        a.post("/members", {"phone": phone, "name": "两边跑", "password": "test1234", "role": "manager"})
        code = b.post("/members", {"phone": phone, "name": "两边跑", "role": "manager"})["code"]
        both = Client().login(phone)
        both.post("/join", {"company": b.id, "code": code, "password": "changed1234"})
        for here, there in ((b, a), (a, b)):
            both.post("/choose", {"company": here.id})
            both.http.headers["X-ERP-Book"] = here.http.headers["X-ERP-Book"]
            for case in (c for c in CASES if c[0] == "GET"):
                own, other = send(both, case, here.ids), send(both, case, there.ids)
                self.assertLess(own.status_code, 400, f"{own.request.url} {own.text[:200]}")
                self.assertIn(other.status_code, (403, 404, 409, 422), other.request.url)
                self.assertNotIn(there.ids.mark, shown(own) + shown(other))
            with self.assertRaises(Fail) as e:
                here.printer.post("/print/claim", {"company": there.id})
            self.assertEqual(e.exception.status, 403)

    def test_lists_and_reports_never_show_others(self):
        a, b = self.a, self.b
        silent, wrong, tried = set(), [], 0
        for method, path, op in endpoints():
            if method != "GET" or "{" in path:
                continue
            fields = {x["name"]: x for x in op.get("parameters", []) if x["in"] == "query"}
            numbers = {n for n, x in fields.items() if "integer" in {t.get("type") for t in (x["schema"], *x["schema"].get("anyOf", []))}}
            self.assertLessEqual(numbers, FILTERS.keys() | NUMBERS, f"{path} 有新的数字条件，写进 FILTERS 或 NUMBERS")
            must = {"since": a.today, "until": a.today, "type": "sale", "part": "revenue", "barcode": BARCODE,
                    "kind": "customers" if path == "/members/options" else "customer"}
            need = {n: must.get(n) for n, x in fields.items() if x.get("required") or n == "product" and path == "/customer-prices/applicable"}
            ask = lambda s, **kw: s.http.get(path, params=need | {n: getattr(s.ids, FILTERS[n]) for n in need if n in FILTERS} | kw)  # noqa: E731,B023
            for s in (a, b):
                r = ask(s)
                self.assertLess(r.status_code, 400, f"{path} {r.text[:200]}")
                if s is a and a.ids.mark not in shown(r):
                    silent.add(path)
                self.assertNotIn((b if s is a else a).ids.mark, shown(r), path)
            for n in fields.keys() & FILTERS.keys():
                r = ask(b, **{n: getattr(a.ids, FILTERS[n])})
                tried += 1
                if r.status_code not in (200, 403, 404, 409, 422) or a.ids.mark in shown(r):
                    wrong.append(f"{path}?{n}= 别家的 → {r.status_code} {shown(r)[:200]}")
        self.assertEqual(wrong, [])
        self.assertGreater(tried, 150)
        self.assertEqual(silent, NAMELESS, "本家自己都看不到名称，查不出有没有漏给别家")

    def test_database_walls_off_every_table(self):
        """程序漏写条件也不要紧：程序用的数据库账号只看得到、改得了当前这家的，写不进别家的。"""
        a, b = self.a, self.b
        before = [prints(s.id) for s in (a, b)]

        async def go():
            owner, conn = await asyncpg.connect(DB.url("erp_owner", "biz0")), await asyncpg.connect(DB.url("erp_app", "biz0"))
            tables = await tables_of(owner)
            for r in await owner.fetch("""SELECT k.conname, k.confrelid::regclass::text AS parent, ARRAY(SELECT x.attname::text || '=' || y.attname FROM unnest(k.conkey, k.confkey) AS c(f, t)
                    JOIN pg_attribute x ON (x.attrelid, x.attnum) = (k.conrelid, c.f) JOIN pg_attribute y ON (y.attrelid, y.attnum) = (k.confrelid, c.t)) AS pairs
                    FROM pg_constraint k WHERE k.contype = 'f' AND k.connamespace = 'public'::regnamespace"""):
                self.assertIn("company=" + ("id" if r["parent"] == "tenant" else "company"), r["pairs"], f"外键 {r['conname']} 没带企业，能引用别家的")
            for t in tables:
                key = "id" if t == "tenant" else "company"
                self.assertGreater(await owner.fetchval(f'SELECT count(*) FROM "{t}" WHERE {key} = $1', a.id), 0, f"{t} 没有数据，补进 filled()")
                fields = [r["n"] for r in await owner.fetch("SELECT attname::text AS n FROM pg_attribute WHERE attrelid = $1::regclass AND attnum > 0 AND NOT attisdropped AND attgenerated = ''", f'"{t}"')]
                may = lambda do, col: conn.fetchval("SELECT has_column_privilege($1, $2, $3)", f'"{t}"', col, do)  # noqa: E731,B023

                async def run(sql, *args):
                    async with conn.transaction():
                        await conn.execute("SELECT set_config('app.company', $1, true), set_config('app.edition', $2, true)", str(b.id), "0")
                        return await conn.execute(sql, *args)
                self.assertEqual(await run(f'SELECT 1 FROM "{t}" WHERE {key} = $1', a.id), "SELECT 0", t)
                for col in fields:
                    if await may("UPDATE", col):
                        self.assertEqual(await run(f'UPDATE "{t}" SET "{col}" = "{col}" WHERE {key} = $1', a.id), "UPDATE 0", t)
                if await conn.fetchval("SELECT has_table_privilege($1, 'DELETE')", f'"{t}"'):
                    self.assertEqual(await run(f'DELETE FROM "{t}" WHERE {key} = $1', a.id), "DELETE 0", t)
                into = [col for col in fields if await may("INSERT", col)]
                row = await owner.fetchrow(f'SELECT * FROM "{t}" WHERE {key} = $1 LIMIT 1', a.id)
                with self.assertRaises(asyncpg.InsufficientPrivilegeError, msg=t):
                    await run(f'INSERT INTO "{t}" ({", ".join(chr(34) + c + chr(34) for c in into)}) VALUES ({", ".join(f"${n + 1}" for n in range(len(into)))})', *(row[c] for c in into))
            await conn.close()
            await owner.close()
        asyncio.run(go())
        self.assertEqual([prints(s.id) for s in (a, b)], before)


if __name__ == "__main__":
    unittest.main()
