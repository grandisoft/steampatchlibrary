"""应用图标的统一查找入口。

查找顺序：打包态 `_MEIPASS/assets` → 运行时根目录（exe 同级 / 源码根）的 `assets`。
Windows 优先用 .ico（内含 16~256 多尺寸，任务栏与 Alt-Tab 取图更清晰），
其它平台用 .png（Linux desktop 与窗口图标通用）。
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QIcon

WIN_NAMES = ("icon.ico", "icon.png")
OTHER_NAMES = ("icon.png", "icon.ico")


def icon_path(*roots: Path | str) -> Path | None:
    """返回首个存在的可用图标文件；都没有则返回 None。"""
    bundle = getattr(sys, "_MEIPASS", None)
    bases: list[Path] = [Path(bundle)] if bundle else []
    bases.extend(Path(root) for root in roots)
    names = WIN_NAMES if sys.platform == "win32" else OTHER_NAMES
    for base in bases:
        for name in names:
            path = base / "assets" / name
            if path.is_file():
                return path
    return None


def app_icon(*roots: Path | str) -> QIcon:
    """按查找顺序构造 QIcon；找不到时返回空图标（调用方可判 isNull）。"""
    path = icon_path(*roots)
    return QIcon(str(path)) if path else QIcon()
