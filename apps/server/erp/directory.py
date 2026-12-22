"""门店、业务员和可复用选项。编号与登录职员分开，业务员没有登录权限。"""

from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, StringConstraints

from .auth import route
from .db import Work
from .rules import Stop

router = APIRouter(prefix="/api")
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class BusinessInfo(BaseModel):
    bank: str = Field("", max_length=100)
    bank_account: str = Field("", max_length=80)
    account_name: str = Field("", max_length=100)
    tax_id: str = Field("", max_length=40)
    invoice_title: str = Field("", max_length=100)
    invoice_address: str = Field("", max_length=200)
    invoice_phone: str = Field("", max_length=40)
    email: str = Field("", max_length=100)


class Store(BusinessInfo):
    name: Name
    active: bool = True
    phone: str = Field("", max_length=40)
    contact: str = Field("", max_length=40)
    address: str = Field("", max_length=200)


class Destination(BaseModel):
    contact: str = Field("", max_length=40)
    phone: str = Field("", max_length=40)
    address: str = Field(min_length=1, max_length=200)
    default: bool = False


class Profile(BusinessInfo):
    group: str = Field("", max_length=60)
    grade: str = Field("", max_length=60)
    addresses: list[Destination] = Field(default=[], max_length=40)


class Person(BaseModel):
    name: Name
    active: bool = True
    phone: str = Field("", max_length=40)
    store: int | None = None


class Choice(BaseModel):
    name: Name
    kind: Literal["unit", "brand", "attribute", "customer", "supplier", "grade"]
    options: list[Name] = Field(default=[], max_length=100)
    active: bool = True


def require_store_scope(w, ref):
    if "stores" in w.scopes and ref not in w.scopes["stores"]:
        raise Stop(422, "请选择授权范围内的门店")


async def check_store(w, ref):
    require_store_scope(w, ref)
    if ref is not None and not await w.db.fetchval("SELECT active FROM store WHERE id=$1", ref):
        raise Stop(422, "门店不存在或已停用")


async def check_person(w, ref):
    if ref is None or ref == w.account:
        return
    if ref > 0:
        w.allowed("employees", ref)
        row = await w.db.fetchrow("SELECT active,store FROM member WHERE account=$1", ref)
    else:
        row = await w.db.fetchrow("SELECT active,store FROM salesperson WHERE id=$1", ref)
    if not row or not row["active"]:
        raise Stop(422, "请选有效的业务员或职员")
    if "stores" in w.scopes and row["store"] not in w.scopes["stores"]:
        raise Stop(403, "不在门店范围内")


async def save(w: Work, ref, body):
    if isinstance(body, Store):
        if ref is None and "stores" in w.scopes:
            raise Stop(403, "门店范围受限，不能新增门店")
        table, label = "store", "门店"
        row = dict(name=body.name, active=body.active, info=body.model_dump(exclude={"name", "active"}))
        if (
            not body.active
            and ref
            and await w.db.fetchval(
                """SELECT EXISTS(SELECT FROM warehouse WHERE store=$1 AND active)
            OR EXISTS(SELECT FROM member WHERE store=$1 AND active) OR EXISTS(SELECT FROM salesperson WHERE store=$1 AND active)""",
                ref,
            )
        ):
            raise Stop(409, "请先调整门店下的仓库和人员")
    elif isinstance(body, Person):
        table, label, row = "salesperson", "业务员", body.model_dump()
        await check_store(w, body.store)
    else:
        table, label, row = "directory", "基础资料", body.model_dump()
        w.need(
            body.kind + ".edit"
            if body.kind in ("customer", "supplier")
            else "customer.edit"
            if body.kind == "grade"
            else "product.edit"
        )
        if (body.kind == "attribute") != bool(body.options) or len(body.options) != len(set(body.options)):
            raise Stop(422, "仅属性要填写选项，且不能重复或留空")
        if ref and await w.db.fetchval("SELECT kind FROM directory WHERE id=$1", ref) != body.kind:
            raise Stop(422, "资料类型不能更改")
    if ref is None:
        vals = ", ".join(f"${i + 2}" for i in range(len(row)))
        ref = await w.db.fetchval(
            f"INSERT INTO {table}(company, {', '.join(row)}) VALUES ($1, {vals}) RETURNING id", w.company, *row.values()
        )
    else:
        sets = ", ".join(f"{k}=${i + 2}" for i, k in enumerate(row))
        if not await w.db.fetchval(f"UPDATE {table} SET {sets} WHERE id=$1 RETURNING id", ref, *row.values()):
            raise Stop(404, "找不到这个" + label)
    await w.log("保存" + label, body.name)
    return {"id": ref}


@route(router, "GET", "/stores")
async def stores(w: Work):
    rows = await w.db.fetch("SELECT id,name,active,info FROM store ORDER BY active DESC,id")
    return {
        "rows": [
            dict(id=r["id"], name=r["name"], active=r["active"])
            | (r["info"] if w.can("setting.edit") else {k: r["info"].get(k) for k in ("phone", "address", "contact")})
            for r in rows
        ]
    }


@route(router, "POST", "/stores", "setting.edit")
async def add_store(w: Work, body: Store):
    return await save(w, None, body)


@route(router, "PUT", "/stores/{ref}", "setting.edit")
async def edit_store(w: Work, ref: int, body: Store):
    return await save(w, ref, body)


@route(router, "GET", "/salespeople")
async def people(w: Work):
    rows = await w.db.fetch("SELECT id,name,active,store,phone FROM salesperson ORDER BY active DESC,id DESC")
    return {"rows": [dict(r) if w.can("member.edit") else {k: r[k] for k in ("id", "name", "active", "store")} for r in rows]}


@route(router, "POST", "/salespeople", "member.edit")
async def add_person(w: Work, body: Person):
    return await save(w, None, body)


@route(router, "PUT", "/salespeople/{ref}", "member.edit")
async def edit_person(w: Work, ref: int, body: Person):
    return await save(w, ref, body)


@route(router, "GET", "/directory")
async def directory(w: Work):
    return {"rows": await w.db.fetch("SELECT id,name,kind,options,active FROM directory ORDER BY kind,active DESC,id")}


@route(router, "POST", "/directory")
async def add_choice(w: Work, body: Choice):
    return await save(w, None, body)


@route(router, "PUT", "/directory/{ref}")
async def edit_choice(w: Work, ref: int, body: Choice):
    return await save(w, ref, body)


@route(router, "GET", "/members/options", "member.edit")
async def scope_options(
    w: Work,
    kind: Literal["customers", "suppliers", "employees", "stores", "stock", "transfer", "funds"],
    q: str = "",
    page: int = 1,
):
    """范围编辑器只取可授权名称，每次最多 50 项，不加载交易额、税号、电话或余额。"""
    if page < 1 or page > 100000:
        raise Stop(422, "页码无效")
    table = {
        "customers": "party",
        "suppliers": "party",
        "employees": "member",
        "stores": "store",
        "stock": "warehouse",
        "transfer": "warehouse",
        "funds": "fund",
    }[kind]
    column = "account" if table == "member" else "id"
    clauses = ["active", "name ILIKE $1"]
    args = ["%" + q[:80] + "%"]
    if table == "party":
        clauses.append("kind='customer'" if kind == "customers" else "kind='supplier'")
        if kind == "customers" and w.own:
            args.append(w.account)
            clauses.append(f"(salesman IS NULL OR salesman=${len(args)})")
    allowed = w.stock_warehouses if kind == "stock" else w.scopes.get(kind)
    if allowed is not None:
        args.append(allowed)
        clauses.append(f"{column}=ANY(${len(args)}::bigint[])")
    if table == "member" and "stores" in w.scopes:
        args.append(w.scopes["stores"])
        clauses.append(f"store=ANY(${len(args)}::bigint[])")
    args.append((page - 1) * 50)
    rows = await w.db.fetch(
        f"""SELECT {column} AS id,name FROM {table} WHERE {" AND ".join(clauses)}
        ORDER BY name,{column} LIMIT 51 OFFSET ${len(args)}""",
        *args,
    )
    return {"rows": rows[:50], "more": len(rows) > 50}
