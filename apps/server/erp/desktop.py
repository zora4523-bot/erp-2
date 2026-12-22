"""Windows 客户端专用接口：启动时协商版本，断网以后按原编号查单。"""
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints

from . import docs, invoices, money, vouchers, windows
from .auth import route
from .db import Reply, Work
from .rules import Stop

router = APIRouter(prefix="/api/desktop")


@router.get("/capabilities")
async def capabilities():
    """不用登录。客户端开机先问一次：约定版本不认识、版本太旧就停在升级页，不往下走。"""
    return Reply({"contract": windows.CONTRACT, "minimum": windows.minimum(), "features": windows.FEATURES})


class LookupIn(BaseModel):
    kind: Literal["doc", "cash", "voucher", "invoice"]
    key: Annotated[str, StringConstraints(min_length=8, max_length=64, pattern=r"^[0-9A-Za-z-]+$")]


async def _doc(w: Work, ref: int):
    d = await w.db.fetchrow("SELECT d.type, d.maker, d.prepared_by, d.salesman, d.warehouse, d.to_warehouse, d.paid, p.kind AS party_kind, t.points FROM doc d LEFT JOIN party p ON p.id = d.party LEFT JOIN retail_ticket t ON t.doc = d.id WHERE d.id = $1", ref)
    docs.may_read(w, d)
    return {} if d["points"] is None else {"paid": d["paid"], "points": d["points"]}


async def _cash(w: Work, ref: int):
    w.need("cash.view")
    await money.mine(w, ref)


async def _voucher(w: Work, ref: int):
    w.need("cash.view")
    v = await vouchers.get(w, ref)
    return {"id": v["cash"], "voucher": ref} if v["type"] == "recharge" and v["cash"] else {}


async def _invoice(w: Work, ref: int):
    side = await w.db.fetchval("SELECT side FROM invoice WHERE id = $1", ref)
    invoices.gate(w, side)
    if not await invoices._visible(w, ref, side):
        raise Stop(403, "这张发票不在你的范围内")


CHECKS = {"doc": _doc, "cash": _cash, "voucher": _voucher, "invoice": _invoice}


@route(router, "POST", "/lookup")
async def lookup(w: Work, body: LookupIn):
    """没收到回复的那次提交到底存上没有。只查本人提交的，只给单号和状态，不改任何数据。

    not_found 只说明在本人能查的范围里没有这个编号，不能当成“一定没存上”：请求可能还在路上。
    别人提交过同一个编号也答 not_found，不透露那张单存在。
    reply 是用同一份内容再交一次会得到的答复，客户端直接拿它当那次提交的结果；id 始终是 kind 那张表里的编号。
    """
    row = await w.db.fetchrow(f"SELECT id, no, status, maker FROM {body.kind} WHERE key = $1", body.key)     # kind 只能是上面四个
    if row is None or row["maker"] != w.account:
        return {"state": "not_found"}
    try:
        more = await CHECKS[body.kind](w, row["id"]) or {}
    except Stop as e:
        if e.status not in (403, 404):
            raise
        return {"state": "forbidden"}
    found = {k: row[k] for k in ("id", "no", "status")}
    return {"state": "found", **found, "reply": more if "voucher" in more else found | more}
