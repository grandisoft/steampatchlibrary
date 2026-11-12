"""SteamPatchLibrary 入口 —— Windows x64 桌面程序。"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from src.ui.icons import app_icon
from src.ui.main_window import SteamPatchWindow

# 任务栏按 AppUserModelID 分组；不声明时进程可能沿用宿主（python.exe）的图标
APP_USER_MODEL_ID = "Grandisoft.SteamPatchLibrary"


def app_root() -> Path:
    """源码运行：项目根目录；打包运行：exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def claim_taskbar_identity() -> None:
    """Windows 任务栏图标归属自身 AppID，而不是 python.exe / 默认图标。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def main() -> int:
    claim_taskbar_identity()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("SteamPatchLibrary")
    app.setOrganizationName("SteamPatchLibrary")
    app.setDesktopFileName("SteamPatchLibrary")
    app.setFont(QFont("Segoe UI", 9))
    icon = app_icon(app_root())
    if not icon.isNull():
        app.setWindowIcon(icon)

    window = SteamPatchWindow(app_root())
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
