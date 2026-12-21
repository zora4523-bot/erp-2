"""经营利润导出 Excel。直接复用经营利润报表口径，不另算利润。"""
import datetime as dt
from decimal import Decimal

from fastapi import APIRouter, Response

from . import reports, sheets
from .auth import route
from .db import Work
from .rules import ZERO

router = APIRouter(prefix="/api")

HEAD = ["分类", "项目", "金额", "说明"]


def _neg(x: Decimal) -> Decimal:
    return ZERO if x == 0 else -x


def build_rows(r: dict) -> list[list]:
    income_items = [["其他收入明细", i["name"], i["amount"], "明细"] for i in r["items"] if i["type"] == "income"]
    expense_items = [["费用支出明细", i["name"], _neg(i["amount"]), "明细"] for i in r["items"] if i["type"] == "expense"]
    difference = [["其他损益", "进货退货差额", _neg(r["purchase_difference"]), "退货成本与退款之差，损失为负"]] if "purchase_difference" in r else []
    return [
        ["销售", "销售额", r["sale"], f"销售单 {r['orders']} 张"],
        ["销售", "销售退货", _neg(r["sale_return"]), "减项"],
        ["销售", "销售净额", r["revenue"], "已扣除销售退货"],
        ["成本", "卖出商品的成本", _neg(r["cost"]), "退货冲回成本" if r["cost"] < 0 else "减项"],
        ["汇总", "毛利", r["gross"], "已扣除销售成本"],
        ["其他收入", "其他收入", r["income"], "加项"],
        *income_items,
        ["费用支出", "费用支出", _neg(r["expense"]), "减项"],
        *expense_items,
        *difference,
        ["其他损益", "收款时少收的优惠", _neg(r["receive_discount"]), "减项"],
        ["其他损益", "付款时供应商给的优惠", r["pay_discount"], "加项"],
        ["其他损益", "盘点盈亏", r["counted"], "盘盈为正，盘亏为负"],
        ["其他损益", "报损、赠送、自用等出库", _neg(r["stock_out"]), "减项"],
        ["其他损益", "其他入库", r["stock_in"], "不含期初库存"],
        ["其他损益", "成本尾差", r["fix"], "零头与负库存补差"],
        ["汇总", "利润", r["net"], "按单据日期计算的经营利润"],
    ]


@route(router, "GET", "/export/profit", "report.view", response_class=Response,
       responses={200: {"description": "经营利润 Excel 工作簿", "content": {sheets.XLSX: {"schema": {"type": "string", "format": "binary"}}}}})
async def export_profit(w: Work, since: dt.date, until: dt.date):
    r = await reports.profit(w, since=since, until=until)
    title = w.settings.get("print_title") or w.me["tenant_name"]
    note = f"经营利润　{title}　{since} 至 {until}　按单据日期算，货款收没收到都算进来（销售单 {r['orders']} 张）"
    return await sheets.sheet("经营利润", HEAD, build_rows(r), note)
