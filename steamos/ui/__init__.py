"""SteamOS / Linux 专属 UI 层（共享业务代码仍在仓库根 src/）。

结构不动：``deck_window.SteamDeckWindow`` 继续继承 ``src.ui.main_window.SteamPatchWindow``。
``linux_profile`` 只做 Linux 体系内画像检测与外观应用，不兼容也不判断 Windows。
"""
