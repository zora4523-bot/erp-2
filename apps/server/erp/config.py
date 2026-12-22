"""全部配置都从环境变量读，默认值只适合在自己电脑上试。"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def flag(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).lower() in ("1", "true", "yes", "on")


# 平台库一个，业务库可以有好几个。程序账号 erp_app 没有改表的权限
DB_URLS: dict[str, str] = json.loads(os.environ.get("DB_URLS", "{}"))
DB_OWNER_URLS: dict[str, str] = json.loads(os.environ.get("DB_OWNER_URLS", "{}"))      # 仅部署和运维命令使用，禁止传入常驻服务
POOL_MAX = int(os.environ.get("DB_POOL_MAX", "10"))
TIMEZONE = os.environ.get("ERP_TIMEZONE", "Asia/Shanghai")      # “今天”按哪里的时间算，和服务器自己的设置无关
# 对外用 HTTPS 时必须打开，登录凭证就只会走加密连接
HTTPS = flag("ERP_HTTPS", False)
# 允许别人自己注册企业。正式卖的时候关掉，由厂商后台开通
OPEN_SIGNUP = flag("ERP_OPEN_SIGNUP", False)
TRIAL_DAYS = int(os.environ.get("ERP_TRIAL_DAYS", "30"))
TRIAL_SEATS = int(os.environ.get("ERP_TRIAL_SEATS", "5"))
API_DOCS = flag("ERP_API_DOCS", False)      # 打开后可以在 /api/docs-ui 看接口说明
SESSION_DAYS = int(os.environ.get("ERP_SESSION_DAYS", "30"))
# 手机和电脑 App 里的页面从这些地址发请求：iOS 是 capacitor://localhost，安卓是 https://localhost。它们只用凭证登录，不带 Cookie
APP_ORIGINS = [x.strip() for x in os.environ.get("ERP_APP_ORIGINS", "capacitor://localhost,https://localhost").split(",") if x.strip()]
MIN_APP_VERSION = os.environ.get("ERP_MIN_APP_VERSION", "")      # App 低于这个版本就请用户升级，空着不检查
MIN_WIN_VERSION = os.environ.get("ERP_MIN_WIN_VERSION", "")      # Windows 客户端单独的下限，写成 1.2.3，空着就是 1.0.0
# iPhone 记住密码要用：哪些 App 可以给这个域名存密码，写成“团队编号.包名”，逗号隔开。空着就不提供
APPLE_APP_IDS = [x.strip() for x in os.environ.get("ERP_APPLE_APP_IDS", "").split(",") if x.strip()]
FILES_DIR = Path(os.environ.get("ERP_FILES_DIR", ROOT / ".lab/files"))
# 附件的对象存储，S3 协议，阿里云 OSS 也能用。正式环境要填；桶要单独一个，不和数据库备份放一起
S3_BUCKET = os.environ.get("ERP_S3_BUCKET", "")
S3_ENDPOINT = os.environ.get("ERP_S3_ENDPOINT") or None      # 例如 https://oss-cn-hangzhou-internal.aliyuncs.com
S3_REGION = os.environ.get("ERP_S3_REGION") or None
S3_KEY = os.environ.get("ERP_S3_KEY") or None
S3_SECRET = os.environ.get("ERP_S3_SECRET") or None
S3_STYLE = os.environ.get("ERP_S3_STYLE", "virtual")         # 自己搭的存储多半要填 path
WEB_DIR = Path(os.environ.get("ERP_WEB_DIR", ROOT / "apps/web/dist"))
# 远程下发页面。PUBLIC_URL 是这台服务器对外的 https 根地址，上传的页面包必须是给它打的；测试服务器空着，只收不写死地址的包
PUBLIC_URL = os.environ.get("ERP_PUBLIC_URL", "").rstrip("/")
# 页面签名公钥文件（PEM，可以放启用的和备用的两把）。设了就只收签过名的包；正式环境（ERP_HTTPS）不设就不让上传
BUNDLE_KEYS = os.environ.get("ERP_BUNDLE_KEYS", "")
BUNDLE_DIR = Path(os.environ.get("ERP_BUNDLE_DIR", ROOT / ".lab/bundles"))      # 每台主机把要发的版本解到这里，丢了会从平台库重新解

# 进程角色：app 为客户主站，ops 为独立运营后台
ROLE = os.environ.get("ERP_ROLE", "app").strip().lower()
if ROLE not in ("app", "ops"):
    raise ValueError(f"ERP_ROLE 无效：{ROLE}，只能是 app 或 ops")
OPS_KEY = os.environ.get("ERP_OPS_KEY", "")
_ops_web_dir = os.environ.get("ERP_OPS_WEB_DIR", "").strip()
OPS_WEB_DIR = Path(_ops_web_dir) if _ops_web_dir else None


def ops_key_bytes(raw: str | None = None) -> bytes:
    """读取并校验运营后台主密钥（至少 32 字节）。支持 UTF-8 或十六进制编码。"""
    val = (OPS_KEY if raw is None else raw).strip()
    if not val:
        raise ValueError("ERP_OPS_KEY 必须设置且不少于 32 字节")
    if len(val) % 2 == 0 and all(c in "0123456789abcdefABCDEF" for c in val):
        data = bytes.fromhex(val)
    else:
        data = val.encode("utf-8")
    if len(data) < 32:
        raise ValueError("ERP_OPS_KEY 长度不能少于 32 字节")
    return data
