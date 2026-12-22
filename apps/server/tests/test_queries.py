"""所有查询接口：把筛选条件一个一个、两个两个地都试一遍，一个都不能报错。接口和条件是从程序里读出来的，以后加了新的也会自动试到。"""
import itertools
import typing
import unittest
from concurrent.futures import ThreadPoolExecutor

from fastapi.routing import APIRoute

from .support import Shop
from erp import auth, catalog, docs, money, profit_export, reports, sheets  # 要排在 support 后面：它先把测试用的设置准备好


class Queries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = cls.shop = Shop("查询")
        group = s.post("/categories", {"name": "饮料"})["id"]
        goods = [s.product(f"水{i}", barcode=f"69000000{i}", category=group, buy_price="1", trade_price="2", low_stock="5", units=[{"name": "箱", "factor": "12", "barcode": f"79000000{i}"}]) for i in range(3)]
        van, buyer, seller = s.warehouse("车"), s.party(opening="10"), s.party("supplier")
        cls.sales = s.staff(see_cost=False, own_only=True, warehouses=[s.wh], perms=["sale.view", "sale.edit", "customer.edit", "stock.view", "product.edit", "cash.view", "cash.edit", "report.view", "buy.view", "log.view"])
        order = s.doc("sale_order", [(goods[0], 5, 2)], party=buyer, paid="3")
        s.doc("purchase_order", [(goods[0], 5, 1)], party=seller)
        s.doc("purchase", [(g, 30, 1) for g in goods], party=seller, paid="10")
        sale = s.doc("sale", [(goods[0], 4, 2), (goods[1], 1, 2)], party=buyer)
        s.doc("sale", [(goods[0], 1, 2)], party=buyer, approve=False)
        s.doc("sale_return", [(goods[0], 1, 2)], party=buyer)
        s.doc("purchase_return", [(goods[0], 1, 1)], party=seller)
        s.doc("transfer", [(goods[2], 3)], to_warehouse=van)
        s.doc("count", [(goods[1], 20)])
        s.act(s.doc("stock_out", [(goods[1], 1)], reason="loss"), "void")
        s.cash("receive", 100, buyer, auto=True)
        items = s.get("/cash-items")["rows"]
        s.cash("expense", 5, item=next(i["id"] for i in items if i["kind"] == "expense"))
        own = cls.sales.post("/parties", {"kind": "customer", "name": "自己的客户"})["id"]
        s.doc("sale", [(goods[0], 1, 2)], who=cls.sales, party=own)
        cls.refs = {"/docs/{ref}": sale, "/docs/{ref}/turn": order, "/products/{ref}": goods[0], "/parties/{ref}": buyer, "/parties/{ref}/statement": buyer, "/export/statement/{ref}": buyer, "/cash/{ref}": s.get("/cash")["rows"][0]["id"]}
        cls.values = {
            "source": ["sale", "retail", "opening"], "product_q": ["水", "sy"],
            "locations":[str(van)], "family":["一组"], "from_warehouse":[s.wh], "within":["party"],"bucket":[str(buyer)], "employee":[s.account],"store":[1],"brand": ["京", "清泉"], "product_note": ["水", "%_"], "doc_note": ["客户", "%_"], "location": ["D"], "attribute": ["白"], "batch":["B"],"serial":["A"],"reason": ["loss"], "to_warehouse": [van], "q": ["水", "sy", "%_'\\"], "code": ["690000001", "790000001"], "ids": [f"{goods[0]},{goods[1]}", "x"], "category": [group], "warehouse": [s.wh, van], "warehouses":[f"{s.wh},{van}"], "party": [buyer, seller], "salesman": [s.account], "account": [s.account], "product": [goods[0]],
            "fund": [s.funds["现金"]], "item": [items[0]["id"]], "since": ["2020-01-01"], "until": [s.today], "page": [2], "size": [5], "to": ["sale"], "status": ["draft", "done", "void"], "pay": ["open"], "progress": ["open"],
            "group": ["product", "category", "party", "salesman", "day", "month","employee","attribute","business","doc","warehouse","brand"], "sort": ["amount", "qty", "profit","secondary"], "state": ["low", "have"], "kind": ["sale", "purchase"],
        }

    def options(self, path, p):
        kind = p.field_info.annotation
        if p.name == "type":
            return ["receive,refund", "pay", "expense"] if path == "/cash" else ["sale", "sale_order", "purchase", "count", "transfer", "stock_out", "sale,sale_return"]
        if typing.get_origin(kind) is typing.Literal:
            return [x for x in typing.get_args(kind) if x != ""]
        return ["true", "false"] if kind is bool else self.values[p.name]

    def test_every_filter(self):
        jobs = []
        for r in [r for part in (auth, catalog, docs, money, reports, sheets, profit_export) for r in part.router.routes]:
            path = r.path.removeprefix("/api")
            if not isinstance(r, APIRoute) or "GET" not in r.methods or path.startswith("/files"):
                continue
            url = path.replace("{ref}", str(self.refs.get(path)))
            each = {p.name: self.options(path, p) for p in r.dependant.query_params}
            must = {p.name: each[p.name][0] for p in r.dependant.query_params if p.field_info.is_required()}
            singles = [{k: v} for k, vs in each.items() for v in vs]
            jobs += [(url, must | x) for x in [{}, *singles, *(a | b for a, b in itertools.combinations(singles, 2) if a.keys() != b.keys())]]
        self.assertGreater(len(jobs), 1000)

        def run(job):
            url, params = job
            boss, staff = (c.http.get(url, params=params) for c in (self.shop, self.sales))
            bad = []
            if boss.status_code not in (200, 400, 404, 409) or (boss.status_code != 200 and len(params) < 2):
                bad.append(f"老板 {boss.status_code} {boss.request.url.raw_path.decode()} {boss.text[:120]}")
            if staff.status_code >= 500:
                bad.append(f"员工 {staff.status_code} {staff.request.url.raw_path.decode()} {staff.text[:120]}")
            return bad
        with ThreadPoolExecutor(8) as pool:
            bad = [x for out in pool.map(run, jobs) for x in out]
        if bad:
            self.fail(f"{len(jobs)} 种组合里有 {len(bad)} 种不对：\n" + "\n".join(bad[:15]))

    def test_products_on_a_bill(self):
        """开单页按编号取商品：库存是选中那个仓的，价格是这个客户上次的，停用的也要有。"""
        s = Shop()
        van, buyer, (a, b) = s.warehouse("车"), s.party(), [s.product(n, trade_price="5") for n in "甲乙"]
        s.doc("stock_in", [(a, 10, 1)], reason="other")
        s.doc("transfer", [(a, 4)], to_warehouse=van)
        s.doc("sale", [(a, 1, "4.5")], party=buyer)
        s.put(f"/products/{b}", {"name": "乙", "unit": "瓶", "active": False})
        ask = lambda **kw: {r["id"]: r for r in s.get("/products", ids=f"{a},{b}", size=500, **kw)["rows"]}
        self.assertEqual(set(ask()), {a, b})
        self.assertEqual([float(ask(warehouse=w)[a]["stock"]) for w in (s.wh, van, None)], [5, 4, 9])
        self.assertEqual(float(ask(party=buyer, kind="sale")[a]["last_price"]["瓶"]), 4.5)
        self.assertEqual(ask(party=s.walkin, kind="sale")[a]["last_price"], {})
        s.product("编号 00001 的配件")          # 名字里带着同样的字，也是后建的
        self.assertEqual(s.get("/products", q="00001")["rows"][0]["id"], a)      # 编号正好对上的排最前面
