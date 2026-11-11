"""SteamPatchLibrary 入口 —— Windows x64 桌面程序。"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from src.ui.main_window import SteamPatchWindow


def app_root() -> Path:
    """源码运行：项目根目录；打包运行：exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("SteamPatchLibrary")
    app.setOrganizationName("SteamPatchLibrary")
    app.setFont(QFont("Segoe UI", 9))

    window = SteamPatchWindow(app_root())
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
