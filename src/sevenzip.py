"""定位并使用系统/内置的 7-Zip 做解压。

相比纯 Python 的 py7zr，官方的 7z 对真实游戏补丁更稳：支持全部 LZMA2 / BCJ2 /
固实压缩组合，且速度快得多。py7zr 仅作为找不到 7-Zip 时的兜底。

优先顺序：
  1. 打包进程序的 bin/7za.exe（或 7z.exe）
  2. 开发目录 assets/bin/7za.exe（或 7z.exe）
  3. 系统安装的 7-Zip（Program Files 下的 7z.exe）
  4. PATH 里的 7za / 7z
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .proc import silent_kwargs

LogFn = __import__("typing").Callable[[str], None]

_CACHED: "Path | None | object" = None


def find_7zip() -> Path | None:
    """返回可用的 7-Zip 可执行文件，找不到返回 None。"""
    global _CACHED
    if _CACHED is not None:
        return _CACHED if isinstance(_CACHED, Path) else None

    candidates: list[Path] = []

    # 1) 打包进程序的情况：_MEIPASS/bin/...
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", ""))
        if meipass:
            candidates += [meipass / "bin" / n for n in ("7za.exe", "7z.exe")]

    # 2) 开发目录 assets/bin/...
    root = Path(__file__).resolve().parents[1]
    candidates += [root / "assets" / "bin" / n for n in ("7za.exe", "7z.exe")]

    # 3) 系统安装的 7-Zip
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / "7-Zip" / "7z.exe")

    for c in candidates:
        if c and c.is_file():
            _CACHED = c
            return c

    # 4) PATH
    for name in ("7za.exe", "7z.exe", "7za", "7z"):
        p = shutil.which(name)
        if p:
            _CACHED = Path(p)
            return _CACHED

    _CACHED = False
    return None


def _decode(data: bytes | None) -> str:
    """把 7-Zip 的控制台输出解成文本。

    7z.exe 的错误信息走系统本地编码（中文 Windows 是 GBK），日志里的中文文件名
    也会原样带出来；直接 text=True 会按 UTF-8 解码并在子线程里抛 UnicodeDecodeError，
    连带 proc.stderr 变成 None、后面切片的代码再崩一次。这里逐级兜底，只求不炸。
    """
    if not data:
        return ""
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def extract(archive: Path, dest: Path, *, log_cb: LogFn | None = None) -> bool:
    """用 7-Zip 把归档解压到 dest。成功返回 True；任何原因失败返回 False（调用方兜底）。"""
    log = log_cb or (lambda _m: None)
    exe = find_7zip()
    if exe is None:
        return False

    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [str(exe), "x", "-y", "-bd", "-bso0", "-bsp0",
           str(archive), f"-o{str(dest)}"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(exe.parent),  # 让 7z.exe 能找到同目录的 7z.dll
            capture_output=True,
            timeout=900,
            **silent_kwargs(),     # 无控制台程序里解压时不弹黑窗
        )
    except Exception as exc:  # noqa: BLE001
        log(f"7-Zip 调用失败：{exc}")
        return False

    rc = proc.returncode
    if rc == 0:
        log(f"已使用 7-Zip 解压：{archive.name}")
        return True
    if rc == 1:
        # 7-Zip 返回 1 表示存在非致命警告（如个别文件只读跳过），通常仍解压成功
        log(f"7-Zip 解压完成（返回码 1，存在非致命警告）：{archive.name}")
        return True
    log(f"7-Zip 解压失败，返回码 {rc}：{_decode(proc.stderr)[:300]}")
    return False


def version() -> str:
    exe = find_7zip()
    if exe is None:
        return "未找到 7-Zip"
    try:
        out = subprocess.run(
            [str(exe)], capture_output=True, timeout=10, **silent_kwargs()
        )
        text = _decode(out.stdout) + _decode(out.stderr)
        for line in text.splitlines():
            if "7-Zip" in line and "Copyright" in line:
                return line.strip()
    except Exception:  # noqa: BLE001
        return "7-Zip（版本读取失败）"
    return "7-Zip"
