"""积分兑换扩展验收：列表导出 Excel、商品与制单人筛选、权限/限仓/仅本人/跨企业隔离及行数上限。"""
import datetime as dt
import io
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import quote

from openpyxl import load_workbook

from .support import Client, D, Fail, Shop, check

SECRET_WORDS = ("进价", "成本", "毛利", "利润", "buy_price", "cost", "profit", "gross")


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, rows


class ExchangeToolsTest(unittest.TestCase):
    def setUp(self):
        self.s = s = Shop("兑换工具测试企业")
        self.wh2 = s.warehouse("分仓")
        self.c1 = s.party("customer", "张三超市")
        self.c2 = s.party("customer", "=1+1测试客户")
        self.p1 = s.product(
            "赠品可乐",
            code="00018",
            barcode="006900001",
            buy_price="2",
            retail_price="10",
            units=[{"name": "箱", "factor": "12", "barcode": "007900001"}],
            opening=[
                {"warehouse": s.wh, "qty": "200", "price": "2"},
                {"warehouse": self.wh2, "qty": "200", "price": "2"},
            ],
        )
        self.p2 = s.product(
            "赠品饼干",
            code="00029",
            barcode="006900002",
            buy_price="3",
            retail_price="20",
            opening=[
                {"warehouse": s.wh, "qty": "200", "price": "3"},
                {"warehouse": self.wh2, "qty": "200", "price": "3"},
            ],
        )
        s.put("/settings", {"points_rate": "1"})

    def earn(self, shop=None, party=None, product=None, qty=20, price="10", warehouse=None):
        s = shop or self.s
        tot = str(D(qty) * D(price))
        return s.post(
            "/retail/checkout",
            dict(
                key=uuid.uuid4().hex,
                type="sale",
                party=party or self.c1,
                warehouse=warehouse or s.wh,
                lines=[dict(product=product or self.p1, qty=str(qty), price=str(price))],
                paid=tot,
                paid_fund=s.funds["现金"],
            ),
        )

    def make_exchange(self, client=None, *, party=None, warehouse=None, lines=None, approve=True, **kw):
        who = client or self.s
        return who.post(
            "/exchanges",
            {
                "key": uuid.uuid4().hex,
                "party": party or self.c1,
                "warehouse": warehouse or self.s.wh,
                "approve": approve,
                "lines": lines or [{"product": self.p1, "qty": "2", "unit_points": "10"}],
            }
            | kw,
        )

    def export_raw(self, client: Client, **params):
        r = client.http.get("/exchanges/export", params={k: v for k, v in params.items() if v is not None})
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def test_download_contract_and_route_order(self):
        """/api/exchanges/export 排在 /{ref} 之前，且 OpenAPI 声明为真实 XLSX 二进制响应。"""
        from erp import exchange
        from erp.main import app

        paths = [r.path for r in exchange.router.routes if "GET" in getattr(r, "methods", set())]
        self.assertIn("/api/exchanges/export", paths)
        self.assertIn("/api/exchanges/{ref}", paths)
        self.assertLess(paths.index("/api/exchanges/export"), paths.index("/api/exchanges/{ref}"))

        op = app.openapi()["paths"]["/api/exchanges/export"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")
        self.assertEqual(exchange.EXPORT_LIMIT, 20000)

    def test_export_workbook_cells_formula_safety_and_filters(self):
        """核对真实工作簿单元格、数值类型、等号文字防注入、单号文本保留，以及商品/制单人/状态/日期/仓库/客户筛选一致。"""
        s = self.s
        self.earn(party=self.c1, qty=30, price="10")
        self.earn(party=self.c2, qty=30, price="10")
        clerk = s.staff(
            "sales",
            name="小王制单",
            perms=["sale.view", "sale.edit", "stock.view", "stock.edit", "stock.approve"],
            see_cost=False,
            own_only=False,
            warehouses=None,
        )
        yesterday = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()

        # 1) 老板主仓、p1+p2、带优惠与减免、等号备注、昨天
        e1 = self.make_exchange(
            party=self.c1,
            warehouse=s.wh,
            date=yesterday,
            lines=[
                {"product": self.p1, "qty": "2", "unit_points": "15"},
                {"product": self.p2, "qty": "1", "unit_points": "20"},
            ],
            actual_points="45",
            paid_points="40",
            note="=SUM(A1:A2)老客备注",
            approve=True,
        )
        # 2) 小王分仓、仅 p2、等号客户、草稿、今天
        e2 = self.make_exchange(
            clerk,
            party=self.c2,
            warehouse=self.wh2,
            date=s.today,
            lines=[{"product": self.p2, "qty": "3", "unit_points": "10"}],
            note="分仓草稿",
            approve=False,
        )
        # 3) 老板主仓、仅 p1、作废单、今天
        e3 = self.make_exchange(
            party=self.c1,
            warehouse=s.wh,
            date=s.today,
            lines=[{"product": self.p1, "qty": "1", "unit_points": "12"}],
            note="作废样本",
            approve=True,
        )
        s.post(f"/exchanges/{e3['id']}/act", {"do": "void"})

        # 默认导出（不含作废）与列表返回顺序和单号完全一致
        lst = s.get("/exchanges")
        self.assertEqual([r["no"] for r in lst["rows"]], [e2["no"], e1["no"]])
        resp = self.export_raw(s)
        self.assertEqual(resp.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn(f"filename*=UTF-8''{quote('积分兑换')}.xlsx", resp.headers["content-disposition"])

        _, ws, rows = read_book(resp.content)
        self.assertEqual(ws.title, "积分兑换")
        head = rows[0]
        for col in ("单号", "日期", "客户", "仓库", "商品", "数量", "单据积分", "实际积分", "实收积分", "制单人", "状态", "备注"):
            self.assertIn(col, head)
        for bad in SECRET_WORDS:
            self.assertNotIn(bad, str(head))

        idx = {name: i for i, name in enumerate(head)}
        self.assertEqual(len(rows), 3)  # 表头 + 2 条有效单
        self.assertEqual([r[idx["单号"]] for r in rows[1:]], [e2["no"], e1["no"]])

        # 核对第一条（e2，分仓草稿、等号客户）
        r2 = rows[1]
        self.assertEqual(r2[idx["客户"]], "=1+1测试客户")
        self.assertEqual(r2[idx["仓库"]], "分仓")
        self.assertEqual(r2[idx["制单人"]], "小王制单")
        self.assertEqual(r2[idx["状态"]], "未审核")
        self.assertEqual(r2[idx["备注"]], "分仓草稿")
        self.assertIsInstance(r2[idx["数量"]], (int, float))
        self.assertEqual(D(str(r2[idx["数量"]])), D("3"))
        self.assertEqual(D(str(r2[idx["单据积分"]])), D("30"))
        self.assertEqual(D(str(r2[idx["实际积分"]])), D("30"))
        self.assertEqual(D(str(r2[idx["实收积分"]])), D("30"))

        # 核对第二条（e1，已审核、三种积分、等号备注）
        r1 = rows[2]
        self.assertEqual(r1[idx["单号"]], e1["no"])
        self.assertEqual(r1[idx["客户"]], "张三超市")
        self.assertEqual(r1[idx["仓库"]], "主仓库")
        self.assertEqual(r1[idx["制单人"]], "老板")
        self.assertEqual(r1[idx["状态"]], "已审核")
        self.assertEqual(r1[idx["备注"]], "=SUM(A1:A2)老客备注")
        self.assertEqual(D(str(r1[idx["数量"]])), D("3"))
        self.assertEqual(D(str(r1[idx["单据积分"]])), D("50"))
        self.assertEqual(D(str(r1[idx["实际积分"]])), D("45"))
        self.assertEqual(D(str(r1[idx["实收积分"]])), D("40"))

        # 等号开头的客户名与备注、单号均以文字单元格写入，不会变成 Excel 公式
        for target in ("=1+1测试客户", "=SUM(A1:A2)老客备注", e1["no"]):
            cell = next(c for row in ws.iter_rows() for c in row if c.value == target)
            self.assertEqual(cell.data_type, "s")

        # 商品筛选：p1 只命中有 p1 的有效单 e1；p2 命中 e2 和 e1
        by_p1 = s.get("/exchanges", product=self.p1)
        self.assertEqual([r["id"] for r in by_p1["rows"]], [e1["id"]])
        _, _, p1_rows = read_book(self.export_raw(s, product=self.p1).content)
        self.assertEqual([r[idx["单号"]] for r in p1_rows[1:]], [e1["no"]])

        by_p2 = s.get("/exchanges", product=self.p2)
        self.assertEqual([r["id"] for r in by_p2["rows"]], [e2["id"], e1["id"]])
        _, _, p2_rows = read_book(self.export_raw(s, product=self.p2).content)
        self.assertEqual([r[idx["单号"]] for r in p2_rows[1:]], [e2["no"], e1["no"]])

        # 制单人筛选：只导出指定制单人的单
        by_clerk = s.get("/exchanges", maker=clerk.account)
        self.assertEqual([r["id"] for r in by_clerk["rows"]], [e2["id"]])
        _, _, clerk_rows = read_book(self.export_raw(s, maker=clerk.account).content)
        self.assertEqual([r[idx["单号"]] for r in clerk_rows[1:]], [e2["no"]])

        # 组合筛选：商品 p2 + 制单人 老板 -> 仅 e1
        combo = s.get("/exchanges", product=self.p2, maker=s.account)
        self.assertEqual([r["id"] for r in combo["rows"]], [e1["id"]])
        _, _, combo_rows = read_book(self.export_raw(s, product=self.p2, maker=s.account).content)
        self.assertEqual([r[idx["单号"]] for r in combo_rows[1:]], [e1["no"]])

        # 关键词 q 搜索条码/编号/制单人名
        self.assertEqual([r["id"] for r in s.get("/exchanges", q="006900001")["rows"]], [e1["id"]])
        self.assertEqual([r["id"] for r in s.get("/exchanges", q="00018")["rows"]], [e1["id"]])
        self.assertEqual([r["id"] for r in s.get("/exchanges", q="小王制单")["rows"]], [e2["id"]])

        # 状态筛选：void 只导出作废单 e3
        _, _, void_rows = read_book(self.export_raw(s, status="void").content)
        self.assertEqual([r[idx["单号"]] for r in void_rows[1:]], [e3["no"]])
        self.assertEqual(void_rows[1][idx["状态"]], "已作废")

        # 日期筛选与非法日期校验
        _, _, day_rows = read_book(self.export_raw(s, since=yesterday, until=yesterday).content)
        self.assertEqual([r[idx["单号"]] for r in day_rows[1:]], [e1["no"]])
        with self.assertRaises(Fail) as err:
            self.export_raw(s, since=s.today, until=yesterday)
        self.assertEqual(err.exception.status, 422)

        # 详情行返回商品启用状态，停用商品后能准确标识 product_active=False
        detail = s.get(f"/exchanges/{e1['id']}")
        self.assertTrue(all("product_active" in line for line in detail["lines"]))
        self.assertTrue(all(line["product_active"] for line in detail["lines"]))

        # 空结果筛选仍返回仅含表头的合法工作簿
        _, _, none_rows = read_book(self.export_raw(s, since="2020-01-01", until="2020-01-02").content)
        self.assertEqual(len(none_rows), 1)
        self.assertEqual(none_rows[0], head)
        check(self, s.id)

    def test_export_all_pages_and_reject_over_limit(self):
        """不能只导当前页：跨页取齐全部结果；超过行数上限返回 413，绝不静默截断。"""
        from erp import exchange

        s = self.s
        self.earn(party=self.c1, qty=30, price="10")
        created = [
            self.make_exchange(lines=[{"product": self.p1, "qty": "1", "unit_points": "10"}], note=f"第{i}单")
            for i in range(1, 6)
        ]
        want_nos = [x["no"] for x in reversed(created)]

        # 模拟每页 2 条，验证 5 条会跨 3 页完整导出且顺序一致
        with patch.object(exchange, "EXPORT_PAGE_SIZE", 2):
            _, _, rows = read_book(self.export_raw(s).content)
        idx = {name: i for i, name in enumerate(rows[0])}
        self.assertEqual([r[idx["单号"]] for r in rows[1:]], want_nos)

        # 模拟上限 4 条，5 条必须 413 拒绝，不静默删行
        with patch.object(exchange, "EXPORT_LIMIT", 4):
            with self.assertRaises(Fail) as err:
                self.export_raw(s)
        self.assertEqual(err.exception.status, 413)
        self.assertIn("最多导出 4 条", err.exception.body["error"])
        check(self, s.id)

    def test_export_permissions_scope_and_isolation(self):
        """权限校验、无成本权限隔离、限定仓、仅本人、停用账号、未登录及跨企业并发导出隔离。"""
        s = self.s
        self.earn(party=self.c1, qty=40, price="10")
        clerk = s.staff(
            "sales",
            name="限仓本人员",
            perms=["sale.view", "sale.edit", "stock.view", "stock.edit"],
            see_cost=False,
            own_only=True,
            warehouses=[s.wh],
        )
        d_clerk = self.make_exchange(clerk, warehouse=s.wh, approve=False, note="本人主仓单")
        d_boss_wh1 = self.make_exchange(s, warehouse=s.wh, approve=True, note="老板主仓单")
        d_boss_wh2 = self.make_exchange(s, warehouse=self.wh2, approve=True, note="老板分仓单")

        # 1) 未登录 401
        with self.assertRaises(Fail) as err:
            self.export_raw(Client())
        self.assertEqual(err.exception.status, 401)

        # 2) 缺任意一项积分兑换权限均 403
        for role, perms in (
            ("sales", ["sale.view", "sale.edit", "stock.view"]),
            ("keeper", ["sale.view", "stock.view", "stock.edit"]),
            ("finance", None),
        ):
            staff = s.staff(role, **({"perms": perms} if perms is not None else {}))
            with self.assertRaises(Fail) as err:
                self.export_raw(staff)
            self.assertEqual(err.exception.status, 403)
            s.put(f"/members/{staff.account}", {"name": role, "role": role, "active": False})

        # 3) 仅本人 + 限定主仓 + 禁看成本：只导出本人主仓单，传他人 maker 或其他 warehouse 均不能绕过
        _, _, clerk_rows = read_book(self.export_raw(clerk).content)
        idx = {name: i for i, name in enumerate(clerk_rows[0])}
        self.assertEqual([r[idx["单号"]] for r in clerk_rows[1:]], [d_clerk["no"]])
        for bad in SECRET_WORDS:
            self.assertNotIn(bad, str(clerk_rows))

        _, _, hijack_maker = read_book(self.export_raw(clerk, maker=s.account).content)
        self.assertEqual(len(hijack_maker), 1)  # 仅表头，不可看老板单
        _, _, hijack_wh = read_book(self.export_raw(clerk, warehouse=self.wh2).content)
        self.assertEqual(len(hijack_wh), 1)  # 仅表头，不可看分仓单

        # 4) 仅限分仓（非 own_only）：只能导出分仓单
        wh2_only = s.staff(
            "sales",
            name="分仓员",
            perms=["sale.view", "sale.edit", "stock.view", "stock.edit"],
            see_cost=False,
            own_only=False,
            warehouses=[self.wh2],
        )
        _, _, wh2_rows = read_book(self.export_raw(wh2_only).content)
        self.assertEqual([r[idx["单号"]] for r in wh2_rows[1:]], [d_boss_wh2["no"]])
        _, _, wh1_try = read_book(self.export_raw(wh2_only, warehouse=s.wh).content)
        self.assertEqual(len(wh1_try), 1)

        # 空仓库授权账号导出为空表（仅表头）
        empty_wh = s.staff("manager", warehouses=[])
        _, _, empty_rows = read_book(self.export_raw(empty_wh).content)
        self.assertEqual(len(empty_rows), 1)

        # 停用后立即拒绝导出
        s.put(f"/members/{clerk.account}", {"name": "限仓本人员", "role": "sales", "active": False})
        with self.assertRaises(Fail) as err:
            self.export_raw(clerk)
        self.assertEqual(err.exception.status, 403)

        # 5) 跨企业隔离与并发导出互不串数
        other = Shop("乙企业兑换")
        other.put("/settings", {"points_rate": "1"})
        oc = other.party("customer", "乙客户")
        op = other.product("乙赠品", opening=[{"warehouse": other.wh, "qty": "20", "price": "1"}])
        self.earn(shop=other, party=oc, product=op, qty=10, price="10", warehouse=other.wh)
        o_ex = self.make_exchange(
            other,
            party=oc,
            warehouse=other.wh,
            lines=[{"product": op, "qty": "1", "unit_points": "25"}],
            note="乙企业专属兑换",
        )

        with ThreadPoolExecutor(4) as pool:
            futs = [pool.submit(self.export_raw, who) for who in (s, other, s, other)]
            raws = [f.result().content for f in futs]

        for raw, want_len, must_have, must_not in (
            (raws[0], 4, "老板主仓单", "乙企业专属兑换"),
            (raws[1], 2, "乙企业专属兑换", "老板主仓单"),
            (raws[2], 4, "老板分仓单", "乙客户"),
            (raws[3], 2, "乙赠品", "张三超市"),
        ):
            _, _, rws = read_book(raw)
            self.assertEqual(len(rws), want_len)
            text = str(rws)
            self.assertIn(must_have, text)
            self.assertNotIn(must_not, text)

        # 同一员工同时在甲乙两家企业任职，切换企业后只导出当前企业兑换单
        shared = s.staff(
            "sales",
            name="双企员工",
            perms=["sale.view", "sale.edit", "stock.view", "stock.edit"],
            see_cost=False,
            own_only=False,
            warehouses=None,
        )
        code = other.post(
            "/members",
            {
                "phone": shared.phone,
                "name": "双企员工",
                "role": "sales",
                "perms": ["sale.view", "sale.edit", "stock.view", "stock.edit"],
                "see_cost": False,
                "own_only": False,
                "warehouses": None,
            },
        )["code"]
        shared.post("/join", {"company": other.id, "code": code, "password": "onlyme123"})
        shared = Client().login(shared.phone, "onlyme123")
        shared.post("/choose", {"company": s.id})
        _, _, rows_a = read_book(self.export_raw(shared).content)
        self.assertIn("老板主仓单", str(rows_a))
        self.assertNotIn("乙企业专属兑换", str(rows_a))
        shared.post("/choose", {"company": other.id})
        _, _, rows_b = read_book(self.export_raw(shared).content)
        self.assertIn("乙企业专属兑换", str(rows_b))
        self.assertNotIn("老板主仓单", str(rows_b))

        # 停用商品后，历史兑换单详情准确标出 product_active=False
        p_off = s.product("停用赠品", opening=[{"warehouse": s.wh, "qty": "1", "price": "1"}])
        ex_off = self.make_exchange(
            s,
            warehouse=s.wh,
            lines=[{"product": p_off, "qty": "1", "unit_points": "5"}],
            approve=True,
        )
        self.assertEqual(s.stock(p_off)[0], 0)
        s.put(f"/products/{p_off}", {"name": "停用赠品", "unit": "瓶", "active": False})
        det_off = s.get(f"/exchanges/{ex_off['id']}")
        self.assertFalse(det_off["lines"][0]["product_active"])

        # 传入他企业 product/maker/party 筛选也查不到他企业数据
        _, _, cross_p = read_book(self.export_raw(other, product=self.p1).content)
        self.assertEqual(len(cross_p), 1)
        _, _, cross_m = read_book(self.export_raw(other, maker=s.account).content)
        self.assertEqual(len(cross_m), 1)
        check(self, s.id)
        check(self, other.id)


if __name__ == "__main__":
    unittest.main()
