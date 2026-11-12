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


def pin_window_icon(window, *roots: Path | str) -> bool:
    """把图标钉到窗口类和窗口实例上（仅 Windows，需在 show() 之前调用）。

    只调 QWidget.setWindowIcon 不够。Windows 11 任务栏在窗口出现后约 1 秒内向本
    进程发 WM_GETICON 取图标，本程序 show() 之后还要为上千个列表项做首屏布局与
    绘制，UI 线程被占住，explorer 的消息就超时了 —— 它随即退化成「通用应用图标」
    并缓存下来，之后无论重设多少次都不会刷新（实测 SetWindowPos(SWP_FRAMECHANGED)
    与 WS_EX_APPWINDOW 翻转都无效，只有真正隐藏再显示才会重建按钮）。

    窗口类图标（GCLP_HICON / GCLP_HICONSM）explorer 可以直接跨进程读取，不需要等
    本进程的消息循环响应，因此不受 UI 线程阻塞影响。实测把图标钉到类上之后，即使
    show() 后阻塞 3 秒，任务栏依然显示正确图标。

    返回 True 表示已钉上。加载出来的 HICON 故意不销毁：窗口类仍在引用它，进程
    退出时由系统统一回收。
    """
    if sys.platform != "win32":
        return False
    path = icon_path(*roots)
    if path is None:
        return False

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetClassLongPtrW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = ctypes.c_void_p
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x0010
    SM_CXICON, SM_CXSMICON = 11, 49
    GCLP_HICON, GCLP_HICONSM = -14, -34
    WM_SETICON, ICON_BIG, ICON_SMALL = 0x0080, 1, 0

    ico_path_str = str(path)
    try:
        # winId() 会创建原生窗口但不显示，任务栏此时还没登记按钮，正好先钉图标
        hwnd = int(window.winId())
        if not hwnd:
            return False
        big = user32.LoadImageW(None, ico_path_str, IMAGE_ICON,
                                user32.GetSystemMetrics(SM_CXICON), 0, LR_LOADFROMFILE)
        small = user32.LoadImageW(None, ico_path_str, IMAGE_ICON,
                                  user32.GetSystemMetrics(SM_CXSMICON), 0, LR_LOADFROMFILE)
        ok = False
        if big:
            user32.SetClassLongPtrW(hwnd, GCLP_HICON, big)
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big)
            ok = True
        if small:
            user32.SetClassLongPtrW(hwnd, GCLP_HICONSM, small)
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small)
            ok = True
        return ok
    except Exception:
        return False
