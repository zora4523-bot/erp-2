"""打印内容由授权后的账单、商品资料生成。盒子只向服务器领取自己排队的任务，不接受外部指令。"""

import base64
import hashlib
import re
from contextlib import asynccontextmanager
from decimal import ROUND_FLOOR
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .auth import route
from .catalog import Page, Size
from .db import Reply, Work, books, home
from .docs import Key, detail
from .engine import show, yuan
from .rules import Stop

router = APIRouter(prefix="/api/print")


class Label(BaseModel):
    product: int
    copies: int = Field(1, ge=1, le=1000)


class Layout(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    width: int = Field(50, ge=32, le=108)
    height: int = Field(35, ge=25, le=120)
    fields: list[Literal["name", "code", "spec", "brand", "attributes", "location", "retail_price", "trade_price"]] = Field(
        ["name", "spec", "retail_price"], min_length=1, max_length=8
    )


class Output(BaseModel):
    doc: int | None = Field(None, gt=0)
    labels: list[Label] = Field([], max_length=150)
    warehouse: int | None = None
    by_stock: bool = False
    layout: str = Field("", max_length=50)
    protocol: Literal["escpos", "tspl", "zpl"] = "escpos"
    width: Literal[32, 48] = 48
    font: Literal[1, 2] = 1
    prices: bool = True
    attributes: bool = True
    address: str | None = Field(None, max_length=200)
    footer: str | None = Field(None, max_length=300)
    debt: bool = False
    sizes: bool = False
    template: Literal["standard", "simple"] = "standard"
    title: str = Field("", max_length=80)


def text(value):
    return "".join(ch if ch.isprintable() else " " for ch in str(value))


def escpos(lines, width, font):
    packet = bytearray(b"\x1b@\x1c&\x1d!" + bytes([0x11 if font == 2 else 0]))
    for value in lines:
        used = 0
        for ch in text(value):
            raw = ch.encode("gbk", "replace")
            if used + len(raw) > width // font:
                packet.append(10)
                used = 0
            packet.extend(raw)
            used += len(raw)
        packet.append(10)
    return bytes(packet) + b"\n\n\n"


async def receipt(w, b):
    d = await detail(w, b.doc)
    rules = w.settings.get("fields") or {}

    def field(key):
        """字段设置：这类单据单独设过的用它，没设过用通用的。和网页 fields.ts 一致。"""
        return rules.get(f"{d['type']}.{key}", rules.get(key)) or {}

    title = b.title or w.settings.get("print_title") or w.me["tenant_name"]
    lines = [
        title,
        d["type_name"] + " " + d["no"],
        str(d["date"]),
        d["party_name"] or "",
        "" if field("address").get("hidden") else d["address"] or "",
        "-" * (b.width // b.font),
    ]
    prices = (
        b.prices
        and not d.get("masked")
        and d["type"] in ("sale", "purchase", "sale_order", "purchase_order", "sale_return", "purchase_return", "stock_in")
    )
    if d["status"] != "done":
        lines.append("未审核" if d["status"] == "draft" else "已作废")
    if b.sizes:
        groups = {}
        for x in d["lines"]:
            attr = dict(x["attributes"])
            size = attr.pop("尺码", None)
            other = attr.pop("尺寸", None)
            size = size or other
            if size:
                key = (x["family"], x["name"], tuple(sorted(attr.items())), x["unit"])
                amounts = groups.setdefault(key, {})
                amounts[size] = amounts.get(size, 0) + x["qty"]
        for (_, name, attr, unit), amounts in groups.items():
            lines.append(name + " " + " ".join(v for _, v in attr) + " (" + unit + ")")
            lines.append("  ".join(f"{s}×{show(q)}" for s, q in amounts.items()))
    for x in d["lines"]:
        if x.get("bundle"):
            lines.append("套餐：" + x["bundle"])
        spec = "" if field("spec").get("hidden") else " " + x["spec"]
        desc = f"{x['name']}{spec}  {show(x['qty'])}{x['unit']}"
        if x.get("gift"):
            desc += f" ({field('gift').get('label') or '赠品'})"
        if prices:
            desc += f"  {yuan(x['amount'])}"
        lines.append(desc)
        full = b.template != "simple"      # 精简版不印属性、批次和串码，写在行上的备注照样印
        if full and b.attributes and x["attributes"]:
            lines.append(" ".join(f"{k} {v}" for k, v in x["attributes"].items()))
        if x.get("note"):
            lines.append(x["note"])
        if full and x.get("batches"):
            lines.append("批次 " + ", ".join(p["batch"] for p in x["batches"]))
        if full and x.get("serials"):
            lines.append("串码 " + ", ".join(x["serials"]))
    if prices:
        for field, caption in (("discount", "优惠"), ("fee", "其他费用"), ("tax", "其中税额")):
            if d.get(field):
                lines.append(f"{caption} {yuan(d[field])}")
        lines.append("合计 " + yuan(d["total"]))
        if d.get("party"):
            for field, caption in (("deposit_applied", "定金抵扣"), ("redeem", "储值抵扣")):
                if d.get(field):
                    lines.append(f"{caption} {yuan(d[field])}")
            caption = {
                "sale_order": "收定金",
                "purchase_order": "付定金",
                "sale": "本次收款",
                "purchase": "本次付款",
                "sale_return": "当场退款",
                "purchase_return": "当场收回",
            }.get(d["type"], "收付")
            lines.append(caption + " " + yuan(d["paid"]))
            if d["status"] == "done" and not d["type"].endswith("_order"):
                lines.append("已结 " + yuan(d["settled"]) + " 未结 " + yuan(d["open"]))
            if b.debt and d.get("party_balance") is not None:
                lines.append("当前累计欠款 " + yuan(d["party_balance"]))
    if b.template == "standard":
        lines.extend([w.settings.get("print_phone"), b.address if b.address is not None else w.settings.get("print_address")])
    lines.extend([d["note"], b.footer if b.footer is not None else w.settings.get("print_foot", "")])
    return escpos([s for s in lines if s], b.width, b.font), 1


def label_bytes(p, count, layout, protocol):
    barcode = p["barcode"] or p["code"]
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,40}", barcode):
        raise Stop(422, "标签条码请使用数字、英文字母或 . _ / -")
    values = []
    for k in layout.fields:
        v = p[k]
        if k == "attributes":
            v = " ".join(v.values())
        elif k.endswith("_price"):
            v = "￥" + yuan(v)
        if v:
            values.append(text(v))
    width, height = layout.width * 8, layout.height * 8
    top = 12 + len(values) * 28
    if top + 84 > height:
        raise Stop(422, "标签内容过高，请减少字段或增加纸张高度")
    if len(barcode) * 11 + 55 > width - 16:
        raise Stop(422, "条码较长，请加宽标签纸")

    def clip(line):
        if protocol == "zpl":  # 发送 UTF-8 原字，不经过 GBK 的有损转换。
            return line[: (width - 20) // 20]
        return line.encode("gbk", "replace")[: (width - 20) // 12].decode("gbk", "ignore")

    if protocol == "tspl":
        commands = [f"SIZE {layout.width} mm,{layout.height} mm", "GAP 2 mm,0", "DIRECTION 1", "CODEPAGE 936", "CLS"]
        for i, line in enumerate(values):
            content = clip(line).replace('"', "＂").replace("\\", "＼")
            commands.append(f'TEXT 10,{8 + i * 28},"TSS24.BF2",0,1,1,"{content}"')
        commands.extend([f'BARCODE 16,{top},"128",50,1,0,1,1,"{barcode}"', f"PRINT {count},1"])
        return ("\r\n".join(commands) + "\r\n").encode("gbk", "replace")
    commands = ["^XA", "^CI28", f"^PW{width}", f"^LL{height}"]
    for i, line in enumerate(values):
        content = clip(line).replace("^", " ").replace("~", " ")
        commands.append(f"^FO10,{8 + i * 28}^A0N,24,20^FD{content}^FS")
    commands.extend([f"^FO16,{top}^BY1^BCN,50,Y,N,N^FD{barcode}^FS", f"^PQ{count}", "^XZ"])
    return ("\n".join(commands) + "\n").encode()


async def labels(w, b):
    w.need("stock.view")
    templates = [Layout(**v) for v in w.settings.get("labels", [])]
    layout = next((v for v in templates if v.name == b.layout), None)
    if not layout:
        if b.layout:
            raise Stop(422, "标签模板已变更，请重新选择")
        layout = Layout(name="标准")
    allowed = w.stock_warehouses
    if b.warehouse is not None and allowed is not None and b.warehouse not in allowed:
        raise Stop(403, "该仓库超出你的查询范围")
    products = {
        r["id"]: r
        for r in await w.db.fetch(
            """SELECT p.id,p.code,p.barcode,p.name,p.spec,p.brand,p.attributes,
        p.location,p.trade_price,p.retail_price,coalesce((SELECT sum(s.qty) FROM stock s WHERE s.product=p.id AND
        ($2::bigint IS NULL OR s.warehouse=$2) AND ($3::bigint[] IS NULL OR s.warehouse=ANY($3))),0) AS qty
        FROM product p WHERE active AND id=ANY($1)""",
            [l.product for l in b.labels],
            b.warehouse,
            allowed,
        )
    }
    if len(products) != len(b.labels):
        raise Stop(422, "单品重复、不存在或已停用")
    data = bytearray()
    total = 0
    for choice in b.labels:
        p = products[choice.product]
        copies = max(0, int(p["qty"].to_integral_value(rounding=ROUND_FLOOR))) if b.by_stock else choice.copies
        if not copies:
            continue
        total += copies
        if total > 1000:
            raise Stop(422, "每次最多打印 1000 张标签，请分批选择")
        data.extend(label_bytes(p, copies, layout, b.protocol))
    if not total:
        raise Stop(422, "没有可打印的整件库存")
    return bytes(data), total


async def build(w, b):
    if b.doc is not None and not b.labels and b.protocol == "escpos":
        data, count = await receipt(w, b)
    elif b.doc is None and b.labels and b.protocol in ("tspl", "zpl"):
        data, count = await labels(w, b)
    else:
        raise Stop(422, "小票使用 ESC/POS，商品标签使用 TSPL 或 ZPL")
    if len(data) > 192 * 1024:
        raise Stop(422, "打印内容过多，请拆分后再试")
    return data, count


@route(router, "POST", "/render")
async def render(w: Work, body: Output):
    data, count = await build(w, body)
    preview = data[7:].decode("gbk", "replace").rstrip() if body.protocol == "escpos" else None
    return {
        "text": preview,
        "data": base64.b64encode(data).decode(),
        "copies": count,
        "bytes": len(data),
        "fingerprint": hashlib.sha256(data).hexdigest(),
    }


@route(router, "PUT", "/labels", "setting.edit")
async def edit_layout(w: Work, body: list[Layout], request: Request):
    if request.headers.get("x-erp-app") == "1":
        raise Stop(403, "请在电脑端修改标签模板")
    for b in body:
        b.name = b.name.strip()
        if not b.name or len(set(b.fields)) != len(b.fields) or len(b.fields) * 28 + 96 > b.height * 8:
            raise Stop(422, "请核对模板名、重复字段和纸张高度")
    if len(body) > 30 or len({b.name for b in body}) != len(body):
        raise Stop(422, "模板不能重名，最多保留 30 个")
    await w.db.execute(
        "UPDATE tenant SET settings=settings||$2 WHERE id=$1", w.company, {"labels": [b.model_dump() for b in body]}
    )
    await w.log("维护标签模板")
    return {"ok": True}


class Pair(BaseModel):
    pair: str = Field(max_length=140)
    name: str = Field(min_length=1, max_length=50)


@route(router, "POST", "/boxes", "setting.edit")
async def bind(w: Work, body: Pair):
    match = re.fullmatch(r"erp2:print:(\d{1,16}):([0-9a-f]{64})", body.pair.strip())
    if not match or int(match[1]) != w.company:
        raise Stop(422, "请扫描本企业打印盒子的绑定码")
    if not body.name.strip():
        raise Stop(422, "请输入设备名")
    ref = await w.db.fetchval(
        """INSERT INTO printer_box(company,name,proof) VALUES($1,$2,$3)
        ON CONFLICT(company,proof) DO UPDATE SET active=true,name=excluded.name RETURNING id""",
        w.company,
        body.name.strip(),
        match[2],
    )
    await w.log("绑定云打印盒子", body.name)
    return {"id": ref}


@route(router, "GET", "/boxes")
async def boxes(w: Work):
    if not w.can("setting.edit"):
        w.need("print.cloud")
    return {
        "rows": await w.db.fetch("""SELECT id,name,seen,coalesce(seen>now()-interval '45 seconds',false) AS online
        FROM printer_box WHERE active ORDER BY seen DESC NULLS LAST,id""")
    }


@route(router, "POST", "/boxes/{ref}/disable", "setting.edit")
async def disable(w: Work, ref: int):
    if not await w.db.fetchval("UPDATE printer_box SET active=false,seen=NULL WHERE id=$1 RETURNING true", ref):
        raise Stop(404, "找不到盒子")
    if await w.db.fetchval("SELECT 1 FROM print_job WHERE box=$1 AND state='claimed' AND expires_at>now() LIMIT 1", ref):
        raise Stop(409, "设备仍有打印任务正在发送，请等待回执")
    await w.db.execute("""UPDATE print_job SET state='expired',payload=NULL WHERE box=$1 AND state='queued'""", ref)
    await w.log("停用云打印盒子", str(ref))
    return {"ok": True}


class Job(Output):
    key: Key
    box: int
    preview: str | None = Field(None, pattern="^[0-9a-f]{64}$")


async def enqueue(w, body, expected=None):
    request = body.model_dump(exclude={"key", "preview"})
    seen = await w.db.fetchrow("SELECT id,request FROM print_job WHERE maker=$1 AND key=$2", w.account, body.key)
    if seen:
        if seen["request"] != request:
            raise Stop(409, "同一任务编号已用于别的打印内容")
        return {"id": seen["id"], "repeated": True}
    if not await w.db.fetchval(
        "SELECT seen>now()-interval '45 seconds' FROM printer_box WHERE id=$1 AND active FOR SHARE", body.box
    ):
        raise Stop(409, "打印盒子不在线，请检查接收程序")
    data, count = await build(w, body)
    fingerprint = hashlib.sha256(data).digest()
    if (expected is not None and fingerprint != expected) or (body.preview is not None and fingerprint.hex() != body.preview):
        raise Stop(409, "内容、库存或查看权限已变化，请重新预览后提交")
    ref = await w.db.fetchval(
        """INSERT INTO print_job(company,maker,box,doc,key,request,payload,fingerprint,copies)
        VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT (company,edition,maker,key) DO NOTHING RETURNING id""",
        w.company,
        w.account,
        body.box,
        body.doc,
        body.key,
        request,
        data,
        fingerprint,
        count,
    )
    if not ref:
        return await enqueue(w, body, expected)
    await w.log("提交云打印", str(ref))
    return {"id": ref, "copies": count}


@route(router, "POST", "/jobs", "print.cloud")
async def send(w: Work, body: Job):
    return await enqueue(w, body)


class Repeat(BaseModel):
    key: Key


@route(router, "POST", "/jobs/{ref}/repeat", "print.cloud")
async def repeat(w: Work, ref: int, body: Repeat):
    r = await w.db.fetchrow("SELECT maker,request,state,fingerprint,expires_at>now() AS live FROM print_job WHERE id=$1", ref)
    if not r or not w.full and w.account != r["maker"]:
        raise Stop(404, "找不到打印任务")
    if r["live"] and r["state"] in ("queued", "claimed"):
        raise Stop(409, "上一次发送尚未结束，请先核对")
    return await enqueue(w, Job(**r["request"], key=body.key), r["fingerprint"])


@route(router, "GET", "/jobs", "print.cloud")
async def history(w: Work, doc: int | None = None, page: Page = 1, size: Size = 20):
    if doc:
        await detail(w, doc)
    rows = await w.db.fetch(
        """SELECT j.id,j.doc,j.box,b.name,j.copies,j.created_at,j.note,j.request->>'protocol' AS protocol,
        CASE WHEN j.expires_at<=now() AND j.state='queued' THEN 'expired'
             WHEN j.expires_at<=now() AND j.state='claimed' THEN 'unknown' ELSE j.state END AS state,
        count(*) OVER() AS count FROM print_job j JOIN printer_box b ON b.id=j.box
        WHERE ($1::bigint IS NULL OR j.doc=$1) AND ($2::bigint IS NULL OR j.maker=$2)
        ORDER BY j.id DESC LIMIT $3 OFFSET $4""",
        doc,
        None if w.full else w.account,
        size,
        (page - 1) * size,
    )
    return {"rows": rows, "page": page, "size": size, "count": rows[0]["count"] if rows else 0}


class Claim(BaseModel):
    company: int


class Ack(Claim):
    job: int
    success: bool
    note: str = Field("", max_length=180)


@asynccontextmanager
async def connection(request, company):
    secret = request.headers.get("authorization", "")
    if not re.fullmatch(r"Box [a-zA-Z0-9_-]{43}", secret):
        raise Stop(401, "接收端尚未配对")
    proof = hashlib.sha256(secret[4:].encode()).hexdigest()
    at = await home(company)
    async with books(at["db"]).acquire() as db, db.transaction():
        await db.execute("SELECT set_config('app.company',$1,true)", str(company))
        await db.execute("SELECT pg_advisory_xact_lock_shared($1)", company)
        active = await db.fetchval(
            """SELECT set_config('app.edition',edition::text,true)
            FROM tenant WHERE id=$1 AND NOT frozen AND current_date<=$2""",
            company,
            at["expires"],
        )
        if at["frozen"] or not active:
            raise Stop(403, "企业服务不可用")
        row = await db.fetchrow(
            """SELECT id,coalesce(seen<now()-interval '15 seconds',true) AS refresh
            FROM printer_box WHERE active AND proof=$1 FOR NO KEY UPDATE""",
            proof,
        )
        if not row:
            raise Stop(403, "请先由管理员扫码绑定")
        if row["refresh"]:
            await db.execute("UPDATE printer_box SET seen=now() WHERE id=$1", row["id"])
        yield db, row["id"]


@router.post("/claim")
async def claim(body: Claim, request: Request):
    async with connection(request, body.company) as (db, ref):
        # 限量回收过期载荷。跳过其他盒子正在处理的任务，也清理已离线设备留下的记录。
        await db.execute("""UPDATE print_job SET state=CASE WHEN state='queued' THEN 'expired' ELSE 'unknown' END,payload=NULL
              WHERE id IN (SELECT id FROM print_job WHERE state IN ('queued','claimed') AND expires_at<=now()
                ORDER BY expires_at,id LIMIT 64 FOR UPDATE SKIP LOCKED)""")
        r = await db.fetchrow(
            """SELECT id,payload,request->>'protocol' AS protocol FROM print_job
            WHERE box=$1 AND state='queued' AND expires_at>now() ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED""",
            ref,
        )
        if not r:
            return Reply({"job": None})
        await db.execute(
            "UPDATE print_job SET payload=NULL,state='claimed',expires_at=now()+interval '2 minutes' WHERE id=$1", r["id"]
        )
        return Reply(
            {"job": {"id": r["id"], "protocol": r["protocol"], "data": base64.b64encode(r["payload"]).decode()}},
            headers={"Cache-Control": "no-store"},
        )


@router.post("/ack")
async def acknowledge(body: Ack, request: Request):
    async with connection(request, body.company) as (db, ref):
        state = "sent" if body.success else "failed"
        row = await db.fetchrow(
            """UPDATE print_job SET state=$3,note=$4
            WHERE id=$1 AND box=$2 AND state='claimed' AND expires_at>now() RETURNING doc""",
            body.job,
            ref,
            state,
            body.note,
        )
        if not row:
            if not await db.fetchval("SELECT 1 FROM print_job WHERE id=$1 AND box=$2 AND state=$3", body.job, ref, state):
                raise Stop(409, "任务已过期或不属于此设备")
        elif row["doc"] and body.success:
            await db.execute("UPDATE doc SET printed=printed+1 WHERE id=$1", row["doc"])
        return Reply({"ok": True})
