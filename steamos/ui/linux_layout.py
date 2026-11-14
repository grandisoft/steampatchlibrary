"""Linux 侧布局自适应：按真实分辨率重排共享主窗口的几何。

约束与 ``linux_profile`` 一致：**不改 src/ui/main_window.py**，本模块只对已经
创建好的控件做尺寸、边距与个别行的排列调整。

解决的实际问题（Deck 1280×800 上量出来的）：

* 侧栏标题行需要 398px，但侧栏只有 320px —— 三档开关被压到
  「一般向 42→13px」，文字全截断。计数标签「342 / 680 款」占了 132px 是主因。
* 详情头图写死 460×215，视口窄于 512px 时直接横向溢出。
* 日志区写死 140px，小窗口下把补丁列表挤没。
* 窗口尺寸被 ``min(1240, 730)`` 卡住，外接 1080p / 2K 屏也开不大。

这里把标题行拆成两行（标题+计数 / 三档开关独占一行），并让头图、日志高度、
内容边距随窗口尺寸重算；``relayout`` 会在每次 resize 时被调用。

所有 Qt 导入都在函数内，构建链自检（无 PySide6）也能安全 import 本模块。
"""
from __future__ import annotations

from typing import Any

__all__ = ["apply_linux_layout", "relayout"]

# 与 src/ui/main_window.py 的 HEADER_W/HEADER_H 保持一致（Steam 头图比例）
HEADER_W, HEADER_H = 460, 215

SIDEBAR_MIN = 280
SIDEBAR_ROOMY = 320
SIDEBAR_MAX = 340

# 默认内容边距，与共享主窗口 _build_detail 里的设置一致
MARGIN_ROOMY = (26, 22, 26, 22)
MARGIN_TIGHT = (16, 14, 16, 14)


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _sidebar(window: Any) -> Any:
    from PySide6.QtWidgets import QWidget

    return window.findChild(QWidget, "sidebar")


# ----------------------------------------------------------- 标题行拆两行
def _split_title_row(window: Any, sidebar: Any) -> bool:
    """把三档开关从「游戏库 + 刷新 + 计数」那一行挪到独立一行。

    只在侧栏放不下时做（按 sizeHint 判断），幂等：已经拆过就直接返回 True。
    """
    from PySide6.QtWidgets import QHBoxLayout

    if sidebar is None:
        return False
    layout = sidebar.layout()
    if layout is None or layout.count() == 0:
        return False
    first = layout.itemAt(0)
    title_row = first.layout() if first is not None else None
    if title_row is None:
        return False
    switch = getattr(window, "mode_switch", None)
    if switch is None:
        return False
    if title_row.indexOf(switch) == -1:      # 已经挪走了
        return True

    need = title_row.sizeHint().width()
    have = sidebar.width() or 0
    if have <= 0:
        have = sidebar.minimumWidth()
    if have >= 360 and need <= have:
        return False                          # 侧栏够宽，保持原样

    title_row.removeWidget(switch)
    holder = QHBoxLayout()
    holder.setContentsMargins(10, 0, 10, 8)
    holder.setSpacing(6)
    holder.addWidget(switch, 0)
    holder.addStretch(1)
    layout.insertLayout(1, holder)
    switch.show()
    return True


# --------------------------------------------------------------- 计数标签
def _tune_count_label(window: Any) -> None:
    """计数文本「342 / 680 款」会随筛选变化，不能让它把整行撑爆。

    注意：不能用 ``QSizePolicy.Ignored`` —— 那样 sizeHint 归零，
    前面又有 stretch，实测会被压成 0 宽、数字直接消失。
    """
    from PySide6.QtWidgets import QSizePolicy

    label = getattr(window, "library_count", None)
    if label is None:
        return
    if label.objectName() != "libraryCount":
        label.setObjectName("libraryCount")   # 单独套样式：去掉 letter-spacing
        # objectName 改了要重新 polish，否则新 QSS 规则不生效
        style = label.style()
        if style is not None:
            style.unpolish(label)
            style.polish(label)
    label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
    label.setMinimumWidth(0)


# ------------------------------------------------------------- 简繁开关
def _tune_lang_switch(window: Any, profile: Any = None) -> str:
    """顶栏简/繁胶囊按画像放大一点：Linux 字体更宽，Deck 还要照顾触控。

    共享控件写死 54x22；这里只改几何，防住溢出的关键是
    ``deck_theme.SMALL_SWITCH_QSS`` 把通用按钮的 min-height 归零。
    """
    from PySide6.QtWidgets import QSizePolicy

    switch = getattr(window, "lang_switch", None)
    if switch is None:
        return ""
    touch = bool(getattr(profile, "touch_first", False))
    width, height = (72, 30) if touch else (62, 26)
    switch.setFixedSize(width, height)
    # QPushButton 垂直策略默认是 Fixed，不改成 Expanding 的话按钮只按字号
    # 撑到 12px，放大后的胶囊里会出现「文字缩在中间、上下空一大截」的错位。
    for name in ("btn_hans", "btn_hant"):
        btn = getattr(switch, name, None)
        if btn is not None:
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    return f"{width}x{height}"


# ----------------------------------------------------------------- 顶栏
def _tune_topbar(window: Any) -> None:
    from PySide6.QtWidgets import QLabel, QSizePolicy

    status = window.findChild(QLabel, "steamStatus")
    if status is not None:
        # Steam 路径可能很长，压扁时可以省略，但不能把右侧按钮顶出去
        status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        status.setMinimumWidth(0)
    brand = window.findChild(QLabel, "brand")
    if brand is not None:
        # 窗口很窄时让出「PATCH LIBRARY」这行字，保住 Steam 徽标与右侧按钮
        brand.setVisible(window.width() >= 940)


# ------------------------------------------------------------- 动态重排
def relayout(window: Any, profile: Any = None) -> dict[str, Any]:
    """按窗口当前尺寸重算头图、日志高度、内容边距与顶栏显隐。

    每次 resize 都可调用；只改几何，不碰业务状态。
    """
    info: dict[str, Any] = {}
    try:
        from PySide6.QtWidgets import QLabel
    except ImportError:
        return info

    win_w = window.width()
    win_h = window.height()
    sidebar = _sidebar(window)
    side_w = sidebar.width() if sidebar is not None else SIDEBAR_ROOMY

    # ---- 内容边距 ----
    tight = win_w < 1180 or win_h < 720
    left, top, right, bottom = MARGIN_TIGHT if tight else MARGIN_ROOMY
    pane = getattr(window, "detail_pane", None)
    detail_layout = getattr(window, "detail_layout", None)
    if detail_layout is not None:
        current = detail_layout.contentsMargins()
        if (current.left(), current.top(), current.right(), current.bottom()) != (left, top, right, bottom):
            detail_layout.setContentsMargins(left, top, right, bottom)
    info["margins"] = f"{left}/{top}"

    # ---- 头图：不超过详情视口，等比缩放 ----
    viewport = pane.parentWidget() if pane is not None else None
    avail = viewport.width() if viewport is not None else 0
    if avail <= 0:
        avail = win_w - side_w
    content_w = max(200, avail - left - right)
    header = getattr(window, "header_label", None)
    if header is not None:
        target_w = _clamp(min(HEADER_W, content_w - 4), 260, HEADER_W)
        target_h = max(120, round(target_w * HEADER_H / HEADER_W))
        if (header.width(), header.height()) != (target_w, target_h):
            try:
                header.resize_to(target_w, target_h)
            except AttributeError:      # 老控件没有 resize_to
                header.setFixedSize(target_w, target_h)
        info["header"] = f"{target_w}x{target_h}"

    # ---- 日志区：高度由 QSS（按屏幕高度）锁定，这里只记录实际值 ----
    # QSS 的 min-height/max-height 会覆盖 setFixedHeight，在代码里设高度没有意义
    log_view = getattr(window, "log_view", None)
    if log_view is not None:
        info["log_height"] = log_view.height()

    # ---- 顶栏 ----
    _tune_topbar(window)
    return info


def apply_linux_layout(window: Any, profile: Any = None) -> dict[str, Any]:
    """构造完成后调用一次：定侧栏宽度与两行标题，再按当前尺寸重排内部几何。"""
    applied: dict[str, Any] = {}
    try:
        from PySide6.QtWidgets import QSplitter
    except ImportError:
        applied["error"] = "PySide6 不可用，跳过布局适配"
        return applied

    sidebar = _sidebar(window)
    splitter = window.findChild(QSplitter)

    # 侧栏宽度：不超过屏宽的 27%，且落在 [280, 340]
    screen_w = getattr(profile, "width", 0) or window.width()
    side_w = _clamp(int(screen_w * 0.27), SIDEBAR_MIN, SIDEBAR_MAX)
    if sidebar is not None:
        sidebar.setMinimumWidth(SIDEBAR_MIN)
        sidebar.setMaximumWidth(SIDEBAR_MAX + 120)   # 允许用户手动拉宽
    applied["sidebar_width"] = side_w

    _tune_count_label(window)
    applied["lang_switch"] = _tune_lang_switch(window, profile)
    split = _split_title_row(window, sidebar)
    applied["title_rows"] = 2 if split else 1

    if splitter is not None and splitter.count() >= 2:
        total = max(side_w + 200, window.width())
        splitter.setSizes([side_w, total - side_w])
        applied["splitter"] = f"[{side_w}, {total - side_w}]"

    applied.update(relayout(window, profile))
    return applied
