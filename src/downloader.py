"""补丁包 / 头图下载：流式、带进度与速度、支持断点续传、SHA256 校验、取消。"""
from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

import requests

from .netproxy import describe, system_proxies

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int, float], None]  # downloaded, total, bytes/s
CancelFn = Callable[[], bool]


class DownloadError(Exception):
    pass


class DownloadCancelled(Exception):
    pass


@dataclass
class DownloadResult:
    path: Path
    size: int
    reused_cache: bool = False
    filename: str = ""


def _filename_from_response(url: str, response: requests.Response) -> str:
    disposition = response.headers.get("Content-Disposition", "")
    match = re.search(r"filename\*?=(?:UTF-8''|\")?([^\";]+)", disposition, re.IGNORECASE)
    if match:
        return unquote(match.group(1).strip().strip('"'))
    name = Path(unquote(urlparse(url).path)).name
    if not name:
        name = "patch.bin"
    return name


def _safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "patch.bin"


def resolve_local_path(value: str, root: Path) -> Path | None:
    """把配置里的 localFile 解析成本地文件路径。

    支持：绝对路径、相对程序根目录的路径、~、%USERPROFILE% 等环境变量、
    以及 file:///C:/... 形式。路径不存在时返回 None，由调用方决定是否回退联网。
    """
    if not value:
        return None
    text = value.strip().strip('"').strip("'")
    if text.lower().startswith("file://"):
        parsed = urlparse(text)
        text = url2pathname(parsed.path)
        if parsed.netloc and parsed.netloc.lower() not in ("", "localhost"):
            text = f"//{parsed.netloc}{text}"
    text = os.path.expandvars(os.path.expanduser(text))
    path = Path(text)
    if not path.is_absolute():
        path = Path(root) / path
    try:
        resolved = path.resolve()
    except OSError:
        return None
    return resolved if resolved.is_file() else None


def sha256_file(path: Path, cancel_cb: CancelFn | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            if cancel_cb and cancel_cb():
                raise DownloadCancelled()
            digest.update(chunk)
    return digest.hexdigest()


def _requests_download(
    url: str,
    dest_dir: Path,
    *,
    progress_cb: ProgressFn | None = None,
    cancel_cb: CancelFn | None = None,
    log_cb: LogFn | None = None,
    sha256: str = "",
    filename_hint: str = "",
    force: bool = False,
    proxies: dict | None = None,
) -> DownloadResult:
    """基于 requests 的下载实现（aria2 不可用时的兜底）。"""
    log = log_cb or (lambda _msg: None)
    cancelled = cancel_cb or (lambda: False)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    log(f"请求 {url}")
    # 先用 GET 拿头信息（部分站点不支持 HEAD），stream=True 不立刻拉正文
    session = requests.Session()
    session.headers.update({"User-Agent": "SteamPatchLibrary/1.0"})
    if proxies:
        session.proxies.update(proxies)
        log(f"使用代理：{proxies.get('https') or proxies.get('http')}")

    try:
        resp = session.get(url, stream=True, timeout=(10, 30), allow_redirects=True)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise DownloadError(f"下载请求失败：{exc}") from exc

    # 防护：部分「载点」返回的是网页（如网盘预览页）而非文件本体，
    # 直接存盘会得到一个无用的 HTML，必须拦下来以免静默损坏。
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if ctype.startswith("text/html"):
        resp.close()
        raise DownloadError(
            f"返回的是网页（Content-Type: text/html），不是可下载的文件，"
            f"请确认该地址是否为直链：{url}"
        )

    name = _safe_filename(filename_hint or _filename_from_response(url, resp))
    final_path = dest_dir / name
    part_path = dest_dir / (name + ".part")

    remote_size = int(resp.headers.get("Content-Length") or 0)
    accept_ranges = "bytes" in resp.headers.get("Accept-Ranges", "").lower()

    # 关闭「复用」时忽略一切缓存，强制重新下载并覆盖
    if force:
        final_path.unlink(missing_ok=True)
        part_path.unlink(missing_ok=True)
        log("已关闭复用，忽略已有补丁包，重新下载")

    # 完整文件已存在：按校验值或长度判断是否可直接复用
    if final_path.exists() and not force:
        cached_size = final_path.stat().st_size
        if sha256:
            log("发现缓存，正在校验 SHA256 …")
            if sha256_file(final_path, cancelled).lower() == sha256:
                log(f"缓存校验通过，跳过下载（{cached_size / 1048576:.1f} MB）")
                resp.close()
                return DownloadResult(final_path, cached_size, True, name)
            log("缓存校验不通过，重新下载")
            final_path.unlink(missing_ok=True)
        elif remote_size and cached_size == remote_size:
            log(f"发现同尺寸缓存，跳过下载（{cached_size / 1048576:.1f} MB）")
            resp.close()
            return DownloadResult(final_path, cached_size, True, name)
        else:
            final_path.unlink(missing_ok=True)

    # 断点续传
    offset = 0
    if part_path.exists() and accept_ranges and not sha256 and not force:
        offset = part_path.stat().st_size
        if offset and remote_size and offset < remote_size:
            log(f"从 {offset / 1048576:.1f} MB 处续传")
            resp.close()
            try:
                headers = {"Range": f"bytes={offset}-"}
                resp = session.get(url, stream=True, timeout=(10, 30), headers=headers)
                if resp.status_code != 206:
                    offset = 0
                    part_path.unlink(missing_ok=True)
                    resp.close()
                    resp = session.get(url, stream=True, timeout=(10, 30))
                    resp.raise_for_status()
            except requests.RequestException as exc:
                raise DownloadError(f"续传失败：{exc}") from exc
        else:
            offset = 0
            part_path.unlink(missing_ok=True)

    total = remote_size + offset if remote_size else 0
    done = offset
    mode = "ab" if offset else "wb"
    started = time.monotonic()
    last_report = 0.0

    try:
        with part_path.open(mode) as fh:
            for chunk in resp.iter_content(chunk_size=256 * 1024):
                if cancelled():
                    raise DownloadCancelled()
                if not chunk:
                    continue
                fh.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if progress_cb and (now - last_report > 0.08 or done == total):
                    elapsed = max(now - started, 0.001)
                    speed = (done - offset) / elapsed
                    progress_cb(done, total, speed)
                    last_report = now
    except requests.RequestException as exc:
        raise DownloadError(f"传输中断：{exc}") from exc
    finally:
        resp.close()

    if remote_size and done != total:
        raise DownloadError(f"文件不完整：期望 {total} 字节，实际 {done} 字节")

    if sha256:
        log("正在校验 SHA256 …")
        actual = sha256_file(part_path, cancelled)
        if actual.lower() != sha256:
            part_path.unlink(missing_ok=True)
            raise DownloadError("SHA256 校验失败，文件已被删除，请检查配置里的 sha256")

    os.replace(part_path, final_path)
    log(f"下载完成：{final_path.name}（{done / 1048576:.1f} MB）")
    return DownloadResult(final_path, done, False, name)


def download(
    url: str,
    dest_dir: Path,
    *,
    progress_cb: ProgressFn | None = None,
    cancel_cb: CancelFn | None = None,
    log_cb: LogFn | None = None,
    sha256: str = "",
    filename_hint: str = "",
    force: bool = False,
    proxies: dict | None = None,
    prefer_aria2: bool = True,
) -> DownloadResult:
    """把 url 下载到 dest_dir，返回最终文件路径。

    优先用 aria2 引擎（断点续传 + 多连接提速 + 进度回传）；只有 aria2 引擎
    自身出错（而非网络不可达）时才回退到内置的 requests 实现。两者对外接口与
    行为保证完全一致，调用方无需关心底层用的是哪个。

    代理：程序设置里配了就用配置；没配就沿用系统代理（Windows 注册表里
    登记的那个）。旧版纯 requests 靠 ``trust_env`` 自动走系统代理，aria2 不会，
    不显式传的话「没填代理」就退化成纯直连，GitHub 等站点会下不动。
    """
    log = log_cb or (lambda _msg: None)
    if not proxies:
        inherited = system_proxies()
        if inherited:
            log(f"未配置代理，沿用系统代理：{describe(inherited)}")
            proxies = inherited
    if prefer_aria2:
        try:
            from . import aria2_backend
            if aria2_backend.aria2_supported():
                return aria2_backend.aria2_download(
                    url, dest_dir,
                    progress_cb=progress_cb, cancel_cb=cancel_cb, log_cb=log_cb,
                    sha256=sha256, filename_hint=filename_hint, force=force,
                    proxies=proxies,
                )
        except DownloadCancelled:
            raise
        except aria2_backend.Aria2Error as exc:
            # aria2 引擎自身失败（启动失败 / 非零退出 / 校验不通过）：回退到内置下载器
            log(f"aria2 下载失败，回退到内置下载器：{exc}")
        except Exception as exc:  # noqa: BLE001 - 任何意外都兜底，不让后台线程静默崩
            log(f"aria2 调用异常，回退到内置下载器：{exc}")
    return _requests_download(
        url, dest_dir,
        progress_cb=progress_cb, cancel_cb=cancel_cb, log_cb=log_cb,
        sha256=sha256, filename_hint=filename_hint, force=force, proxies=proxies,
    )


def _has_image_magic(data: bytes) -> bool:
    """按文件头判断常见图片格式，避免把 HTML 错误页当成头图缓存。"""
    return (
        data.startswith(b"\xff\xd8\xff")                      # JPEG
        or data.startswith(b"\x89PNG\r\n\x1a\n")              # PNG
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")    # WebP
        or data.startswith((b"GIF87a", b"GIF89a"))            # GIF
    )


def _valid_image_response(data: bytes, ctype: str) -> bool:
    ctype = (ctype or "").lower()
    if not data or len(data) < 512:
        return False
    if any(k in ctype for k in ("text/html", "application/json", "text/plain")):
        return False
    if _has_image_magic(data):
        return True
    # 少数 CDN 不带标准魔数时，退而信任 Content-Type
    return "image/" in ctype and len(data) >= 1024


def adopt_local_image(src: Path, dest: Path) -> Path | None:
    """把一个本地图片作为头图缓存；src == dest 时直接复用，失败返回 None。"""
    src, dest = Path(src), Path(dest)
    try:
        if not src.is_file() or src.stat().st_size == 0:
            return None
        with src.open("rb") as fh:
            head = fh.read(16)
        if not _has_image_magic(head):
            return None
        if src.resolve() == dest.resolve():
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(src.read_bytes())
        os.replace(tmp, dest)
        return dest
    except OSError:
        return None


def fetch_image(
    url: str,
    dest: Path,
    *,
    timeout: tuple[float, float] = (2.0, 4.0),
    proxies: dict | None = None,
) -> Path | None:
    """下载头图；只接受真正的图片，失败返回 None（不写坏缓存，便于来源链回退）。"""
    dest = Path(dest)
    if dest.exists() and dest.stat().st_size > 0:
        try:
            with dest.open("rb") as fh:
                head = fh.read(16)
        except OSError:
            head = b""
        if _has_image_magic(head):
            return dest
        # 历史遗留的坏缓存（例如误存的 HTML），删掉让后续来源重试
        try:
            dest.unlink()
        except OSError:
            pass
    try:
        resp = requests.get(
            url, timeout=timeout, headers={"User-Agent": "SteamPatchLibrary/1.0"}, proxies=proxies
        )
        resp.raise_for_status()
        data = resp.content
        if not _valid_image_response(data, resp.headers.get("Content-Type", "")):
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, dest)
        return dest
    except (requests.RequestException, OSError):
        return None


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


def human_speed(num: float) -> str:
    return human_size(num).replace(" ", "") + "/s"
