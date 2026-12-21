"""测试用的真实环境：临时 PostgreSQL + 真正的 HTTP 服务。每个测试各开一家企业，互不影响。"""
import asyncio
import atexit
import itertools
import os
import sys
import tempfile
import threading
import time
import uuid
from decimal import Decimal
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local import Database, free_port  # noqa: E402

D = Decimal
_box = tempfile.TemporaryDirectory(prefix="erp-test-")
DB = Database(Path(_box.name), free_port(), fast=True, books=("biz0", "biz1"))
DB.start()
asyncio.run(DB.prepare())
os.environ |= DB.env() | {"ERP_OPEN_SIGNUP": "1", "ERP_FILES_DIR": _box.name + "/files", "ERP_WEB_DIR": _box.name + "/web", "DB_POOL_MAX": "20"}

import uvicorn  # noqa: E402

from erp import config, db  # noqa: E402
from erp.main import app  # noqa: E402


async def _migrate():
    import asyncpg
    for name, url in config.DB_OWNER_URLS.items():
        conn = await asyncpg.connect(url)
        await db.migrate(conn, name)
        await conn.close()


asyncio.run(_migrate())
PORT = free_port()
_server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="error"))
_server_thread = threading.Thread(target=_server.run, daemon=True)
_server_thread.start()
while not _server.started:
    time.sleep(0.02)


@atexit.register
def _stop():
    _server.should_exit = True
    # 等待 lifespan 关闭连接池。并行跑浏览器用例时，固定等待可能让 PostgreSQL 先退出。
    _server_thread.join(timeout=10)
    DB.stop()
    _box.cleanup()


_phone = itertools.count(13000000000)


class Fail(AssertionError):
    def __init__(self, r: httpx.Response):
        self.status, self.body = r.status_code, r.json() if r.headers.get("content-type", "").startswith("application/json") else {"error": r.text[:300]}
        super().__init__(f"{r.request.method} {r.request.url.path} → {r.status_code} {self.body}")


class Client:
    """一个登录的人。"""

    def __init__(self):
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{PORT}/api", headers={"X-ERP": "1"}, timeout=30)

    def __del__(self):
        self.http.close()

    def call(self, method: str, path: str, **kw):
        r = self.http.request(method, path, **kw)
        if r.status_code >= 400:
            raise Fail(r)
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r.content

    def get(self, path, **params):
        return self.call("GET", path, params={k: v for k, v in params.items() if v is not None})

    def post(self, path, body=None):
        return self.call("POST", path, json=body if body is not None else {})

    def put(self, path, body):
        return self.call("PUT", path, json=body)

    def login(self, phone, password="test1234"):
        self.post("/login", {"phone": phone, "password": password})
        return self


class Shop(Client):
    """一家新企业的老板，外加几个常用的快捷方法。"""

    def __init__(self, name="测试企业"):
        super().__init__()
        self.phone = str(next(_phone))
        self.post("/signup", {"phone": self.phone, "password": "test1234", "name": "老板", "company": name})
        me = self.get("/me")
        self.id, self.account, self.today = me["company"]["id"], me["account"]["id"], me["company"]["today"]
        self.wh = self.get("/warehouses")["rows"][0]["id"]
        self.walkin = self.get("/parties", kind="customer")["rows"][0]["id"]
        self.funds = {f["name"]: f["id"] for f in self.get("/funds")["rows"]}

    def product(self, name="商品", **kw):
        return self.post("/products", {"name": name, "unit": "瓶", **kw})["id"]

    def party(self, kind="customer", name=None, **kw):
        return self.post("/parties", {"kind": kind, "name": name or f"{kind}-{uuid.uuid4().hex[:6]}", **kw})["id"]

    def warehouse(self, name):
        return self.post("/warehouses", {"name": name})["id"]

    def staff(self, role="sales", **kw):
        phone = str(next(_phone))
        self.post("/members", {"phone": phone, "name": role, "password": "test1234", "role": role, **kw})
        c = Client().login(phone)
        c.account = c.get("/me")["account"]["id"]
        c.phone = phone
        return c

    def doc(self, type, lines, who=None, approve=True, **kw):
        """lines 每项是（商品, 数量, 单价）或完整的字典。"""
        body = {"key": uuid.uuid4().hex, "type": type, "warehouse": self.wh, "approve": approve, **kw}
        body["lines"] = [x if isinstance(x, dict) else {"product": x[0], "qty": str(x[1]), "price": str(x[2]) if len(x) > 2 else "0"} for x in lines]
        return (who or self).post("/docs", body)["id"]

    def cash(self, type, amount, party=None, fund="现金", who=None, **kw):
        funds = kw.pop("funds", None) or ([{"fund": self.funds[fund], "amount": str(amount)}] if amount else [])
        return (who or self).post("/cash", {"key": uuid.uuid4().hex, "type": type, "party": party, "funds": funds, **kw})["id"]

    def act(self, ref, do, who=None):
        return (who or self).post(f"/docs/{ref}/act", {"do": do})

    def balance(self, party):
        return D(self.get(f"/parties/{party}")["balance"])

    def fund(self, name="现金"):
        return D(next(f["balance"] for f in self.get("/funds")["rows"] if f["name"] == name))

    def stock(self, product):
        """商品的总数、总金额，和每个仓库各有多少。"""
        p = self.get(f"/products/{product}")
        return D(p["total"]), D(p["value"]), {s["warehouse"]: D(s["qty"]) for s in p["stocks"]}


def rows(sql, *args, db_name="biz0"):
    """绕过程序直接查库，用来核对账。"""
    import asyncpg

    async def go():
        conn = await asyncpg.connect(DB.url("postgres", db_name))
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()
    return asyncio.run(go())


CHECKS = {
    "库存 = 流水合计": "SELECT s.product, s.warehouse, s.qty, coalesce(m.q, 0) FROM stock s LEFT JOIN (SELECT product, warehouse, sum(qty) q FROM stock_move WHERE company = $1 GROUP BY 1, 2) m USING (product, warehouse) WHERE s.company = $1 AND s.qty <> coalesce(m.q, 0)",
    "成本账 = 流水合计": "SELECT c.product, c.qty, c.value, m.q, m.v FROM product_cost c LEFT JOIN (SELECT product, sum(qty) q, sum(cost) v FROM stock_move WHERE company = $1 GROUP BY 1) m USING (product) WHERE c.company = $1 AND (c.qty <> coalesce(m.q, 0) OR c.value <> coalesce(m.v, 0))",
    "成本账数量 = 各仓合计": "SELECT c.product, c.qty, s.q FROM product_cost c LEFT JOIN (SELECT product, sum(qty) q FROM stock WHERE company = $1 GROUP BY 1) s USING (product) WHERE c.company = $1 AND c.qty <> coalesce(s.q, 0)",
    "没货时金额为 0": "SELECT * FROM product_cost WHERE company = $1 AND ((qty = 0 AND value <> 0) OR (qty > 0 AND value < 0))",
    "往来余额 = 流水合计": "SELECT p.id, p.balance, m.a FROM party p LEFT JOIN (SELECT party, sum(amount) a FROM party_move WHERE company = $1 GROUP BY 1) m ON m.party = p.id WHERE p.company = $1 AND p.balance <> coalesce(m.a, 0)",
    "账户余额 = 流水合计": "SELECT f.id, f.balance, m.a FROM fund f LEFT JOIN (SELECT fund, sum(amount) a FROM fund_move WHERE company = $1 GROUP BY 1) m ON m.fund = f.id WHERE f.company = $1 AND f.balance <> coalesce(m.a, 0)",
    "已结 = 核销合计": "SELECT d.id, d.settled, a.s FROM doc d LEFT JOIN (SELECT doc, sum(amount) s FROM alloc WHERE company = $1 GROUP BY 1) a ON a.doc = d.id WHERE d.company = $1 AND d.settled <> coalesce(a.s, 0)",
    "收付款已用 = 核销净额": """SELECT c.id, c.used, x.s FROM cash c LEFT JOIN (SELECT a.cash, sum(a.amount * CASE WHEN d.type IN ('sale_return', 'purchase_return') THEN -1 ELSE 1 END * CASE WHEN k.type IN ('refund', 'pay_back') THEN -1 ELSE 1 END) s
        FROM alloc a JOIN doc d ON d.company = a.company AND d.id = a.doc JOIN cash k ON k.company = a.company AND k.id = a.cash WHERE a.company = $1 GROUP BY 1) x ON x.cash = c.id WHERE c.company = $1 AND c.used <> coalesce(x.s, 0)""",
    "往来余额 = 未结单据 − 没用完的钱": """SELECT p.id, p.balance, coalesce(d.s, 0) - coalesce(c.s, 0) AS want FROM party p
        LEFT JOIN (SELECT party, sum((total - settled) * CASE WHEN type IN ('sale_return', 'purchase_return') THEN -1 ELSE 1 END) s FROM doc WHERE company = $1 AND status = 'done' AND type IN ('sale', 'sale_return', 'purchase', 'purchase_return', 'debt') GROUP BY 1) d ON d.party = p.id
        LEFT JOIN (SELECT party, sum((amount + discount - used) * CASE WHEN type IN ('refund', 'pay_back') THEN -1 ELSE 1 END) s FROM cash WHERE company = $1 AND status = 'done' GROUP BY 1) c ON c.party = p.id
        WHERE p.company = $1 AND p.balance <> coalesce(d.s, 0) - coalesce(c.s, 0)""",
    "停用的资料没有余额和库存": """SELECT '往来', id::text FROM party WHERE company = $1 AND NOT active AND balance <> 0 UNION ALL SELECT '账户', id::text FROM fund WHERE company = $1 AND NOT active AND balance <> 0
        UNION ALL SELECT '商品', p.id::text FROM product p JOIN stock s ON s.company = p.company AND s.product = p.id WHERE p.company = $1 AND NOT p.active AND s.qty <> 0""",
    "单据分摊 = 合计": "SELECT d.id, d.total, sum(l.net) FROM doc d JOIN doc_line l ON l.company = d.company AND l.doc = d.id WHERE d.company = $1 AND d.status = 'done' AND d.type IN ('sale', 'sale_return', 'purchase', 'purchase_return') GROUP BY d.id, d.total HAVING sum(l.net) <> d.total",
    "单据成本 = 行成本合计": "SELECT d.id, d.cost, sum(l.cost) FROM doc d JOIN doc_line l ON l.company = d.company AND l.doc = d.id WHERE d.company = $1 AND d.type <> 'transfer' GROUP BY d.id, d.cost HAVING sum(l.cost) <> d.cost",
    "原单已处理数 = 后续单合计": """SELECT l.doc, l.n, l.done, x.q FROM doc_line l LEFT JOIN (SELECT d.src, c.src_line, sum(c.base) q FROM doc d JOIN doc_line c ON c.company = d.company AND c.doc = d.id WHERE d.company = $1 AND d.status = 'done' AND c.src_line IS NOT NULL GROUP BY 1, 2) x
        ON x.src = l.doc AND x.src_line = l.n WHERE l.company = $1 AND l.done <> coalesce(x.q, 0)""",
}


def check(case, company: int):
    """账必须处处对得上。任何操作之后都能查。"""
    for name, sql in CHECKS.items():
        bad = rows(sql, company)
        case.assertFalse(bad, f"{name} 对不上：{[tuple(r) for r in bad[:3]]}")
