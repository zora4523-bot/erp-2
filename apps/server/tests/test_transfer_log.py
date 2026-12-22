"""资金调拨记录查询与导出：真实方向、作废冲回、组合筛选、可见账户防推断、权限与跨企业隔离。"""
import asyncio
import datetime as dt
import io
import math
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from unittest.mock import patch
from urllib.parse import quote

import asyncpg
from openpyxl import load_workbook

from .support import DB, Client, D, Fail, Shop, check


def read_book(raw: bytes):
    wb = load_workbook(io.BytesIO(raw))
    ws = wb.active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    return wb, ws, rows


def num_cell(val) -> D:
    assert isinstance(val, (int, float)) and not isinstance(val, bool), f"期望数值单元格，实际为 {val!r}"
    if isinstance(val, float):
        assert not (math.copysign(1.0, val) < 0 and val == 0.0), f"发现 -0.0: {val!r}"
    return D(str(val))


def move(client: Client, from_fund: int, to_fund: int, amount: str, **kw) -> dict:
    body = {
        "key": uuid.uuid4().hex,
        "type": "move",
        "funds": [{"fund": from_fund, "amount": amount}, {"fund": to_fund, "amount": amount}],
        **kw,
    }
    return client.post("/cash", body)


class TransferLogTests(unittest.TestCase):
    HEAD = ["单号", "日期", "调出账户", "调入账户", "金额", "冲回后有效金额", "状态", "制单人", "备注"]

    def refused(self, code, words, fn, *a, **k):
        with self.assertRaises(Fail) as e:
            fn(*a, **k)
        self.assertEqual(e.exception.status, code, e.exception)
        if words:
            self.assertIn(words, e.exception.body["error"])

    def export_raw(self, client: Client, **params):
        clean = {k: v for k, v in params.items() if v is not None}
        r = client.http.get("/export/transfers", params=clean)
        if r.status_code >= 400:
            raise Fail(r)
        return r

    def assert_export_matches_list(self, client: Client, **params):
        """校验导出工作簿的响应头、全部行、逐行字段和底部合计均与查询接口一致。"""
        # 拉取全部页，确保分页后数据与导出全量一致
        first = client.get("/transfers", page=1, size=2, **params)
        all_rows = list(first["rows"])
        page = 2
        while len(all_rows) < first["count"]:
            nxt = client.get("/transfers", page=page, size=2, **params)
            self.assertEqual(nxt["count"], first["count"])
            self.assertEqual(D(nxt["total_amount"]), D(first["total_amount"]))
            self.assertEqual(D(nxt["effective_amount"]), D(first["effective_amount"]))
            self.assertTrue(nxt["rows"])
            all_rows.extend(nxt["rows"])
            page += 1
        self.assertEqual(len(all_rows), first["count"])

        resp = self.export_raw(client, **params)
        self.assertEqual(resp.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn(f"filename*=UTF-8''{quote('资金调拨记录')}.xlsx", resp.headers["content-disposition"])

        _, ws, sheet_rows = read_book(resp.content)
        self.assertEqual(ws.title, "资金调拨记录")
        self.assertEqual(sheet_rows[1], self.HEAD)

        data_rows = sheet_rows[2:-1]
        foot = sheet_rows[-1]
        self.assertEqual(len(data_rows), len(all_rows))

        sum_amt = D(0)
        sum_eff = D(0)
        for excel_r, api_r in zip(data_rows, all_rows):
            self.assertEqual(excel_r[0], api_r["no"])
            self.assertEqual(excel_r[1], api_r["date"])
            self.assertEqual(excel_r[2], api_r["from_fund_name"])
            self.assertEqual(excel_r[3], api_r["to_fund_name"])
            amt = num_cell(excel_r[4])
            eff = num_cell(excel_r[5])
            self.assertEqual(amt, D(api_r["amount"]))
            self.assertEqual(eff, D(api_r["effective_amount"]))
            self.assertEqual(excel_r[6], api_r["status_name"])
            self.assertEqual(excel_r[7], api_r["maker_name"] or "")
            self.assertEqual(excel_r[8], api_r["note"] or "")
            sum_amt += amt
            sum_eff += eff

        self.assertEqual(foot[0], "合计")
        self.assertEqual(num_cell(foot[4]), sum_amt)
        self.assertEqual(num_cell(foot[5]), sum_eff)
        self.assertEqual(sum_amt, D(first["total_amount"]))
        self.assertEqual(sum_eff, D(first["effective_amount"]))
        return first, ws, sheet_rows

    def test_download_contract(self):
        """OpenAPI 声明真实 Excel 二进制响应，并暴露查询与详情接口。"""
        from erp.main import app

        paths = app.openapi()["paths"]
        self.assertIn("/api/transfers", paths)
        self.assertIn("/api/transfers/{ref}", paths)
        op = paths["/api/export/transfers"]["get"]
        content = op["responses"]["200"]["content"]
        self.assertEqual(list(content), ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"])
        self.assertEqual(next(iter(content.values()))["schema"]["format"], "binary")

    def test_direction_by_cash_fund_sign_and_void_reversal(self):
        """按 cash_fund 正负区分调出与调入（正序、逆序账户 ID 均准确），作废后冲回流水保留且有效金额归零。"""
        s = Shop("方向与冲回测试")
        cash_id, wx_id, ali_id, bank_id = s.funds["现金"], s.funds["微信"], s.funds["支付宝"], s.funds["银行卡"]
        self.assertLess(cash_id, bank_id)

        # 干扰记录：普通收款、费用支出，不应出现在调拨记录中
        c = s.party("customer", "普通客户")
        items = {i["name"]: i["id"] for i in s.get("/cash-items")["rows"]}
        recv_id = s.cash("receive", 88, c, fund="现金")
        s.cash("expense", 12, item=items["房租"], fund="微信")

        # 1) 小 ID -> 大 ID：现金 -> 银行卡 120.50（含并发重复提交同一 key，只记一笔）
        dup_key = uuid.uuid4().hex
        dup_body = {
            "key": dup_key,
            "type": "move",
            "funds": [{"fund": cash_id, "amount": "120.50"}, {"fund": bank_id, "amount": "120.50"}],
            "note": "门店现金存银行",
        }
        peers = [Client() for _ in range(4)]
        for p_cli in peers:
            p_cli.http.cookies = s.http.cookies
        with ThreadPoolExecutor(len(peers)) as pool:
            dup_res = list(pool.map(lambda c_i: c_i.post("/cash", dup_body), peers))
        self.assertEqual(len({x["id"] for x in dup_res}), 1)
        t1 = dup_res[0]
        # 2) 大 ID -> 小 ID：银行卡 -> 现金 45.25（检验不依赖 fund.id 排序，而按 cash_fund 正负）
        t2 = move(s, bank_id, cash_id, "45.25", note="银行取备用金")
        # 3) 微信 -> 支付宝 300.00，随后作废冲回（幂等二次作废）
        t3 = move(s, wx_id, ali_id, "300.00", note="误操作将作废")
        for _ in range(2):
            s.post(f"/cash/{t3['id']}/void")

        # 停用余额为 0 的支付宝账户后，历史调拨记录仍可完整审计查看
        s.put(f"/funds/{ali_id}", {"name": "支付宝", "active": False})

        res = s.get("/transfers")
        self.assertEqual(res["count"], 3)
        self.assertEqual(res["done_count"], 2)
        self.assertEqual(res["void_count"], 1)
        self.assertEqual(D(res["total_amount"]), D("465.75"))
        self.assertEqual(D(res["effective_amount"]), D("165.75"))
        self.assertEqual(D(res["void_amount"]), D("300.00"))
        self.assertEqual(D(res["total_amount"]), D(res["effective_amount"]) + D(res["void_amount"]))

        by_id = {r["id"]: r for r in res["rows"]}
        self.assertEqual(set(by_id), {t1["id"], t2["id"], t3["id"]})

        # 校验真实调出/调入方向
        r1 = by_id[t1["id"]]
        self.assertEqual((r1["from_fund"], r1["from_fund_name"]), (cash_id, "现金"))
        self.assertEqual((r1["to_fund"], r1["to_fund_name"]), (bank_id, "银行卡"))
        self.assertEqual((D(r1["amount"]), D(r1["effective_amount"]), r1["status"], r1["status_name"], r1["can_void"]),
                         (D("120.50"), D("120.50"), "done", "有效", True))

        r2 = by_id[t2["id"]]
        self.assertEqual((r2["from_fund"], r2["from_fund_name"]), (bank_id, "银行卡"))
        self.assertEqual((r2["to_fund"], r2["to_fund_name"]), (cash_id, "现金"))
        self.assertEqual((D(r2["amount"]), D(r2["effective_amount"]), r2["status"], r2["can_void"]),
                         (D("45.25"), D("45.25"), "done", True))

        r3 = by_id[t3["id"]]
        self.assertEqual((r3["from_fund"], r3["from_fund_name"]), (wx_id, "微信"))
        self.assertEqual((r3["to_fund"], r3["to_fund_name"]), (ali_id, "支付宝"))
        self.assertEqual((D(r3["amount"]), D(r3["effective_amount"]), r3["status"], r3["status_name"], r3["can_void"]),
                         (D("300.00"), D("0"), "void", "已作废", False))

        # 校验余额与流水完全一致：现金 +88 -120.50 +45.25 = +12.75，银行卡 +120.50 -45.25 = +75.25，微信 -12，支付宝 0
        self.assertEqual(s.fund("现金"), D("12.75"))
        self.assertEqual(s.fund("银行卡"), D("75.25"))
        self.assertEqual(s.fund("微信"), D("-12"))
        self.assertEqual(s.fund("支付宝"), D("0"))

        # 校验详情：有效记录含 2 条流水，作废记录含 4 条流水（原记账 + 冲回，无删除），非调拨收付款单 404
        d1 = s.get(f"/transfers/{t1['id']}")
        self.assertEqual((d1["from_fund_name"], d1["to_fund_name"], d1["void_at"]), ("现金", "银行卡", None))
        self.assertEqual(len(d1["moves"]), 2)
        self.assertEqual({(m["fund"], D(m["amount"]), m["undo"]) for m in d1["moves"]},
                         {(cash_id, D("-120.50"), False), (bank_id, D("120.50"), False)})

        d3 = s.get(f"/transfers/{t3['id']}")
        self.assertEqual((d3["status"], D(d3["amount"]), D(d3["effective_amount"]), d3["can_void"], d3["to_fund_active"]),
                         ("void", D("300.00"), D("0"), False, False))
        self.assertIsNotNone(d3["void_at"])
        self.assertEqual(len(d3["moves"]), 4)
        self.assertEqual(sum(D(m["amount"]) for m in d3["moves"] if m["fund"] == wx_id), D(0))
        self.assertEqual(sum(D(m["amount"]) for m in d3["moves"] if m["fund"] == ali_id), D(0))
        self.assertEqual(sum(1 for m in d3["moves"] if m["undo"]), 2)

        self.refused(404, "找不到", s.get, f"/transfers/{recv_id}")
        self.refused(404, "找不到", s.get, "/transfers/999999999")

        self.assert_export_matches_list(s)
        check(self, s.id)

    def test_same_account_refused_and_filters_direction_pagination(self):
        """同账号互转被拒绝；组合筛选、选择方向、分页和导出完全一致。"""
        s = Shop("筛选与方向测试")
        cash_id, wx_id, ali_id, bank_id = s.funds["现金"], s.funds["微信"], s.funds["支付宝"], s.funds["银行卡"]
        fin = s.staff("finance", name="小王财务")
        day1 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=2)).isoformat()
        day2 = (dt.date.fromisoformat(s.today) - dt.timedelta(days=1)).isoformat()
        day3 = s.today

        # 同账号提交必须拒绝
        self.refused(422, "同一个账户", move, s, cash_id, cash_id, "50.00")

        t1 = move(s, cash_id, bank_id, "100.00", date=day1, note="周一存行")
        t2 = move(s, bank_id, wx_id, "60.00", date=day2, note="转微信备用")
        t3 = move(fin, wx_id, cash_id, "25.50", date=day2, note="微信提现补零钱")
        t4 = move(fin, cash_id, ali_id, "40.00", date=day3, note="转支付宝采购款")
        t5 = move(s, cash_id, wx_id, "90.00", date=day3, note="作废样本")
        s.post(f"/cash/{t5['id']}/void")

        # 1) 同账号筛选返回空（不报错）
        same_q = s.get("/transfers", from_fund=cash_id, to_fund=cash_id)
        self.assertEqual((same_q["count"], same_q["rows"], D(same_q["total_amount"]), D(same_q["effective_amount"])), (0, [], 0, 0))

        # 2) 按指定调出/调入组合筛选
        c2b = s.get("/transfers", from_fund=cash_id, to_fund=bank_id)
        self.assertEqual([r["id"] for r in c2b["rows"]], [t1["id"]])
        self.assert_export_matches_list(s, from_fund=cash_id, to_fund=bank_id)

        # 3) 选择单账户 + 方向（全部 / 仅调出 / 仅调入），核对有效净额与冲回不计入
        # 现金涉及：t1(出100有效), t3(入25.50有效), t4(出40有效), t5(出90已作废)
        cash_all = s.get("/transfers", fund=cash_id)
        self.assertEqual(cash_all["count"], 4)
        self.assertEqual(D(cash_all["total_amount"]), D("255.50"))
        self.assertEqual(D(cash_all["effective_amount"]), D("165.50"))
        self.assertEqual(D(cash_all["fund_out_amount"]), D("140.00"))
        self.assertEqual(D(cash_all["fund_in_amount"]), D("25.50"))
        self.assertEqual(D(cash_all["fund_net_amount"]), D("-114.50"))
        self.assert_export_matches_list(s, fund=cash_id)

        cash_out = s.get("/transfers", fund=cash_id, direction="out")
        self.assertEqual({r["id"] for r in cash_out["rows"]}, {t1["id"], t4["id"], t5["id"]})
        self.assertEqual((D(cash_out["fund_out_amount"]), D(cash_out["fund_in_amount"]), D(cash_out["fund_net_amount"])),
                         (D("140.00"), D("0"), D("-140.00")))
        self.assert_export_matches_list(s, fund=cash_id, direction="out")

        cash_in = s.get("/transfers", fund=cash_id, direction="in")
        self.assertEqual([r["id"] for r in cash_in["rows"]], [t3["id"]])
        self.assertEqual((D(cash_in["fund_out_amount"]), D(cash_in["fund_in_amount"]), D(cash_in["fund_net_amount"])),
                         (D("0"), D("25.50"), D("25.50")))
        self.assert_export_matches_list(s, fund=cash_id, direction="in")

        # 未选 fund 时带 direction 不报错
        self.assertEqual(s.get("/transfers", direction="out")["count"], 5)

        # 4) 状态、日期区间、制单人、关键字（含多词与特殊字符）组合筛选
        only_done = s.get("/transfers", status="done", since=day2, until=day3)
        self.assertEqual({r["id"] for r in only_done["rows"]}, {t2["id"], t3["id"], t4["id"]})
        self.assert_export_matches_list(s, status="done", since=day2, until=day3)

        only_void = s.get("/transfers", status="void")
        self.assertEqual([r["id"] for r in only_void["rows"]], [t5["id"]])
        self.assertEqual((D(only_void["total_amount"]), D(only_void["effective_amount"]), D(only_void["void_amount"])),
                         (D("90.00"), D("0"), D("90.00")))
        self.assert_export_matches_list(s, status="void")

        by_maker = s.get("/transfers", maker=fin.account)
        self.assertEqual({r["id"] for r in by_maker["rows"]}, {t3["id"], t4["id"]})
        self.assert_export_matches_list(s, maker=fin.account)

        by_q = s.get("/transfers", q="微信 小王财务")
        self.assertEqual([r["id"] for r in by_q["rows"]], [t3["id"]])
        self.assertEqual(s.get("/transfers", q=t1["no"])["rows"][0]["id"], t1["id"])
        self.assertEqual(s.get("/transfers", q="%_'\\")["count"], 0)

        # 日期倒挂与非法状态拒绝 422
        self.refused(422, "开始日期", s.get, "/transfers", since=day3, until=day1)
        self.refused(422, "开始日期", self.export_raw, s, since=day3, until=day1)
        self.refused(422, "", s.get, "/transfers", status="invalid")

        # 5) 排序与分页全量导出验证（列表按 date DESC, id DESC）
        full = s.get("/transfers", size=50)
        self.assertEqual([r["id"] for r in full["rows"]], [t5["id"], t4["id"], t3["id"], t2["id"], t1["id"]])
        self.assert_export_matches_list(s)
        check(self, s.id)

    def test_permissions_own_only_and_visible_funds_anti_inference(self):
        """校验 cash.view、无成本可看、只本人、停用/未登录，以及可见账户缺一边时不可通过任何过滤推断。"""
        s = Shop("权限与可见账户测试")
        cash_id, wx_id, ali_id, bank_id = s.funds["现金"], s.funds["微信"], s.funds["支付宝"], s.funds["银行卡"]

        # 建多类账号（扩容账号数便于测试）
        from .support import rows as raw_rows
        raw_rows("UPDATE company SET seats = 20 WHERE id = $1", s.id, db_name="platform")

        manager = s.staff("manager")  # 有 cash.view + cash.edit，无 see_cost
        viewer = s.staff("sales", perms=["cash.view"], own_only=False)  # 仅看不能改
        own_staff = s.staff("sales", perms=["cash.view", "cash.edit"], own_only=True)  # 仅本人
        keeper = s.staff("keeper")  # 无 cash.view
        buyer = s.staff("buyer")    # 无 cash.view

        t_ab = move(s, cash_id, wx_id, "100.00", note="可见双边AB")
        t_ac = move(s, cash_id, bank_id, "200.00", note="单边不可见AC")
        t_ca = move(s, bank_id, cash_id, "300.00", note="单边不可见CA")
        t_cd = move(s, bank_id, ali_id, "400.00", note="双边不可见CD")
        t_own = move(own_staff, cash_id, wx_id, "55.00", note="仅本人自己开的")

        # 未登录 -> 401
        anon = Client()
        for path in ("/transfers", f"/transfers/{t_ab['id']}", "/export/transfers"):
            self.refused(401, "请先登录", anon.get, path)

        # 无 cash.view -> 403
        for denied in (keeper, buyer):
            for path in ("/transfers", f"/transfers/{t_ab['id']}", "/export/transfers"):
                self.refused(403, "查看资金", denied.get, path)

        # 无成本权限的店长可查、可导、可作废；仅 cash.view 的员工可查可导但 can_void=False 且不能作废
        self.assertEqual(manager.get("/transfers")["count"], 5)
        self.assert_export_matches_list(manager)
        view_list = viewer.get("/transfers")
        self.assertEqual(view_list["count"], 5)
        self.assertTrue(all(not r["can_void"] for r in view_list["rows"]))
        self.assertFalse(viewer.get(f"/transfers/{t_ab['id']}")["can_void"])
        self.assert_export_matches_list(viewer)
        self.refused(403, "登记收付款", viewer.post, f"/cash/{t_ab['id']}/void")

        # 仅本人：只能看到自己经手的 t_own；筛选别人制单人或搜别人单号/备注返回 0；详情 403
        own_res = own_staff.get("/transfers")
        self.assertEqual([r["id"] for r in own_res["rows"]], [t_own["id"]])
        self.assertEqual(D(own_res["effective_amount"]), D("55.00"))
        self.assertEqual(own_staff.get("/transfers", maker=s.account)["count"], 0)
        self.assertEqual(own_staff.get("/transfers", q=t_ab["no"])["count"], 0)
        self.assertEqual(own_staff.get("/transfers", q="可见双边AB")["count"], 0)
        self.refused(403, "不是你经手的", own_staff.get, f"/transfers/{t_ab['id']}")
        own_detail = own_staff.get(f"/transfers/{t_own['id']}")
        self.assertEqual(own_detail["id"], t_own["id"])
        self.assertTrue(own_detail["moves"])
        self.assertTrue(all("after" not in m for m in own_detail["moves"]))
        self.assertTrue(all("after" in m for m in s.get(f"/transfers/{t_own['id']}")["moves"]))
        self.assert_export_matches_list(own_staff)

        # 停用后立即拒绝
        s.put(f"/members/{viewer.account}", {"name": "viewer", "role": "sales", "active": False})
        for path in ("/transfers", f"/transfers/{t_ab['id']}", "/export/transfers"):
            self.refused(403, "已停用", viewer.get, path)

        # 可见账户隔离与“任何一边不可见不可通过过滤推断” + 直接调用权限检查
        from erp import db as erp_db
        from erp import transfer_log
        from erp.rules import Stop

        async def run_scope_checks():
            conn = await asyncpg.connect(DB.url("erp_app", "biz0"))
            try:
                await erp_db._prepare(conn)
                async with conn.transaction():
                    # 1) 直接调用处理函数也显式检查 cash.view（不依赖 @route 包装）
                    me_keeper = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, keeper.account)
                    w_keeper = erp_db.Work(conn, s.id, keeper.account, dict(me_keeper) | {"seats": 20, "expires": dt.date(2099, 1, 1)})
                    for coro in (
                        transfer_log.listing(w_keeper),
                        transfer_log.detail(w_keeper, t_ab["id"]),
                        transfer_log.export_transfers(w_keeper),
                    ):
                        with self.assertRaises(Stop) as st:
                            await coro
                        self.assertEqual(st.exception.status, 403)

                    # 2) 仅可见 [现金, 微信]（银行卡、支付宝不可见）
                    me_boss = await conn.fetchrow("SELECT * FROM enter($1, $2)", s.id, s.account)
                    base_w = erp_db.Work(conn, s.id, s.account, dict(me_boss) | {"seats": 20, "expires": dt.date(2099, 1, 1)})

                    for mode, apply_scope in (
                        ("w.funds", lambda w: setattr(w, "funds", [cash_id, wx_id])),
                        ("w.scopes.funds", lambda w: setattr(w, "scopes", {"funds": [cash_id, wx_id]})),
                        ("w.scopes.fund", lambda w: setattr(w, "scopes", {"fund": [cash_id, wx_id]})),
                    ):
                        w_sub = copy(base_w)
                        apply_scope(w_sub)

                        got = await transfer_log.listing(w_sub)
                        self.assertEqual({r["id"] for r in got["rows"]}, {t_ab["id"], t_own["id"]}, mode)
                        self.assertEqual((got["count"], got["total_amount"], got["effective_amount"]), (2, D("155.00"), D("155.00")), mode)

                        # 从可见账户(现金)调出：只能看到 t_ab 和 t_own，不能看到 t_ac（因为银行卡不可见）
                        out_cash = await transfer_log.listing(w_sub, from_fund=cash_id)
                        self.assertEqual({r["id"] for r in out_cash["rows"]}, {t_ab["id"], t_own["id"]}, mode)
                        self.assertEqual(out_cash["effective_amount"], D("155.00"), mode)

                        # 调入到可见账户(现金)：t_ca(银行卡->现金)不可见，结果必须全 0
                        in_cash = await transfer_log.listing(w_sub, to_fund=cash_id)
                        self.assertEqual((in_cash["count"], in_cash["rows"], in_cash["effective_amount"]), (0, [], D(0)), mode)

                        # 单账户查现金（不限方向）：t_ac 与 t_ca 均不计入净额与条数
                        by_cash = await transfer_log.listing(w_sub, fund=cash_id)
                        self.assertEqual((by_cash["count"], by_cash["fund_out_amount"], by_cash["fund_in_amount"], by_cash["fund_net_amount"]),
                                         (2, D("155.00"), D(0), D("-155.00")), mode)

                        # 用不可见账户 ID 或不存在 ID 过滤：返回完全一致的空结果，不可推断存在性
                        for bad_kw in (
                            {"fund": bank_id}, {"from_fund": bank_id}, {"to_fund": bank_id},
                            {"fund": ali_id}, {"from_fund": cash_id, "to_fund": bank_id},
                            {"fund": 999999999},
                            {"q": "银行卡"}, {"q": t_ac["no"]}, {"q": "单边不可见AC"}, {"q": "单边不可见CA"}, {"q": "双边不可见CD"},
                        ):
                            empty_r = await transfer_log.listing(w_sub, **bad_kw)
                            self.assertEqual((empty_r["count"], empty_r["rows"], empty_r["total_amount"], empty_r["effective_amount"]),
                                             (0, [], D(0), D(0)), f"{mode} {bad_kw}")

                        # 导出也严守可见账户，且筛选不可见账户 ID 时工作簿说明行绝不泄露账户名
                        exp_all = await transfer_log.export_transfers(w_sub)
                        _, _, exp_rows = read_book(exp_all.body)
                        text_all = str(exp_rows)
                        self.assertIn(t_ab["no"], text_all)
                        self.assertNotIn(t_ac["no"], text_all)
                        self.assertNotIn(t_ca["no"], text_all)
                        self.assertNotIn("银行卡", text_all)
                        self.assertNotIn("支付宝", text_all)

                        exp_hidden = await transfer_log.export_transfers(w_sub, fund=bank_id)
                        _, _, hidden_rows = read_book(exp_hidden.body)
                        self.assertEqual(len(hidden_rows), 3)  # 说明 + 表头 + 0 合计
                        self.assertNotIn("银行卡", str(hidden_rows))

                        # 详情：双边可见可读，任意一边不可见均拒绝 403
                        ok_detail = await transfer_log.detail(w_sub, t_ab["id"])
                        self.assertEqual(ok_detail["id"], t_ab["id"])
                        for hidden_id in (t_ac["id"], t_ca["id"], t_cd["id"]):
                            with self.assertRaises(Stop) as st:
                                await transfer_log.detail(w_sub, hidden_id)
                            self.assertEqual(st.exception.status, 403)

                    # 3) 空列表 [] != None：零可见账户、零结果、详情 403
                    w_empty = copy(base_w)
                    w_empty.funds = []
                    empty_all = await transfer_log.listing(w_empty)
                    self.assertEqual((empty_all["count"], empty_all["rows"], empty_all["effective_amount"]), (0, [], D(0)))
                    with self.assertRaises(Stop) as st:
                        await transfer_log.detail(w_empty, t_ab["id"])
                    self.assertEqual(st.exception.status, 403)

                    # 4) 仅通过 money.funds(w) 返回子集时（兼容合并后由 money.funds 限制可见账户）
                    from erp import money as erp_money
                    orig_funds = erp_money.funds

                    async def only_cash_wx(w_arg):
                        got_f = await orig_funds(w_arg)
                        return {"rows": [r for r in got_f["rows"] if r["id"] in (cash_id, wx_id)]}

                    with patch.object(erp_money, "funds", side_effect=only_cash_wx):
                        via_mf = await transfer_log.listing(base_w)
                        self.assertEqual({r["id"] for r in via_mf["rows"]}, {t_ab["id"], t_own["id"]})
                        self.assertEqual(await transfer_log.listing(base_w, fund=bank_id),
                                         {"rows": [], "page": 1, "size": 20, "count": 0, "done_count": 0, "void_count": 0,
                                          "total_amount": D(0), "effective_amount": D(0), "void_amount": D(0),
                                          "fund_out_amount": D(0), "fund_in_amount": D(0), "fund_net_amount": D(0)})
                        with self.assertRaises(Stop) as st:
                            await transfer_log.detail(base_w, t_ac["id"])
                        self.assertEqual(st.exception.status, 403)
            finally:
                await conn.close()

        asyncio.run(run_scope_checks())
        check(self, s.id)

    def test_cross_company_isolation_and_concurrent_export(self):
        """跨租户隔离：列表、筛选、详情、并发导出和双企业员工切换互不串数。"""
        a, b = Shop("甲公司"), Shop("乙公司")
        a.put("/settings", {"print_title": "甲商贸抬头"})
        b.put("/settings", {"print_title": "乙贸易抬头"})

        ta = move(a, a.funds["现金"], a.funds["银行卡"], "111.11", note="甲专属调拨")
        ta2 = move(a, a.funds["微信"], a.funds["现金"], "33.33", note="甲第二笔调拨")
        tb = move(b, b.funds["微信"], b.funds["支付宝"], "222.22", note="乙专属调拨")

        # 跨企业详情 404，跨企业账户/单号筛选不串数据
        self.refused(404, "找不到", b.get, f"/transfers/{ta['id']}")
        self.refused(404, "找不到", a.get, f"/transfers/{tb['id']}")
        for kw in ({"fund": a.funds["现金"]}, {"from_fund": a.funds["现金"]}, {"to_fund": a.funds["银行卡"]}, {"q": ta2["no"]}, {"q": "甲专属调拨"}):
            r = b.get("/transfers", **kw)
            self.assertEqual((r["count"], r["rows"], D(r["effective_amount"])), (0, [], 0), kw)
        # 即使单号相同(ZZ...-001)，乙企业也只查到自己的 tb，绝不串到甲企业的 ta
        same_no = b.get("/transfers", q=ta["no"])
        self.assertEqual([r["id"] for r in same_no["rows"]], [tb["id"]])

        # 并发导出不串数
        with ThreadPoolExecutor(4) as pool:
            futs = [pool.submit(self.export_raw, who) for who in (a, b, a, b)]
            raws = [f.result().content for f in futs]

        for raw, tag, other_tag, want in (
            (raws[0], "甲", "乙", D("144.44")),
            (raws[1], "乙", "甲", D("222.22")),
            (raws[2], "甲", "乙", D("144.44")),
            (raws[3], "乙", "甲", D("222.22")),
        ):
            _, _, sheet_rows = read_book(raw)
            txt = str(sheet_rows)
            self.assertIn(f"{tag}专属调拨", txt)
            self.assertNotIn(f"{other_tag}专属调拨", txt)
            self.assertEqual(num_cell(sheet_rows[-1][5]), want)

        # 同一员工在两家企业任职，切换后仅导出当前企业
        fin = a.staff("finance")
        code = b.post("/members", {"phone": fin.phone, "name": "兼职财务", "role": "finance"})["code"]
        fin.post("/join", {"company": b.id, "code": code, "password": "onlyme123"})
        fin = Client().login(fin.phone, "onlyme123")

        fin.post("/choose", {"company": a.id})
        _, _, rows_a = self.assert_export_matches_list(fin)
        self.assertIn("甲专属调拨", str(rows_a))
        self.assertNotIn("乙专属调拨", str(rows_a))

        fin.post("/choose", {"company": b.id})
        _, _, rows_b = self.assert_export_matches_list(fin)
        self.assertIn("乙专属调拨", str(rows_b))
        self.assertNotIn("甲专属调拨", str(rows_b))

        check(self, a.id)
        check(self, b.id)

    def test_export_cells_formula_leading_zeros_empty_and_row_limit(self):
        """核对导出单元格类型、等号防公式注入、前导零保留、空结果与超限 413 拒绝。"""
        s = Shop("导出单元格与超限测试")
        s.put("/settings", {"print_title": "前导零商行"})
        lead_fund = s.post("/funds", {"name": "001对公户"})["id"]
        eq_fund = s.post("/funds", {"name": "=1+1账户"})["id"]

        t1 = move(s, lead_fund, eq_fund, "88.45", note="=SUM(A1:A2)")
        t2 = move(s, eq_fund, lead_fund, "12.05", note="000123")
        t3 = move(s, s.funds["现金"], lead_fund, "50.00", note="将被作废")
        s.post(f"/cash/{t3['id']}/void")

        _, ws, sheet_rows = self.assert_export_matches_list(s)
        self.assertIn("前导零商行", sheet_rows[0][0])

        # 检查单元格类型：金额/有效金额为数值，等号和前导零均为文字（绝不变成公式或丢失前导零）
        by_no = {}
        for row_cells in list(ws.iter_rows())[2:-1]:
            by_no[row_cells[0].value] = row_cells

        c1 = by_no[t1["no"]]
        self.assertEqual((c1[0].data_type, c1[2].value, c1[2].data_type), ("s", "001对公户", "s"))
        self.assertEqual((c1[3].value, c1[3].data_type), ("=1+1账户", "s"))
        self.assertEqual((c1[4].data_type, num_cell(c1[4].value)), ("n", D("88.45")))
        self.assertEqual((c1[5].data_type, num_cell(c1[5].value)), ("n", D("88.45")))
        self.assertEqual((c1[8].value, c1[8].data_type), ("=SUM(A1:A2)", "s"))

        c2 = by_no[t2["no"]]
        self.assertEqual((c2[8].value, c2[8].data_type), ("000123", "s"))

        c3 = by_no[t3["no"]]
        self.assertEqual((c3[4].data_type, num_cell(c3[4].value)), ("n", D("50.00")))
        self.assertEqual((c3[5].data_type, num_cell(c3[5].value)), ("n", D("0")))
        self.assertEqual(c3[6].value, "已作废")

        # 空期间导出：表头与 0 合计行完整
        _, _, empty_rows = self.assert_export_matches_list(s, since="2020-01-01", until="2020-01-31")
        self.assertEqual(len(empty_rows), 3)
        self.assertEqual((num_cell(empty_rows[-1][4]), num_cell(empty_rows[-1][5])), (D(0), D(0)))

        # 超限拒绝 413（不静默截断）
        from erp import transfer_log
        self.assertEqual(transfer_log.EXPORT_MAX, 20000)
        with patch.object(transfer_log, "EXPORT_MAX", 2):
            self.refused(413, "最多导出 2 条", self.export_raw, s)

        check(self, s.id)


if __name__ == "__main__":
    unittest.main()
