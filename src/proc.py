"""子进程启动工具：让控制台型子进程静默运行，不弹出黑色窗口。

打包成 ``--windowed``（无控制台）的程序本身没有控制台窗口，此时用
``subprocess`` 拉起控制台程序（aria2c、7z 等），Windows 会为子进程新建一个
控制台窗口 —— 表现为下载/解压时闪一下黑框。加 ``CREATE_NO_WINDOW`` 即可避免；
再叠加 ``STARTF_USESHOWWINDOW`` + ``SW_HIDE`` 作双保险（个别壳程序会忽略
creationflags，但 startupinfo 仍生效）。非 Windows 平台无需处理。
"""
from __future__ import annotations

import subprocess
import sys


def silent_kwargs() -> dict:
    """返回应传给 subprocess 的「隐藏窗口」关键字参数（非 Windows 为空）。"""
    if sys.platform != "win32":
        return {}
    kwargs: dict = {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    }
    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        kwargs["startupinfo"] = startupinfo
    except Exception:  # noqa: BLE001 - 拿不到就只靠 creationflags
        pass
    return kwargs
