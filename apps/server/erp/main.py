"""程序入口：接口、网页文件和统一的错误提示。"""
import hashlib
import logging
import re
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException

from . import return_import, sales_activity, line_import, money_export, product_batch, transfer_log, auth, bundles, catalog, commission, config, customer_prices, db, docs, exchange, inventory_flow, invoices, money, order_report, product_kits, profit_export, reports, retail, retail_core, retail_picks, sheets, trade_compare, vendor
from .rules import Stop

log = logging.getLogger("erp")


@asynccontextmanager
async def life(app):
    if config.HTTPS and not config.S3_BUCKET:
        log.warning("没有配置 ERP_S3_BUCKET，图片只存在这台主机上：主机坏了会丢，多台主机互相看不到")
    await db.connect()
    yield
    await db.disconnect()


app = FastAPI(title="ERP 2", lifespan=life, docs_url="/api/docs-ui" if config.API_DOCS else None, openapi_url="/api/openapi.json" if config.API_DOCS else None, redoc_url=None)
# sheets 里有 /products/import 这样的固定路径，要排在 /products/{编号} 前面
for part in (auth, sheets, return_import, sales_activity, line_import, money_export, product_batch, transfer_log, profit_export, docs, catalog, money, reports, retail_core, retail, retail_picks, exchange, product_kits, invoices, order_report, trade_compare, commission, inventory_flow, customer_prices, vendor, bundles):
    app.include_router(part.router)

HEADERS = {
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
}


def version(text: str) -> tuple[int, ...]:
    if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,8}){0,3}", text):
        return ()
    parts = list(map(int, text.split(".")))
    return tuple(parts + [0] * (4 - len(parts)))


def older(have: str, need: str) -> bool:
    """版本号按段比大小：1.10.0 比 1.9.3 新。看不懂的版本号当作最旧。"""
    def parts(v):
        return [int(x) for x in v.split(".")]
    try:
        return parts(have) < parts(need)
    except ValueError:
        return True


@app.middleware("http")
async def versions(request: Request, call_next):
    """页面都带着自己的版本号来。被撤回的请它重新加载，太旧的请用户升级，免得用旧页面提交新接口不认识的内容。
    答复里带上 X-ERP-Bundle：这个人现在该用哪一版页面，页面自己在后台换。/api/app/ 下是换版本用的，不拦。"""
    have, path = request.headers.get("x-erp-version"), request.url.path
    if request.headers.get("x-erp-platform") == "harmony":
        # The HAP has a fixed offline bundle. Its version belongs to the app, not a remotely distributed web revision.
        if path.startswith("/api/") and path != "/api/logout" and not (request.method == "DELETE" and path == "/api/reminders"):
            need = config.MIN_HARMONY_VERSION
            if need and not version(need):
                return JSONResponse({"error": "最低版本配置无效，请联系管理员", "code": "version_config"}, 503)
            if not version(have or "") or version(have or "") < version(need):
                return JSONResponse({"error": "请升级到最新版再用", "code": "upgrade", "need": need}, 426)
        return await call_next(request)
    if have is None or not path.startswith("/api/") or path.startswith("/api/app/"):
        return await call_next(request)
    await bundles.refresh()
    native = bundles.level(request.headers.get("x-erp-native")) if request.headers.get("x-erp-app") else None

    def target(company):
        return (bundles.pick(company, native) if native is not None else bundles.web_target(company)[0]) or ""

    if bundles.withdrawn(have):
        r = JSONResponse({"error": "页面已更新，正在重新加载", "code": "reload"}, 426)
    elif config.MIN_APP_VERSION and older(have, config.MIN_APP_VERSION):
        r = JSONResponse({"error": "这个 App 版本太旧了，请升级到最新版再用", "code": "upgrade", "need": config.MIN_APP_VERSION}, 426)
    else:
        r = await call_next(request)
        # 核对过登录（或刚登录）才知道是哪家，试点企业才拿得到试点版。没核对的不知道是哪家，就不说，免得试点企业的页面拿到不是给它的版本
        if hasattr(request.state, "company"):
            r.headers["X-ERP-Bundle"] = target(request.state.company)
        return r
    r.headers["X-ERP-Bundle"] = target(None)
    return r


# 后加的包在外面：secure 包住 versions，versions 直接回的 426 也带上安全头和 no-store
@app.middleware("http")
async def secure(request: Request, call_next):
    r = await call_next(request)
    if request.url.path != "/api/docs-ui":
        for k, v in HEADERS.items():
            r.headers.setdefault(k, v)
    if request.url.path.startswith("/api/"):
        r.headers.setdefault("Cache-Control", "no-store")
    if config.HTTPS:
        r.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return r


# 最后加的最先执行：App 的预检请求在这里就答复，答复里带着跨域许可，App 才读得到错误提示。不许带 Cookie，App 只用凭证
app.add_middleware(CORSMiddleware, allow_origins=config.APP_ORIGINS, allow_credentials=False, allow_methods=["GET", "POST", "PUT", "DELETE"],
                   allow_headers=["Authorization", "Content-Type", "X-ERP", "X-ERP-App", "X-ERP-Version", "X-ERP-Native"],
                   expose_headers=["Content-Disposition", "Retry-After", "X-ERP-Bundle"], max_age=600)


@app.exception_handler(Stop)
async def stop(_, e: Stop):
    return JSONResponse({"error": e.message, **e.extra}, e.status)


@app.exception_handler(HTTPException)
async def missing(_, e: HTTPException):
    return JSONResponse({"error": {404: "地址不存在", 405: "不支持这个操作"}.get(e.status_code, str(e.detail))}, e.status_code)


FIELDS = {"phone": "手机号", "password": "密码", "new": "新密码", "name": "名称", "company": "企业名称", "qty": "数量", "price": "单价", "lines": "商品", "amount": "金额", "discount": "优惠", "fee": "其他费用", "paid": "本次收付",
          "barcode": "条码", "code": "编号", "unit": "单位", "factor": "换算倍数", "date": "日期", "rate": "折扣", "opening": "期初", "credit_limit": "欠款额度", "low_stock": "库存下限", "key": "单据编号", "note": "备注",
          "state": "状态", "companies": "企业", "version": "版本号", "reason": "原因"}


@app.exception_handler(RequestValidationError)
async def invalid(_, e: RequestValidationError):
    """把校验错误说成人话：哪一项、怎么不对。"""
    first = e.errors()[0]
    path = [x for x in first["loc"][1:]]
    row = next((f"第 {x + 1} 行" for x in path if isinstance(x, int)), "")
    field = next((FIELDS.get(x, x) for x in reversed(path) if isinstance(x, str)), "内容")
    kind, ctx = first["type"], first.get("ctx", {})
    why = {"missing": "没有填", "string_too_short": "太短了" if ctx.get("min_length", 0) > 1 else "没有填", "string_too_long": "太长了", "string_pattern_mismatch": "格式不对", "greater_than": "要大于 0", "greater_than_equal": "不能是负数" if ctx.get("ge") == 0 else "太小了", "less_than_equal": "太大了",
           "too_short": "至少要有一行", "too_long": "太多了", "decimal_max_places": f"最多 {ctx.get('decimal_places', 2)} 位小数", "decimal_max_digits": "数字太大", "decimal_whole_digits": "数字太大"}.get(kind, "填得不对")
    if kind == "string_too_short" and field in ("密码", "新密码"):
        why = "至少 8 位"
    return JSONResponse({"error": f"{row}{field}{why}", "field": str(path[-1]) if path else ""}, 422)


UNIQUE = {"product_company_code_key": "商品编号已经有了", "product_company_barcode_idx": "条码已经用在别的商品上", "product_unit_company_barcode_idx": "条码已经用在别的商品上", "party_company_kind_name_key": "已经有同名的往来单位",
          "warehouse_company_name_key": "已经有同名的仓库", "category_company_name_key": "已经有同名的分类", "fund_company_name_key": "已经有同名的账户", "cash_item_company_kind_name_key": "已经有同名的收支项目"}


@app.exception_handler(asyncpg.IntegrityConstraintViolationError)
async def clash(_, e):
    if isinstance(e, asyncpg.UniqueViolationError):
        return JSONResponse({"error": UNIQUE.get(e.constraint_name, "已经有一样的记录了")}, 409)
    if isinstance(e, asyncpg.ForeignKeyViolationError):
        return JSONResponse({"error": "选择的资料不存在，请刷新后重试"}, 409)
    log.error("数据没通过检查 %s %s", e.constraint_name, e)
    return JSONResponse({"error": "数据对不上，没有保存"}, 409)


@app.exception_handler(asyncpg.DataError)
async def strange(_, e):
    return JSONResponse({"error": "填的内容超出了范围"}, 400)


# 数据库正在换主库、太忙，或两张单互相等待：让前端带着同一个编号重试，不会重复开单
for kind in (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, asyncpg.ReadOnlySQLTransactionError, asyncpg.ProtocolViolationError, asyncpg.DeadlockDetectedError, asyncpg.SerializationError,
             asyncpg.QueryCanceledError, asyncpg.CannotConnectNowError, asyncpg.TooManyConnectionsError, OSError, TimeoutError):
    @app.exception_handler(kind)
    async def busy(_, e):
        log.warning("数据库暂时不可用 %s", type(e).__name__)
        return JSONResponse({"error": "服务器正忙，请稍后重试", "code": "retry"}, 503, headers={"Retry-After": "1"})


@app.get("/api/health")
async def health():
    for pool in db.pools.values():
        await pool.fetchval("SELECT 1")
    return {"ok": True}


@app.get("/.well-known/apple-app-site-association", include_in_schema=False)
async def apple_links():
    """iPhone 记住密码要用：说明哪些 App 可以给这个域名存密码。没配置 ERP_APPLE_APP_IDS 就当没有"""
    if not config.APPLE_APP_IDS:
        raise HTTPException(404)
    return JSONResponse({"webcredentials": {"apps": config.APPLE_APP_IDS}})


FOREVER = "public, max-age=31536000, immutable"


@app.get("/{path:path}", include_in_schema=False)
async def page(path: str, request: Request):
    """网页。带指纹的文件可以一直缓存，首页每次都问一下有没有新版。/b/版本/ 下是远程下发的页面，App 从这里下载。"""
    if path.startswith("api/"):
        raise HTTPException(404)
    await bundles.refresh()
    if path.startswith("b/"):
        version, _, rest = path[2:].partition("/")
        if file := await bundles.file(version, rest):
            return FileResponse(file, headers={"Cache-Control": FOREVER})
        raise HTTPException(404)
    if path and path != "index.html" and (file := await bundles.asset(path)):     # /index.html 和 / 一样按企业给
        return FileResponse(file, headers={"Cache-Control": FOREVER if path.startswith("assets/") else "no-cache"})
    if path.startswith("assets/"):          # 页面要的文件没有，给首页只会让浏览器报看不懂的错
        raise HTTPException(404)
    # 首页按登录的企业给：试点企业拿到试点版。所以不能共用缓存
    target, built = bundles.web_target(await company_of(request.cookies.get(auth.COOKIE, "")))
    index = config.WEB_DIR / "index.html" if built else config.BUNDLE_DIR / target / "index.html"
    if not index.is_file():
        index = config.WEB_DIR / "index.html"
        if not index.is_file():
            return JSONResponse({"error": "网页还没构建，请在 apps/web 里执行 npm run build"}, 503)
    return FileResponse(index, headers={"Cache-Control": "private, no-cache", "Vary": "Cookie", "ETag": f'"{target}"'})


async def company_of(token: str) -> int | None:
    if not token or "platform" not in db.pools:
        return None
    try:
        return await db.platform().fetchval("SELECT company FROM session WHERE token = $1 AND expires_at > now()", hashlib.sha256(token.encode()).digest())
    except Exception:           # 数据库不通也照样给首页，页面自己会提示
        return None
