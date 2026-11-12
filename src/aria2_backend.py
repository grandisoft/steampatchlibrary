"""aria2 下载后端：断点续传 + 进度回传，作为补丁包下载的首选引擎。

为什么用 aria2：
- 内置断点续传（``-c`` + ``.aria2`` 控制文件），网络抖动自动重试并续传，比手写 Range 更稳；
- 天然多连接分块下载，对大补丁包速度明显更快；
- 控制台输出里自带进度信息，逐行解析即可得到下载进度与速度。

优先顺序（与 sevenzip.py 同构，保证开发态 / 打包态都能找到二进制）：
  1. 打包进程序：_MEIPASS/bin/aria2c.exe
  2. 开发目录：assets/bin/aria2c.exe（Windows）/ assets/bin/aria2c（Linux）
  3. 系统 PATH 里的 aria2c（SteamOS/Deck 上若已装 aria2 则直接复用）

找不到 aria2c 时，downloader.download() 会自动回退到基于 requests 的实现，
因此本模块的所有失败都应通过 Aria2Error 暴露，交由上层决定回退。

许可证：aria2 为 GPLv2，完整文本见 assets/bin/aria2-GPL-COPYING.txt。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

# 复用 downloader 里已验证的工具与异常，避免重复实现
from .downloader import (
    DownloadCancelled,
    DownloadError,
    DownloadResult,
    _filename_from_response,
    _safe_filename,
    sha256_file,
)
from .netproxy import describe, system_proxies
from .proc import silent_kwargs

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int, float], None]
CancelFn = Callable[[], bool]

# aria2 控制台进度行形如：
#   [#f3bd78 240KiB/2.3MiB(9%) CN:1 DL:118KiB ETA:18s]
# 大小未知时 total 段为 n/a：[#.. 0B/n/a(0%) CN:1 DL:0B]
_PROGRESS_RE = re.compile(
    r"\[#[0-9a-fA-F]+\s+"
    r"(\d+(?:\.\d+)?)(KiB|MiB|GiB|TiB|B)/"        # 已下载 数值+单位
    r"(?:(\d+(?:\.\d+)?)(KiB|MiB|GiB|TiB|B)|n/a)"  # 总大小（可能是 n/a）
    r"\((\d+(?:\.\d+)?)%\)\s+"
    r"CN:\d+\s+DL:(\d+(?:\.\d+)?)(KiB|MiB|GiB|TiB|B)"  # 当前速度
)

_UNIT = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}

_CACHED: object = None  # 缓存查找结果：Path / False


def find_aria2c() -> Path | None:
    """返回可用的 aria2c 可执行文件，找不到返回 None（结果会缓存）。"""
    global _CACHED
    if _CACHED is not None:
        return _CACHED if isinstance(_CACHED, Path) else None

    candidates: list[Path] = []

    # 1) 打包进程序的情况：_MEIPASS/bin/aria2c.exe
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", ""))
        if meipass:
            candidates.append(meipass / "bin" / "aria2c.exe")

    # 2) 开发目录
    root = Path(__file__).resolve().parents[1]
    candidates += [
        root / "assets" / "bin" / "aria2c.exe",
        root / "assets" / "bin" / "aria2c",
    ]

    for c in candidates:
        if c.is_file():
            _CACHED = c
            return c

    # 3) 系统 PATH（SteamOS/Deck 上可能已安装 aria2）
    p = shutil.which("aria2c")
    if p:
        _CACHED = Path(p)
        return _CACHED

    _CACHED = False
    return None


def aria2_supported() -> bool:
    """是否已具备 aria2c 二进制；上层据此决定是否走本后端。"""
    return find_aria2c() is not None


class Aria2Error(DownloadError):
    """aria2 引擎自身的问题（启动失败 / 非零退出 / 校验不通过）。

    注意：网络不可达这类「与引擎无关」的失败仍抛出 downloader.DownloadError，
    由上层直接传播，不回退到 requests（因为请求本身就不通）。"""


def _parse_progress(line: str):
    """解析一行 aria2 进度；匹配不到返回 None。"""
    m = _PROGRESS_RE.search(line)
    if not m:
        return None
    done = float(m.group(1)) * _UNIT[m.group(2)]
    if m.group(3) is None:
        total = 0  # 服务器未返回 Content-Length
    else:
        total = float(m.group(3)) * _UNIT[m.group(4)]
    speed = float(m.group(6)) * _UNIT[m.group(7)]
    return int(done), int(total), int(speed)


def _head_meta(url: str, proxies: dict | None, log: LogFn):
    """发一次轻量请求只为取文件名 / 远端大小 / 拦掉网页。不下载正文。"""
    import requests

    session = requests.Session()
    session.headers.update({"User-Agent": "SteamPatchLibrary/1.0"})
    if proxies:
        session.proxies.update(proxies)
    try:
        resp = session.get(url, stream=True, timeout=(10, 30), allow_redirects=True)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise DownloadError(f"下载请求失败：{exc}") from exc

    # 防护：返回的是网页而非文件本体（与 requests 后端一致的拦截）
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if ctype.startswith("text/html"):
        resp.close()
        raise DownloadError(
            f"返回的是网页（Content-Type: text/html），不是可下载的文件，"
            f"请确认该地址是否为直链：{url}"
        )
    name = _safe_filename(_filename_from_response(url, resp))
    remote_size = int(resp.headers.get("Content-Length") or 0)
    resp.close()
    return name, remote_size


def aria2_download(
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
    """用 aria2c 把 url 下载到 dest_dir，支持断点续传与进度回调。

    行为保证与 downloader.download 一致：
      - 完整文件已存在且满足 sha256 / 同尺寸校验时直接复用；
      - 上次被中断（残留 ``.aria2`` 控制文件）时断点续传；
      - 完成后再次校验大小 / sha256，不通过则删除文件。
    """
    log = log_cb or (lambda _m: None)
    cancel = cancel_cb or (lambda: False)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    exe = find_aria2c()
    if exe is None:
        raise Aria2Error("未找到 aria2c 可执行文件")

    # aria2 不读 Windows 系统代理，设置里也没填时用它兜底，否则会退化成纯直连
    if not proxies:
        proxies = system_proxies()

    name, remote_size = _head_meta(url, proxies, log)
    final = dest_dir / name
    control = dest_dir / (name + ".aria2")   # aria2 控制文件
    part = dest_dir / (name + ".part")        # 兼容 requests 后端遗留的 .part

    # --- 复用到期的完整文件 / 清理损坏文件 ---
    if control.exists():
        # 上次 aria2 异常退出（崩溃 / 被强杀 / 网络断在半路）会留下控制文件。
        # 若文件其实已经下全，就必须直接复用：否则会拿一份过期的分片状态去续传，
        # 远端 302 到别的 CDN 节点或 ETag 变化时 aria2 会反复失败，表现为「下不动」。
        if final.exists() and remote_size and final.stat().st_size == remote_size:
            control.unlink(missing_ok=True)
            log(f"缓存文件已完整（{remote_size / 1048576:.1f} MB），清理残留控制文件后直接复用")
            return DownloadResult(final, remote_size, True, name)
        # 上次 aria2 没下完，交给下面的 -c 续传，不要动它
        log("发现上次未完成的下载，将从断点继续")
    elif final.exists() and not force:
        if sha256:
            if sha256_file(final, cancel).lower() == sha256:
                log(f"缓存校验通过，跳过下载（{final.stat().st_size / 1048576:.1f} MB）")
                return DownloadResult(final, final.stat().st_size, True, name)
            final.unlink(missing_ok=True)
            control.unlink(missing_ok=True)
            part.unlink(missing_ok=True)
        elif remote_size and final.stat().st_size == remote_size:
            log(f"发现同尺寸缓存，跳过下载（{remote_size / 1048576:.1f} MB）")
            return DownloadResult(final, remote_size, True, name)
        else:
            final.unlink(missing_ok=True)
            control.unlink(missing_ok=True)
            part.unlink(missing_ok=True)
    if force:
        final.unlink(missing_ok=True)
        control.unlink(missing_ok=True)
        part.unlink(missing_ok=True)

    # --- 启动 aria2c ---
    cmd = [
        str(exe),
        "-c",                         # 断点续传
        "--allow-overwrite=true",
        "--auto-file-renaming=false",
        "--file-allocation=none",
        "--split=4",                  # 多连接分块，提速
        "--max-connection-per-server=4",
        "--min-split-size=1M",
        "--connect-timeout=15",
        "--timeout=30",
        "--max-tries=20",
        "--retry-wait=3",
        "--summary-interval=1",       # 约每秒一行进度
        "--console-log-level=warn",
        "--download-result=hide",
        "--user-agent=SteamPatchLibrary/1.0",
        f"--dir={dest_dir}",
        f"--out={name}",
        url,
    ]
    proxy = describe(proxies)
    if proxy:
        cmd.append(f"--all-proxy={proxy}")

    log(f"使用 aria2 下载（断点续传{'，代理 ' + proxy if proxy else ''}）：{url}")
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # aria2 进度与错误信息都写到 stdout
            text=True,
            bufsize=1,
            encoding="utf-8",
            errors="replace",
            **silent_kwargs(),
        )
    except OSError as exc:
        raise Aria2Error(f"无法启动 aria2c：{exc}") from exc

    # 另起线程读 stdout，主线程负责轮询取消并回传进度（避免在管道上阻塞无法响应取消）
    latest: dict = {}
    err_lines: list[str] = []
    stop = threading.Event()

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if stop.is_set():
                    break
                parsed = _parse_progress(line)
                if parsed:
                    latest["p"] = parsed
                else:
                    s = line.strip()
                    # 只保留真正有用的错误行，丢弃进度摘要的分隔与表头
                    if s and "Progress Summary" not in s and "====" not in s \
                            and "FILE:" not in s and "----" not in s:
                        err_lines.append(s)
                        if len(err_lines) > 40:
                            err_lines.pop(0)
        except Exception:
            pass

    reader = threading.Thread(target=_reader, daemon=True)
    reader.start()

    try:
        while proc.poll() is None:
            if cancel():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
                # 保留 final + control，便于下次 -c 续传
                raise DownloadCancelled()
            p = latest.get("p")
            if p and progress_cb:
                progress_cb(p[0], p[1], p[2])
            time.sleep(0.1)
    finally:
        stop.set()
        reader.join(timeout=3)

    rc = proc.returncode
    if rc != 0:
        tail = "\n".join(err_lines[-15:]) or "（无可用错误信息）"
        raise Aria2Error(f"aria2 退出码 {rc}：{tail}")

    if not final.exists():
        raise Aria2Error("aria2 结束但未生成文件")

    size = final.stat().st_size
    # 完整下载完成后 aria2 会删掉控制文件；若控制文件还在说明是续传中的异常态
    if remote_size and size != remote_size and not control.exists():
        final.unlink(missing_ok=True)
        raise Aria2Error(f"文件大小不符（期望 {remote_size}，实际 {size}）")
    if sha256:
        actual = sha256_file(final, cancel)
        if actual.lower() != sha256:
            final.unlink(missing_ok=True)
            raise Aria2Error("SHA256 校验失败，文件已删除")

    # 末尾再补一次满进度（aria2 收尾阶段可能没打印 100% 行）
    if progress_cb:
        progress_cb(size, size, 0)

    log(f"下载完成：{final.name}（{size / 1048576:.1f} MB）")
    return DownloadResult(final, size, False, name)
