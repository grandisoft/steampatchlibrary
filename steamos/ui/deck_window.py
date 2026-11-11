"""Steam Deck / Linux 主窗口：继承共享主窗口，只覆盖外观与尺寸。

**结构不动**（用户选择「只加适配层，结构不动」）：所有业务逻辑仍然来自
仓库根 ``src/ui/main_window.py``，这里不复制也不改写，仅：

  * ``apply_theme()``      进程内替换共享 QSS 的字体栈
  * ``_qss()``             追加 Linux 基线 + 画像 QSS
  * ``apply_linux_profile`` 按 Linux 体系内画像设置尺寸 / 全屏 / 字体 / 触控
  * ``apply_linux_layout``  按真实分辨率重排侧栏标题行、头图、日志区
  * ``resizeEvent``         尺寸变化时重新计算内部几何

画像来源 ``steamos/ui/linux_profile.py``：只适配 SteamOS 游戏模式 / 桌面模式、
KDE / GNOME、Wayland / X11、Flatpak / AppImage、不同分辨率；不做 Windows 兼容。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer

from src.ui.main_window import SteamPatchWindow

from steamos.platform_utils import platform_label
from .deck_theme import apply_theme, deck_qss
from .linux_layout import apply_linux_layout, relayout
from .linux_profile import apply_linux_profile, detect_linux_profile


class SteamDeckWindow(SteamPatchWindow):
    def __init__(self, root: Path, profile: Any = None):
        # 共享主窗口构造时会调用 self._qss()，字体栈必须在此前替换好
        apply_theme()
        self._profile = profile if profile is not None else detect_linux_profile()
        self._layout_size: tuple[int, int] | None = None
        super().__init__(root)
        self.setWindowTitle(
            f"SteamPatchLibrary · 补丁库 · {platform_label()} · "
            f"{self._profile.label()} by Grandisoft"
        )
        # 尺寸 / 全屏 / 字体 / 触控全部交给 Linux 画像适配层，避免写死 1280x800
        self._profile_applied = apply_linux_profile(self, self._profile)
        # 内部几何（标题行拆行、头图缩放、日志高度）按真实分辨率再算一遍
        self._layout_applied = apply_linux_layout(self, self._profile)
        self._layout_size = (self.width(), self.height())
        # resize() 之后内层控件的 geometry 要等一次事件循环才定下来
        QTimer.singleShot(0, self._relayout_now)

    def _relayout_now(self) -> None:
        try:
            relayout(self, self._profile)
        except Exception:  # noqa: BLE001 - 布局适配失败不能影响启动
            pass
        self._layout_size = (self.width(), self.height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        size = (self.width(), self.height())
        if size == self._layout_size:
            return
        if getattr(self, "detail_layout", None) is None:   # 构造早期，控件还没建出来
            return
        self._layout_size = size
        try:
            relayout(self, self._profile)
        except Exception:  # noqa: BLE001
            pass
        # relayout 可能改动固定高度，最终尺寸以改动后为准
        self._layout_size = (self.width(), self.height())

    def _qss(self) -> str:
        return deck_qss(super()._qss(), self._profile)
