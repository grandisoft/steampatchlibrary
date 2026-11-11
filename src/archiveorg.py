"""把 Archive.org 的条目详情页解析成可直接下载的补丁包直链。

用户给出的往往是 https://archive.org/details/<identifier> 这种「条目页」，
真正的文件藏在 https://archive.org/download/<identifier>/<文件名> 后面。
下载器不能把条目页的 HTML 当成补丁包，所以这里先读取官方 metadata 接口
拿到文件清单，挑出最像补丁包的几个原始压缩包，按优先级返回直链，
交给既有的「多地址顺序回退」下载链路依次尝试。

外部网络不可达 / 条目里没有公开压缩包时返回空列表，由调用方回退到
「复制链接并打开下载页」的手动流程，不会把坏文件写进 downloads/。
"""
from __future__ import annotations

import re
from typing import Callable
from urllib.parse import quote, urlparse

import requests

LogFn = Callable[[str], None]

METADATA_TIMEOUT = (5.0, 12.0)
MAX_CANDIDATES = 6  # 解析出的直链上限，全部作为顺序回退候选

# 能交给 installer 的包格式（也允许 exe，便于 installer 类型补丁）
PACKAGE_EXT = (
    ".zip", ".7z", ".rar", ".exe", ".tar", ".gz", ".bz2",
    ".001", ".lzh", ".cab", ".iso",
)

# archive.org 自动生成的派生文件、元数据文件，以及明显不是补丁包的说明/图片
SKIP_NAMES = re.compile(
    r"(^_|^__ia_|_(meta|files|reviews|archive|itemimage|thumb|spectrogram)"
    r"|\.(xml|sqlite|torrent|txt|nfo|md|pdf|jpg|jpeg|png|gif|webp|bmp|json|log|csv|html?)$)",
    re.IGNORECASE,
)
WIN_HINT = re.compile(r"(win|pc|windows|steam|patch|chs|cn|zh|simplified)", re.IGNORECASE)
MAC_HINT = re.compile(r"(mac|osx|macos|linux|iphone|android)", re.IGNORECASE)


def is_archive_item(url: str) -> str | None:
    """若 url 是 Archive.org 的条目页或 download 目录，返回 identifier；否则 None。

    已经是单文件直链（/download/<id>/<file>）时返回 None —— 那种地址可直接下载，
    不需要也不应该再解析。
    """
    if not url:
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    host = (parsed.netloc or "").lower().split(":")[0]
    if host != "archive.org" and not host.endswith(".archive.org"):
        return None
    parts = [s for s in parsed.path.split("/") if s]
    if len(parts) < 2 or parts[0] not in ("details", "download"):
        return None
    if parts[0] == "download" and len(parts) >= 3:
        return None  # 单文件直链
    return parts[1] or None


def direct_url(identifier: str, filename: str) -> str:
    """按 Archive.org 的稳定归档 URL 规则拼出直链（不写死存储服务器域名）。"""
    return (
        f"https://archive.org/download/{quote(identifier, safe='')}"
        f"/{quote(filename, safe='')}"
    )


def resolve_direct_urls(
    url: str,
    *,
    proxies: dict | None = None,
    log_cb: LogFn | None = None,
    timeout: tuple[float, float] = METADATA_TIMEOUT,
) -> list[str]:
    """读取条目 metadata，返回按优先级排序的补丁包直链列表；失败返回 []。"""
    identifier = is_archive_item(url)
    if not identifier:
        return []
    log = log_cb or (lambda _m: None)
    meta_url = f"https://archive.org/metadata/{quote(identifier, safe='')}"
    try:
        resp = requests.get(
            meta_url,
            timeout=timeout,
            headers={"User-Agent": "SteamPatchLibrary/1.0"},
            proxies=proxies or None,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001 - 网络/解析失败一律回退到手动下载
        log(f"[提醒] 无法读取 Archive.org 条目文件清单：{exc}")
        return []

    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list):
        log(f"[提醒] Archive.org「{identifier}」没有可用的文件清单")
        return []

    scored: list[tuple[float, str]] = []
    for item in files:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name or "/" in name or "\\" in name:
            continue
        if SKIP_NAMES.search(name) or not name.lower().endswith(PACKAGE_EXT):
            continue
        source = str(item.get("source") or "").lower()
        if source and source != "original":
            continue  # 只要上传者原始文件，排除 archive.org 派生件
        if item.get("private") in ("true", True):
            continue
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0

        if MAC_HINT.search(name):
            continue  # Mac / Linux / 移动端版本不适用于 Windows 工具
        score = 0.0
        if WIN_HINT.search(name):
            score += 200.0
        if name.lower().endswith((".zip", ".7z", ".rar")):
            score += 100.0
        score += min(size / (1024 * 1024), 4096.0) / 10.0  # 大文件更像完整补丁包
        scored.append((score, name))

    scored.sort(key=lambda pair: (-pair[0], pair[1].lower()))
    urls: list[str] = []
    for _score, name in scored[:MAX_CANDIDATES]:
        link = direct_url(identifier, name)
        if link not in urls:
            urls.append(link)

    if urls:
        log(f"Archive.org「{identifier}」解析到 {len(urls)} 个补丁包直链，优先：{urls[0]}")
    else:
        log(f"[提醒] Archive.org「{identifier}」里没有找到可自动安装的压缩包")
    return urls
