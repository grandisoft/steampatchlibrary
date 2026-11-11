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
    """microSD / 外置存储挂载点（Steam Deck 的 /run/media）。"""
    out: list[Path] = []
    for base in ("/run/media", "/media", "/mnt"):
        root = Path(base)
        if not root.is_dir():
            continue
        try:
            for child in root.iterdir():
                if child.is_dir():
                    out.extend([child / "SteamLibrary", child])
        except OSError:
            continue
    return out


def looks_like_steam_root(path: Path) -> bool:
    try:
        if (path / "steamapps").is_dir():
            return True
        return any((path / n).exists() for n in ("steam.sh", "steam", "steamcmd"))
    except OSError:
        return False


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
