"""SteamOS 版平台工具函数（薄适配层，不属于共享业务代码）。

仓库根的 ``src/`` 原封不动，本文件只提供 SteamOS / Linux 环境下
共享代码里缺失的那几个「系统交互」能力：字体、浏览器、剪贴板、
Steam 路径、7-Zip 名称、可执行位。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "SteamPatchLibrary"
IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")


def is_steamos() -> bool:
    if not IS_LINUX:
        return False
    try:
        text = Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False
    return any(key in text for key in ("steamos", "steamdeck", "holo"))


def platform_label() -> str:
    if IS_WINDOWS:
        return "Windows"
    if is_steamos():
        return "SteamOS"
    return "Linux" if IS_LINUX else sys.platform


def executable_name() -> str:
    return f"{APP_NAME}.exe" if IS_WINDOWS else APP_NAME


# ------------------------------------------------------------------ UI 字体
def font_families() -> list[str]:
    """Qt 会自动挑第一个已安装的字体；SteamOS 自带 Noto Sans。"""
    if IS_WINDOWS:
        return ["Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei"]
    return [
        "Noto Sans CJK SC", "Source Han Sans SC", "Noto Sans SC",
        "WenQuanYi Micro Hei", "DejaVu Sans", "Liberation Sans",
    ]


def css_font_stack() -> str:
    if IS_WINDOWS:
        return '"Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif'
    return ('"Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei", '
            '"DejaVu Sans", sans-serif')


def apply_app_font(app) -> None:
    """给 QApplication 设置跨平台字体（Windows 上等价于原来的 Segoe UI）。"""
    from PySide6.QtGui import QFont
    font = QFont()
    font.setFamilies(font_families())
    font.setPointSize(9)
    app.setFont(font)


# ------------------------------------------------------------ 浏览器 / 剪贴板
def open_url(url: str) -> bool:
    if not url:
        return False
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        if QDesktopServices.openUrl(QUrl(url)):
            return True
    except Exception:  # noqa: BLE001
        pass
    if IS_WINDOWS:
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return True
        except Exception:  # noqa: BLE001
            return False
    for cmd in (["xdg-open", url], ["gio", "open", url]):
        if shutil.which(cmd[0]) is None:
            continue
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
        except OSError:
            continue
    return False


def copy_to_clipboard(text: str) -> bool:
    """Qt 剪贴板优先，再退到 wl-copy / xclip / xsel。"""
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None and app.clipboard() is not None:
            app.clipboard().setText(text)
            return True
    except Exception:  # noqa: BLE001
        pass
    if IS_WINDOWS:
        return False
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"],
                ["xsel", "--clipboard", "--input"]):
        if shutil.which(cmd[0]) is None:
            continue
        try:
            proc = subprocess.run(cmd, input=text.encode("utf-8"),
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=8, check=False)
            if proc.returncode == 0:
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


# ---------------------------------------------------------------- Steam 路径
# CI 用 Python 3.11：Path.exists() / is_dir() 内部都是 Path.stat() -> os.stat()
# （pathlib.py:1013），而 3.11 的 _ignore_error 不认 EACCES。Steam Deck 上用
# root 挂载的 SD 卡（/run/media/root/SteamLibrary）会让一次普通的 exists()
# 直接抛 PermissionError，把窗口显示前的启动流程带崩。所有外部挂载点一律
# 走下面这组「显式接住 OSError」的探针，绝不用裸 Path.exists()。
_SKIPPED_LIBRARIES: list[str] = []


def safe_stat(path: Path | str):
    """返回 stat_result；任何 OSError（含 EACCES / EPERM）都返回 None。"""
    try:
        return os.stat(path)
    except OSError:
        return None


def safe_exists(path: Path | str) -> bool:
    return safe_stat(path) is not None


def safe_is_dir(path: Path | str) -> bool:
    import stat as _stat
    info = safe_stat(path)
    return info is not None and _stat.S_ISDIR(info.st_mode)


def can_list_dir(path: Path | str) -> bool:
    """目录能被当前用户 stat + 列出来（需要 r/x 位）。

    只 stat 成功还不够：`/run/media/root` 这类 700 root:root 的挂载点，
    父目录可见、子项能 stat，但一读内容就 EACCES。
    """
    if not safe_is_dir(path):
        return False
    try:
        with os.scandir(path) as entries:
            next(iter(entries), None)
    except OSError:
        return False
    return True


def note_skipped_library(path: Path | str, reason: str) -> None:
    """记下被跳过的游戏库，启动后写进日志区，方便用户自己修权限。"""
    text = f"{path}（{reason}）"
    if text not in _SKIPPED_LIBRARIES:
        _SKIPPED_LIBRARIES.append(text)
        print(f"[SteamPatchLibrary] 跳过不可访问的游戏库：{text}", file=sys.stderr)


def skipped_libraries() -> list[str]:
    return list(_SKIPPED_LIBRARIES)


def steam_client_candidates() -> list[Path]:
    out: list[Path] = []
    env = os.environ.get("STEAM_PATH")
    if env:
        out.append(Path(env))
    home = Path.home()
    out.extend([
        home / ".local" / "share" / "Steam",
        home / ".steam" / "steam",
        home / ".steam" / "root",
        home / ".steam",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        Path("/home/deck/.local/share/Steam"),
        Path("/home/deck/.steam/steam"),
    ])
    return out


def extra_library_candidates() -> list[Path]:
    """microSD / 外置存储挂载点（Steam Deck 的 /run/media）。

    只返回当前用户确实能 stat 且能列目录的库。root 挂载的 SD 卡
    （典型路径 /run/media/root/SteamLibrary）会被跳过并记进日志，而不是
    让 Python 3.11 的 Path.stat() 抛 EACCES 打断启动。
    """
    out: list[Path] = []
    for base in ("/run/media", "/media", "/mnt"):
        root = Path(base)
        if not can_list_dir(root):
            continue
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for child in children:
            if not safe_is_dir(child):
                continue
            if not can_list_dir(child):
                # /run/media/root 这类 700 root:root 的挂载点：能 stat、列不了内容
                note_skipped_library(child, "挂载点无读取权限，多为 root 挂载的 SD 卡")
                continue
            for candidate in (child / "SteamLibrary", child):
                if not safe_is_dir(candidate):
                    continue        # 不存在：正常的非 Steam 挂载点，静默跳过
                if not can_list_dir(candidate):
                    note_skipped_library(candidate, "无读取权限，多为 root 挂载的 SD 卡")
                    continue
                if candidate not in out:
                    out.append(candidate)
    return out


def looks_like_steam_root(path: Path) -> bool:
    if safe_is_dir(path / "steamapps"):
        return True
    return any(safe_exists(path / n) for n in ("steam.sh", "steam", "steamcmd"))


# ---------------------------------------------------------------- 7-Zip
def sevenzip_names() -> tuple[str, ...]:
    """7zzs 是官方 Linux 静态版；7z/7za 来自 p7zip / 发行版包。"""
    return ("7zzs", "7zz", "7z", "7za", "7zr")


def sevenzip_hint() -> str:
    return ("SteamOS 桌面模式先 `sudo steamos-readonly disable`，"
            "再 `sudo pacman -S p7zip`（或装 7zip AUR 包得到 7zzs）")


def make_executable(path: Path) -> None:
    if IS_WINDOWS:
        return
    try:
        path.chmod(path.stat().st_mode | 0o111)
    except OSError:
        pass
