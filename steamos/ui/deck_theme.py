"""SteamOS / Linux 界面差异：字体回退 + 触控 / 分辨率 / 桌面环境画像适配。

共享的 ``src/ui/theme.py`` 一份都不改；这里在进程内替换它的 QSS 字体栈，
再按顺序追加两段 QSS：

  * ``DECK_QSS``   —— Linux/掌机通用基线（触控点击目标、焦点框、滚动条）
  * ``profile_qss`` —— 由 ``steamos/ui/linux_profile.py`` 检测的 Linux 体系内画像
                        （游戏模式 / 桌面模式、KDE / GNOME、Wayland / X11、
                        Flatpak / AppImage、1280×800 / 1080p）动态生成的覆盖规则

结构不变：``SteamDeckWindow`` 仍继承共享主窗口，这里只提供 QSS 字符串。
本文件不 import Qt，构建链自检（无 PySide6）也能直接加载。
"""
from __future__ import annotations

from typing import Any

from steamos.platform_utils import css_font_stack

WIN_FONT_STACK = '"Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif'

DECK_QSS = """
/* ---- Steam Deck / SteamOS：触控与 1280x800 通用基线 ---- */
/* 只作用于主窗口内容区（objectName=root）：QDialog 虽然是主窗口的子对象，
   但不在 root 下面。若写成裸 QPushButton，样式表级联会把对话框里的按钮
   一起撑到 36~42px，Deck 实测设置对话框被撑到 841px 高（屏幕才 800px）。*/
QWidget#root QPushButton {
    min-height: 36px;
    padding: 7px 14px;
}
/* 游戏库计数（「342 / 680 款」）比标题长得多，去掉字距免得把标题行撑爆 */
QLabel#libraryCount {
    color: #8f9aa5;
    font-size: 11px;
    font-weight: 600;
}
QPushButton:focus, QComboBox:focus, QCheckBox:focus, QLineEdit:focus {
    border: 2px solid #66c0f4;
    outline: none;
}
QWidget#root QComboBox { min-height: 34px; padding: 6px 12px; }
QWidget#root QLineEdit, QWidget#root QTextEdit, QWidget#root QPlainTextEdit {
    min-height: 34px;
}
QScrollBar:vertical { width: 16px; background: #16202d; margin: 0; }
QScrollBar::handle:vertical { background: #3d566f; min-height: 36px; border-radius: 8px; }
QScrollBar::handle:vertical:hover { background: #66c0f4; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { height: 16px; background: #16202d; }
QScrollBar::handle:horizontal { background: #3d566f; min-width: 36px; border-radius: 8px; }
QSplitter::handle { width: 8px; height: 8px; }
QToolTip { font-size: 13px; padding: 6px; }
"""

# 小开关例外必须放在整条样式链的**最后**：画像规则里的
# `QWidget#root QPushButton` 与下面这些选择器优先级相同，后声明者会覆盖前者。
# 两个胶囊都是固定高度容器，通用按钮的 36~42px min-height 会把内容顶出容器
# （Deck 实测：简/繁按钮 42px 高，外框只有 22px，上下各溢出 10px）。
SMALL_SWITCH_QSS = """
/* ---- 固定高度小开关：不吃通用按钮规则 ---- */
QFrame#modeSwitch QPushButton {
    min-height: 20px; max-height: 26px; padding: 2px 6px;
}
QFrame#langSwitch {
    border-radius: 13px;
}
QFrame#langSwitch QPushButton {
    min-height: 18px; min-width: 0; max-width: 34px;
    padding: 0 3px; font-size: 12px;
}
"""

_applied = False


def apply_theme() -> None:
    """幂等：替换共享 QSS 的字体栈，并让主窗口追加 Linux QSS。"""
    global _applied
    if _applied:
        return
    from src.ui import theme
    theme.QSS = theme.QSS.replace(WIN_FONT_STACK, css_font_stack())
    _applied = True


def profile_qss(profile: Any) -> str:
    """按 Linux 画像生成覆盖规则（后追加，Qt QSS 后者优先）。

    不写 Windows 分支：这里只区分 Linux 体系内部的会话、桌面、屏幕形态。
    """
    touch_first = bool(getattr(profile, "touch_first", False))
    compact = bool(getattr(profile, "compact", False))
    if touch_first:
        btn_h, combo_h, sb, handle, tooltip = 42, 40, 22, 44, 15
        focus = 3
        pad = 9
    elif compact:
        btn_h, combo_h, sb, handle, tooltip = 36, 34, 18, 36, 13
        focus = 2
        pad = 7
    else:
        btn_h, combo_h, sb, handle, tooltip = 36, 34, 16, 36, 13
        focus = 2
        pad = 7

    # 日志区高度：按屏幕高度取一段，夹在 84~150，避免在小屏把补丁列表挤没
    log_h = max(84, min(150, int(getattr(profile, "height", 800) * 0.16)))

    label = getattr(profile, "label", lambda: "Linux")()
    rules = [
        f"/* ---- Linux 体系内画像适配：{label} ---- */",
        f"QWidget#root QPushButton {{ min-height: {btn_h}px; padding: {pad}px 14px; }}",
        f"QWidget#root QComboBox {{ min-height: {combo_h}px; padding: 6px 12px; }}",
        (f"QWidget#root QLineEdit, QWidget#root QTextEdit, "
         f"QWidget#root QPlainTextEdit {{ min-height: {combo_h}px; }}"),
        f"QScrollBar:vertical {{ width: {sb}px; }}",
        f"QScrollBar:horizontal {{ height: {sb}px; }}",
        f"QScrollBar::handle:vertical {{ min-height: {handle}px; }}",
        f"QScrollBar::handle:horizontal {{ min-width: {handle}px; }}",
        f"QToolTip {{ font-size: {tooltip}px; padding: 6px; }}",
        "QPushButton:focus, QComboBox:focus, QCheckBox:focus, QLineEdit:focus {",
        f"    border: {focus}px solid #66c0f4;",
        "    outline: none;",
        "}",
        # 运行日志的高度必须由 QSS 定：QSS 的 min-height 会覆盖 setFixedHeight，
        # 只靠代码设高度会被布局压到 44px（只剩两行字）
        "QTextEdit#logView {",
        f"    min-height: {log_h}px; max-height: {log_h}px;",
        "}",
    ]

    desktop = getattr(profile, "desktop_env", "unknown")
    session = getattr(profile, "session", "unknown")
    if desktop == "gnome":
        # GNOME / Adwaita 下圆角与菜单间距更宽松，避免深色 QSS 显得拥挤
        rules += [
            "QMenu { padding: 6px; }",
            "QMenu::item { padding: 6px 18px; min-height: 28px; }",
        ]
    elif desktop == "kde":
        rules += ["QMenu::item { padding: 5px 16px; }"]
    if session == "game" or touch_first:
        # 游戏模式 / 触控下把分隔条加宽，手柄鼠标更好拖动
        rules += ["QSplitter::handle { width: 14px; height: 14px; }"]
    return "\n".join(rules) + "\n"


def deck_qss(base: str, profile: Any = None) -> str:
    """给共享窗口的 QSS 追加 Linux 基线、画像规则与小开关例外。

    `SMALL_SWITCH_QSS` 必须排最后，否则画像里的通用按钮规则会重新盖掉例外。
    """
    extra = profile_qss(profile) if profile is not None else ""
    return base + DECK_QSS + extra + SMALL_SWITCH_QSS
