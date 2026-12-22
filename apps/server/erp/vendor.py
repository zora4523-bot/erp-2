"""厂商后台：给买家开通企业、续费、加账号、暂停，远程下发页面。只有我们自己的账号能进。"""
import datetime as dt
import json
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from . import API, bundles, config
from .auth import PHONE, clear_guard, create_company, make_password, open_books, set_password
from .catalog import take
from .db import ZONE, Args, Reply, books, home, platform
from .ops_auth import StaffWho, check_perm, is_staff_or_vendor, require_staff
from .ops_config import COMPANY_STATUS, OPEN
from .ops_governance import Amount, RequestKey, contains, request_mark
from .rules import Stop

router = APIRouter(prefix="/api/vendor")


@router.get("/companies")
async def companies(
    who: Annotated[StaffWho, require_staff("company.read")],
    q: str = "",
    purpose: Literal["customer", "test", "demo"] | None = None,
    sub_kind: Literal["trial", "paid", "gift"] | None = None,
    status: Literal["active", "expiring", "expired", "frozen", "stuck", "closed"] | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=200)] = 30,
):
    """可以按完整手机号搜，但不管什么角色，返回的手机号都只有脱敏后的。
    status 和概览的数字同一口径：正常使用、7 天内到期、已到期、已暂停、开通卡住。查 7 天内到期时先到期的排前面。
    已注销的平时不列出来，要查时选“已注销”。"""
    from .ops_governance import mask_phone

    today = dt.datetime.now(ZONE).date()
    a = Args()
    conds = ["true" if status == "closed" else OPEN]
    if q := q.strip():
        like = a(contains(q))
        conds.append(f"(c.name ILIKE {like} OR a.phone LIKE {like} OR a.name ILIKE {like} OR c.note ILIKE {like} OR c.id::text = {a(q)})")
    if purpose is not None:
        conds.append(f"c.purpose = {a(purpose)}")
    if sub_kind is not None:
        conds.append(f"c.sub_kind = {a(sub_kind)}")
    if status is not None:
        cond = COMPANY_STATUS[status]
        conds.append(cond.replace("{today}", a(today)) if "{today}" in cond else cond)
    where = " AND ".join(conds)
    count = await platform().fetchval(f"SELECT count(*) FROM company c JOIN account a ON a.id = c.owner WHERE {where}", *a.values)
    rows = await platform().fetch(f"""SELECT c.id, c.name, c.seats, c.expires, c.trial, c.plan, c.purpose, c.sub_kind, c.version, c.frozen, c.note, c.state, ({COMPANY_STATUS['stuck']}) AS opening_stuck, c.created_at, a.name AS owner_name, a.phone FROM company c JOIN account a ON a.id = c.owner
        WHERE {where} ORDER BY {'c.expires, ' if status == 'expiring' else ''}c.id DESC LIMIT {a(size)} OFFSET {a((page - 1) * size)}""", *a.values)
    return Reply({"rows": [dict(r) | {"phone": mask_phone(r["phone"])} for r in rows], "count": count, "page": page, "size": size, "today": today})


class NewCompany(BaseModel):
    trial: bool = False
    plan: str = Field("标准版", min_length=1, max_length=50)
    purpose: Literal["customer", "test", "demo"] = "customer"
    sub_kind: Literal["trial", "paid", "gift"] | None = None
    phone: str = Field(pattern=PHONE)
    password: str = Field(min_length=8, max_length=100)
    owner: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    seats: int = Field(ge=1, le=10000)
    expires: dt.date
    note: str = Field(default="", max_length=500)
    amount: Amount = None      # 人工登记，写进台账，不代表已经到账
    ref_no: str = Field(default="", max_length=100)
    existing: Literal["keep", "reset"] | None = None      # 手机号已有账号时必填：保留原密码，还是换成 password
    reason: str = Field(default="", max_length=500)       # 重设已有账号的密码时必填
    request: RequestKey = None


async def _made_before(who: StaffWho, body: NewCompany) -> Reply | None:
    """同一个提交编号已经开过，就告诉他开好的是哪家，不再开第二家。"""
    done = body.request and await platform().fetchrow("SELECT l.company, l.actor, l.kind, l.request_mark, c.state FROM company_ledger l JOIN company c ON c.id = l.company WHERE l.request = $1", body.request)
    if not done:
        return None
    if (done["actor"], done["kind"]) != (who.account, "create"):
        raise Stop(409, "提交编号重复，请关掉表单重新填写", code="request_used")
    if done["request_mark"] != request_mark(body):
        raise Stop(409, f"上一次提交已经按原来的内容开通（编号 {done['company']}），这次改的没有保存。请关掉表单，到企业详情或用户管理里核对、更正", code="request_changed")
    return Reply({"id": done["company"], "opening": done["state"] == "opening", "repeated": True})


@router.post("/companies")
async def add(who: Annotated[StaffWho, require_staff("company.create")], body: NewCompany):
    from .ops_governance import log_audit

    if body.expires < dt.datetime.now(ZONE).date():
        raise Stop(422, "到期日不能早于今天")
    if done := await _made_before(who, body):
        return done
    reason = body.reason.strip()
    if body.existing == "reset":
        check_perm(who, "account.manage")
        if not reason:
            raise Stop(422, "重设已有账号的密码，请填写原因")

    async def _on_created(c, aid: int, cid: int, purpose: str, sub_kind: str, trial: bool, used: bool):
        note = body.note.strip()
        if used and body.existing == "reset":
            await log_audit(c, who.account, "account.password_reset", target_company=cid, target_account=aid, after_data={"temp": True}, reason=reason)
        await c.execute(
            """INSERT INTO company_ledger(company, actor, kind, delta_seats, new_expires, amount, ref_no, note, request, request_mark)
               VALUES ($1, $2, 'create', $3, $4, $5, $6, $7, $8, $9)""",
            cid, who.account, body.seats, body.expires, body.amount, body.ref_no.strip(), note, body.request, request_mark(body) if body.request else None,
        )
        await log_audit(
            c,
            who.account,
            "company.create",
            target_company=cid,
            target_account=aid,
            after_data={
                "name": body.name.strip(),
                "owner": body.owner.strip(),
                "seats": body.seats,
                "expires": body.expires,
                "plan": body.plan.strip(),
                "purpose": purpose,
                "sub_kind": sub_kind,
                "trial": trial,
            } | ({} if body.amount is None else {"amount": body.amount}) | ({"existing": body.existing} if used else {}),
            reason=note,
            ref_no=body.ref_no,
        )

    try:
        _, company = await create_company(
            body.phone,
            body.password,
            body.owner,
            body.name,
            body.seats,
            body.expires,
            body.note,
            trial=body.trial,
            plan=body.plan,
            purpose=body.purpose,
            sub_kind=body.sub_kind,
            existing=body.existing,
            on_created=_on_created,
        )
    except (Stop, asyncpg.UniqueViolationError):
        if done := await _made_before(who, body):       # 两次点得太近，第一次刚好在这中间开好
            return done
        raise
    opening = await platform().fetchval("SELECT state = 'opening' FROM company WHERE id = $1", company)
    return Reply({"id": company, "opening": opening})


@router.post("/companies/{ref}/open")
async def reopen(who: Annotated[StaffWho, require_staff("company.create")], ref: int):
    """开通断在第二步的，接着开完。已经开好的不受影响。"""
    from .ops_governance import log_audit

    state = await platform().fetchval("SELECT state FROM company WHERE id = $1", ref)
    if state is None:
        raise Stop(404, "找不到这家企业")
    if state == "closed":
        raise Stop(409, "这家企业已经注销，不能再开通")
    if state == "opening":
        await open_books(ref)
        await log_audit(platform(), who.account, "company.open", target_company=ref, before_data={"state": "opening"}, after_data={"state": "active"})
    return Reply({"ok": True})


class ResetIn(BaseModel):
    phone: str = Field(pattern=PHONE)
    password: str = Field(min_length=8, max_length=100)
    reason: str = Field(min_length=1, max_length=500)


@router.post("/password")
async def reset(who: Annotated[StaffWho, require_staff("account.manage")], body: ResetIn):
    """客户忘了密码，或者手机号被别人抢先注册过：核实是本人以后，我们替他设一个新的。"""
    from .ops_governance import log_audit

    reason = body.reason.strip()
    if not reason:
        raise Stop(422, "请填写操作原因")
    a = await platform().fetchrow("SELECT id, name, vendor, disabled FROM account WHERE phone = $1", body.phone)
    if a is None:
        raise Stop(404, "这个手机号还没有注册")
    if a["vendor"] or await is_staff_or_vendor(platform(), a["id"]):
        raise Stop(403, "我们自己人的账号不能在这里改")
    if a["disabled"]:
        raise Stop(403, "这个账号已被封禁，重设密码也登不进去，请先由管理员解封")
    hashed = await make_password(body.password)
    async with platform().acquire() as c, c.transaction():
        await set_password(c, a["id"], hashed, temp=True)
        unlocked = await clear_guard(c, a["id"], body.phone)      # 客户多半是连输错才来找我们的，不清掉新密码也要等 10 分钟
        await log_audit(
            c,
            who.account,
            "account.password_reset",
            target_account=a["id"],
            after_data={"temp": True} | ({"cleared": unlocked} if unlocked else {}),
            reason=reason,
        )
    return Reply({"name": a["name"]})


@router.get("/companies/{ref}")
async def usage(who: Annotated[StaffWho, require_staff("company.read")], ref: int):
    """只给数量，不看客户的业务内容。"""
    async with books((await home(ref))["db"]).acquire() as db, db.transaction():
        await db.execute("SELECT set_config('app.company', $1, true)", str(ref))
        await db.execute("SELECT set_config('app.edition',edition::text,true) FROM tenant WHERE id=$1",ref)
        r = await db.fetchrow("""SELECT (SELECT count(*) FROM member WHERE active) AS members, (SELECT count(*) FROM warehouse WHERE active) AS warehouses, (SELECT count(*) FROM product) AS products,
            (SELECT count(*) FROM doc) AS docs, (SELECT max(at) FROM log) AS last_used""")
    return Reply(dict(r))


# ---------- 页面版本 ----------

@router.get("/bundles")
async def bundle_list(who: Annotated[StaffWho, require_staff("bundle.manage")]):
    """各版本的状态和失败次数，各平台各版本有多少个登录在用"""
    rows = await platform().fetch("""SELECT b.version, b.state, b.companies, b.note, b.min_native, b.api, b.signature <> '' AS signed, b.manifest, b.failures, b.created_at, a.name AS created_by, b.changed_at
        FROM bundle b LEFT JOIN account a ON a.id = b.created_by""")
    usage = await platform().fetch("""SELECT split_part(client, ' ', 1) AS platform, split_part(client, ' ', 2) AS version, count(*) FROM session
        WHERE expires_at > now() AND client <> '' GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2""")
    out = []
    for r in sorted(rows, key=lambda r: bundles.key(r["version"]), reverse=True):
        m = json.loads(r["manifest"])
        out.append({k: v for k, v in r.items() if k != "manifest"} | {"server": m["server"], "size": sum(f["size"] for f in m["files"])})
    return Reply({"rows": out, "usage": [dict(u) for u in usage], "dist": bundles.dist(), "api": API, "min": config.MIN_APP_VERSION})


@router.post("/bundles", openapi_extra={"requestBody": {"required": True, "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}})
async def upload_bundle(who: Annotated[StaffWho, require_staff("bundle.manage")], request: Request, note: Annotated[str, Query(max_length=500)] = ""):
    """上传 make bundle 打的页面包，正文就是 zip。先存成草稿，谁也收不到"""
    from .ops_governance import log_audit

    data = await take(request, bundles.MAX_BYTES, "页面包太大了，最多 30 MB")
    raw, sig, m = await bundles.accept(data)
    note_clean = note.strip()
    async with platform().acquire() as c, c.transaction():
        ver = await c.fetchval(
            """INSERT INTO bundle(version, min_native, api, manifest, signature, zip, note, created_by, changed_by) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $8)
               ON CONFLICT (version) DO NOTHING RETURNING version""",
            m["version"], m["minNative"], m["api"], raw, sig, data, note_clean, who.account,
        )
        if not ver:
            raise Stop(409, f"版本 {m['version']} 已经上传过了，请把 apps/web/package.json 的版本号调高再打包")
        await log_audit(
            c,
            who.account,
            "bundle.upload",
            after_data={"version": ver, "min_native": m["minNative"], "api": m["api"], "state": "draft"},
            reason=note_clean,
        )
    return Reply({"version": m["version"]})


class BundleEdit(BaseModel):
    state: Literal["draft", "pilot", "live", "withdrawn"]
    companies: list[int] = Field(default=[], max_length=1000)
    note: str = Field(default="", max_length=500)
    reason: str = Field(default="", max_length=500)


@router.put("/bundles/{version}")
async def edit_bundle(who: Annotated[StaffWho, require_staff("bundle.manage")], version: str, body: BundleEdit):
    """试点、全部发布、撤回、退回草稿，哪个状态都能改成别的。每台主机 10 秒内照着改。
    只有试点看企业编号；别的状态不看这一项、原来的名单留着：撤回要快，不能被填错的编号挡住"""
    from .ops_governance import log_audit

    reason = body.reason.strip()
    if body.state == "live" and not reason:
        raise Stop(422, "全部发布请填写操作原因")
    companies = None
    if body.state == "pilot":
        companies = sorted(set(body.companies))
        if not companies:
            raise Stop(422, "试点要填至少一家企业的编号")
        found = {r["id"] for r in await platform().fetch("SELECT id FROM company WHERE id = ANY($1)", companies)}
        if lost := [c for c in companies if c not in found]:
            raise Stop(422, f"没有编号是 {lost[0]} 的企业")
    async with platform().acquire() as c, c.transaction():
        old = await c.fetchrow("SELECT state, companies, note FROM bundle WHERE version = $1 FOR UPDATE", version)
        if old is None:
            raise Stop(404, "找不到这个版本")
        kept = await c.fetchval("UPDATE bundle SET state = $2, companies = coalesce($3, companies), note = $4, changed_by = $5, changed_at = now() WHERE version = $1 RETURNING companies",
                                version, body.state, companies, body.note.strip(), who.account)
        await c.execute("INSERT INTO bundle_log(version, state, companies, account) VALUES ($1, $2, $3, $4)", version, body.state, kept, who.account)
        await log_audit(
            c,
            who.account,
            "bundle.state",
            before_data={"version": version, "state": old["state"], "companies": list(old["companies"] or []), "note": old["note"]},
            after_data={"version": version, "state": body.state, "companies": list(kept or []), "note": body.note.strip()},
            reason=reason,
        )
    bundles.expire()
    return Reply({"ok": True})
