"""SteamPatchLibrary 入口 —— Windows x64 桌面程序。"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from src.ui.icons import app_icon, pin_window_icon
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
    app.setDesktopFileName("SteamPatchLibrary")
    app.setFont(QFont("Segoe UI", 9))

    # 任务栏图标要「应用级 QIcon + 窗口类图标」双保险，原因见 pin_window_icon 的注释：
    # 光设 QIcon 时，explorer 在窗口出现后约 1 秒内来取图标，而本程序 show() 之后还要
    # 为上千个列表项做首屏布局，UI 线程一忙消息就超时，任务栏便退化成默认白图标并缓存。
    # 另外两点也已验证过：
    #   1. 不要调 SetCurrentProcessExplicitAppUserModelID —— 设了 AppID 但系统里没有
    #      对应的开始菜单快捷方式注册时，Win11 会按 AppID 找图标，找不到就显示空白；
    #   2. show() 之后再重设图标救不回来，SetWindowPos(SWP_FRAMECHANGED)、翻转
    #      WS_EX_APPWINDOW 都无效，只有真正隐藏再显示才会重建任务栏按钮。
    root = app_root()
    icon = app_icon(root)
    if not icon.isNull():
        app.setWindowIcon(icon)

    window = SteamPatchWindow(root)
    pin_window_icon(window, root)      # 必须在 show() 之前，先把原生窗口的类图标钉好
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
