"""Windows 客户端和服务器的约定：版本下限、会话渠道和代次。接口在 desktop.py，这里只放登录和中间件要用的判断。

网页、iOS、安卓的协议不变。Windows 的请求带 X-ERP-App: windows，登录时服务器把会话记成 windows 渠道，
以后这个会话的每个请求都要带版本、会话代次；进企业以后还要带 X-ERP-Context 和 X-ERP-Book。
"""
import re

from fastapi import Request

from . import config
from .rules import Stop

CONTRACT = 1
PLATFORM = "windows"
VERSION = re.compile(r"[1-9][0-9]{0,4}\.(?:0|[1-9][0-9]{0,4})\.(?:0|[1-9][0-9]{0,4})")
FEATURES = ["epoch", "lookup", "print", "export", "import", "image", "reminders"]
OPEN = {"/api/desktop/capabilities", "/api/logout"}                     # 太旧的版本也要能问清楚、退得出去
ACCOUNT = {"/api/me", "/api/choose", "/api/join", "/api/password"}      # 还没进企业就要用的


def is_windows(request: Request) -> bool:
    return request.headers.get("x-erp-app", "") == PLATFORM


def parts(version: str) -> tuple[int, ...] | None:
    """X.Y.Z，X 从 1 起，各段不超过 65535，和 MSIX 的版本号一一对应。别的写法都不认。"""
    if not VERSION.fullmatch(version):
        return None
    out = tuple(int(x) for x in version.split("."))
    return out if max(out) <= 65535 else None


def minimum() -> str:
    return config.MIN_WIN_VERSION or "1.0.0"


def refuse(request: Request) -> dict | None:
    """这一版能不能用。不能用就给出 426 的内容。"""
    if request.url.path in OPEN:
        return None
    have = parts(request.headers.get("x-erp-version", ""))
    if have is None or have < parts(minimum()):
        return {"error": "这个 Windows 客户端版本太旧了，请升级后再用", "code": "upgrade", "need": minimum()}
    return None


def check_session(request: Request, session) -> None:
    """登录是哪种客户端开的，就只给哪种客户端用。Windows 还要核对会话代次和企业、账套。"""
    ours = session["channel"] == PLATFORM
    if ours != is_windows(request):
        raise Stop(403, "登录状态和客户端对不上，请重新登录", code="channel")
    if not ours:
        return
    if request.headers.get("x-erp-epoch") != str(session["epoch"]):
        raise Stop(409, "企业已切换，请重新核对后再操作", code="scope_changed")
    if request.url.path not in ACCOUNT and not (request.headers.get("x-erp-context") and request.headers.get("x-erp-book")):
        raise Stop(409, "请求没有写明企业，请重新登录", code="scope_changed")


def described(session_epoch: int, company: int | None) -> dict:
    return {"session_epoch": session_epoch, "session_company": company}
