"""附件放在哪里。正式环境放对象存储，几台程序主机看到的是同一份；没填桶名时放本机文件夹，只适合自己试。

名字由程序随机生成，写进去就不改也不删，所以数据库退回到任何时刻，记录里的附件都还在。
只有注销企业时才整家删掉。
"""
import asyncio
import logging
import secrets
from concurrent.futures import ThreadPoolExecutor
from functools import cache

from . import config
from .rules import Stop

log = logging.getLogger("erp")


@cache
def _s3():
    import boto3
    from botocore.config import Config
    # 阿里云 OSS 要求桶名写在域名里，也不认新版 SDK 默认附加的校验头
    return boto3.client("s3", endpoint_url=config.S3_ENDPOINT, region_name=config.S3_REGION, aws_access_key_id=config.S3_KEY, aws_secret_access_key=config.S3_SECRET,
                        config=Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2}, s3={"addressing_style": config.S3_STYLE},
                                      request_checksum_calculation="when_required", response_checksum_validation="when_required"))


def _put(key: str, body: bytes, kind: str):
    if config.S3_BUCKET:
        _s3().put_object(Bucket=config.S3_BUCKET, Key=key, Body=body, ContentType=kind)
        return
    path = config.FILES_DIR / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def _get(key: str) -> bytes | None:
    if not config.S3_BUCKET:
        path = config.FILES_DIR / key
        return path.read_bytes() if path.is_file() else None
    from botocore.exceptions import ClientError
    try:
        return _s3().get_object(Bucket=config.S3_BUCKET, Key=key)["Body"].read()
    except ClientError as e:
        if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
            return None
        raise


async def _run(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except Exception as e:
        log.error("附件存储出错 %s: %s", type(e).__name__, e)
        raise Stop(503, "图片服务暂时不可用，请稍后重试") from e


async def save(company: int, body: bytes, kind: str) -> str:
    """存好了才返回名字，再由调用的地方记进数据库。中途断了只会多一个没人用的文件。"""
    name = secrets.token_hex(16)
    await _run(_put, f"{company}/{name}", body, kind)
    return name


async def load(company: int, name: str) -> bytes | None:
    return await _run(_get, f"{company}/{name}")


def _names(company: int) -> list[str]:
    if config.S3_BUCKET:
        pages = _s3().get_paginator("list_objects_v2").paginate(Bucket=config.S3_BUCKET, Prefix=f"{company}/")
        return [x["Key"] for page in pages for x in page.get("Contents", [])]
    folder = config.FILES_DIR / str(company)
    return [f"{company}/{p.name}" for p in folder.iterdir()] if folder.is_dir() else []


def _drop(key: str):
    if config.S3_BUCKET:
        _s3().delete_object(Bucket=config.S3_BUCKET, Key=key)
    else:
        (config.FILES_DIR / key).unlink(missing_ok=True)


def _wipe(company: int) -> int:
    names = _names(company)
    with ThreadPoolExecutor(8) as pool:         # 一个一个删：阿里云的批量删除要另算校验值
        for _ in pool.map(_drop, names):
            pass
    if not config.S3_BUCKET and (folder := config.FILES_DIR / str(company)).is_dir():
        folder.rmdir()
    return len(names)


async def tally(company: int) -> int:
    """这家企业一共存了多少个附件。"""
    return len(await _run(_names, company))


async def wipe(company: int) -> int:
    """注销企业时删掉它的全部附件，返回删了几个。桶的密钥要有列出和删除的权限。"""
    return await _run(_wipe, company)
