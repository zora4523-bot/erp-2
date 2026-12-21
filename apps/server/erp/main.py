"""程序入口：接口、网页文件和统一的错误提示。"""
import logging
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException

from . import exchange_import, line_import, money_export, product_batch, transfer_log, auth, catalog, commission, config, customer_prices, db, docs, exchange, inventory_flow, invoices, money, order_report, product_kits, profit_export, reports, retail, retail_core, retail_picks, sheets, trade_compare, vendor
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
for part in (auth, sheets, exchange_import, line_import, money_export, product_batch, transfer_log, profit_export, docs, catalog, money, reports, retail_core, retail, retail_picks, exchange, product_kits, invoices, order_report, trade_compare, commission, inventory_flow, customer_prices, vendor):
    app.include_router(part.router)

HEADERS = {
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
}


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


@app.exception_handler(Stop)
async def stop(_, e: Stop):
    return JSONResponse({"error": e.message, **e.extra}, e.status)


@app.exception_handler(HTTPException)
async def missing(_, e: HTTPException):
    return JSONResponse({"error": {404: "地址不存在", 405: "不支持这个操作"}.get(e.status_code, str(e.detail))}, e.status_code)


FIELDS = {"phone": "手机号", "password": "密码", "new": "新密码", "name": "名称", "company": "企业名称", "qty": "数量", "price": "单价", "lines": "商品", "amount": "金额", "discount": "优惠", "fee": "其他费用", "paid": "本次收付",
          "barcode": "条码", "code": "编号", "unit": "单位", "factor": "换算倍数", "date": "日期", "rate": "折扣", "opening": "期初", "credit_limit": "欠款额度", "low_stock": "库存下限", "key": "单据编号", "note": "备注"}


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


@app.get("/{path:path}", include_in_schema=False)
async def page(path: str):
    """网页。带指纹的文件可以一直缓存，首页每次都问一下有没有新版。"""
    if path.startswith("api/"):
        raise HTTPException(404)
    root = config.WEB_DIR.resolve()
    file = (root / path).resolve()
    if path and file.is_file() and file.is_relative_to(root):
        return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"})
    if not (root / "index.html").is_file():
        return JSONResponse({"error": "网页还没构建，请在 apps/web 里执行 npm run build"}, 503)
    return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
