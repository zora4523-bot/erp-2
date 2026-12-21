"""厂商后台：给买家开通企业、续费、加账号、暂停。只有我们自己的账号能进。"""
import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .auth import PHONE, Who, create_company, current, make_password, set_password
from .db import ZONE, Args, Reply, home, platform, pools
from .rules import Stop

router = APIRouter(prefix="/api/vendor")


async def staff(who: Annotated[Who, Depends(current)]) -> Who:
    if not await platform().fetchval("SELECT vendor FROM account WHERE id = $1", who.account):
        raise Stop(403, "没有权限")
    return who


Staff = Annotated[Who, Depends(staff)]


@router.get("/companies")
async def companies(who: Staff, q: str = "", page: Annotated[int, Query(ge=1)] = 1, size: Annotated[int, Query(ge=1, le=200)] = 30):
    a = Args()
    where = "true"
    if q := q.strip():
        like = a(f"%{q}%")
        where = f"(c.name ILIKE {like} OR a.phone LIKE {like} OR a.name ILIKE {like} OR c.note ILIKE {like})"
    count = await platform().fetchval(f"SELECT count(*) FROM company c JOIN account a ON a.id = c.owner WHERE {where}", *a.values)
    rows = await platform().fetch(f"""SELECT c.id, c.name, c.seats, c.expires, c.frozen, c.note, c.state, c.created_at, a.name AS owner_name, a.phone FROM company c JOIN account a ON a.id = c.owner
        WHERE {where} ORDER BY c.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
    return Reply({"rows": [dict(r) for r in rows], "count": count, "page": page, "size": size, "today": dt.datetime.now(ZONE).date()})


class NewCompany(BaseModel):
    phone: str = Field(pattern=PHONE)
    password: str = Field(min_length=8, max_length=100)
    owner: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    seats: int = Field(ge=1, le=10000)
    expires: dt.date
    note: str = Field(default="", max_length=500)


@router.post("/companies")
async def add(who: Staff, body: NewCompany):
    _, company = await create_company(body.phone, body.password, body.owner, body.name, body.seats, body.expires, body.note)
    return Reply({"id": company})


class ResetIn(BaseModel):
    phone: str = Field(pattern=PHONE)
    password: str = Field(min_length=8, max_length=100)


@router.post("/password")
async def reset(who: Staff, body: ResetIn):
    """客户忘了密码，或者手机号被别人抢先注册过：核实是本人以后，我们替他设一个新的。"""
    a = await platform().fetchrow("SELECT id, name, vendor FROM account WHERE phone = $1", body.phone)
    if a is None or a["vendor"]:
        raise Stop(404, "这个手机号还没有注册" if a is None else "我们自己人的账号不能在这里改")
    hashed = await make_password(body.password)
    async with platform().acquire() as c, c.transaction():
        await set_password(c, a["id"], hashed, temp=True)
    return Reply({"name": a["name"]})


class CompanyEdit(BaseModel):
    seats: int = Field(ge=1, le=10000)
    expires: dt.date
    frozen: bool = False
    note: str = Field(default="", max_length=500)


@router.put("/companies/{ref}")
async def edit(who: Staff, ref: int, body: CompanyEdit):
    """平台库和业务库各记一份。中途断了再点一次保存就一致了。"""
    if not await platform().fetchval("UPDATE company SET seats = $2, expires = $3, frozen = $4, note = $5 WHERE id = $1 RETURNING id", ref, body.seats, body.expires, body.frozen, body.note):
        raise Stop(404, "找不到这家企业")
    async with pools[await home(ref)].acquire() as db, db.transaction():
        await db.execute("SELECT set_config('app.company', $1, true)", str(ref))
        await db.execute("UPDATE tenant SET seats = $2, expires = $3, frozen = $4 WHERE id = $1", ref, body.seats, body.expires, body.frozen)
    return Reply({"ok": True})


@router.get("/companies/{ref}")
async def usage(who: Staff, ref: int):
    """只给数量，不看客户的业务内容。"""
    async with pools[await home(ref)].acquire() as db, db.transaction():
        await db.execute("SELECT set_config('app.company', $1, true)", str(ref))
        r = await db.fetchrow("""SELECT (SELECT count(*) FROM member WHERE active) AS members, (SELECT count(*) FROM warehouse WHERE active) AS warehouses, (SELECT count(*) FROM product) AS products,
            (SELECT count(*) FROM doc) AS docs, (SELECT max(at) FROM log) AS last_used""")
    return Reply(dict(r))
