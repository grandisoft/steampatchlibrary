"""Steam 客户端风格配色与 QSS。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPixmap

# Steam 经典深色配色
TOPBAR = "#171a21"
BASE = "#1b2838"
BASE_DARK = "#16202d"
CARD = "#2a475e"
CARD_HOVER = "#324a63"
CARD_SELECTED = "#3d5a75"
BORDER = "#3d566f"
TEXT = "#c7d5e0"
TEXT_BRIGHT = "#ffffff"
TEXT_MUTED = "#8f98a0"
ACCENT = "#66c0f4"
ACCENT_DEEP = "#1a9fff"
GREEN = "#75b022"
GREEN_DARK = "#588a1b"
RED = "#d3423b"
GOLD = "#e5b84b"

QSS = f"""
* {{
    font-family: "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
    font-size: 12px;
    color: {TEXT};
}}
QMainWindow, QDialog, QWidget#root {{
    background-color: {BASE};
}}
QWidget {{
    background-color: transparent;
}}

/* ---------- 顶部栏 ---------- */
QWidget#topbar {{ background-color: {TOPBAR}; border-bottom: 1px solid #0e1218; }}
QLabel#brand {{ color: {TEXT_BRIGHT}; font-size: 17px; font-weight: 700; letter-spacing: 2px; }}
QLabel#steamLogo {{ padding: 0; margin: 0 4px 0 0; }}
QLabel#steamStatus {{ color: {TEXT_MUTED}; font-size: 11px; }}

/* 简繁小开关：50x22 的胶囊，两段等分，选中段填深蓝 */
QFrame#langSwitch {{
    background-color: #101822; border: 1px solid #2a3d50; border-radius: 11px;
}}
QPushButton#langHans, QPushButton#langHant {{
    background: transparent; color: {TEXT_MUTED}; border: none;
    border-radius: 9px; padding: 0; min-width: 0; max-width: 24px;
    font-size: 10px; font-weight: 600;
}}
QPushButton#langHans:hover, QPushButton#langHant:hover {{ color: {TEXT_BRIGHT}; }}
QPushButton#langHans:checked, QPushButton#langHant:checked {{
    background-color: #2a475e; color: {TEXT_BRIGHT};
}}
QPushButton#topButton {{
    background-color: #2a475e; color: {TEXT}; border: none;
    border-radius: 3px; padding: 6px 14px;
}}
QPushButton#topButton:hover {{ background-color: #3b6383; color: white; }}
QPushButton#topButton:pressed {{ background-color: #1f3a52; }}
/* 设置左侧的「+」：粘贴分享字符串导入配置，纯白加号 */
QPushButton#topAddButton {{
    background-color: #2a475e; color: #ffffff; border: none;
    border-radius: 3px; padding: 0; font-size: 17px; font-weight: 700;
    min-width: 30px; max-width: 30px; min-height: 28px; max-height: 28px;
}}
QPushButton#topAddButton:hover {{ background-color: #3b6383; }}
QPushButton#topAddButton:pressed {{ background-color: #1f3a52; }}

/* ---------- 左侧列表 ---------- */
QWidget#sidebar {{ background-color: {BASE_DARK}; border-right: 1px solid #0e1218; }}
QLabel#sectionTitle {{ color: {TEXT_MUTED}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
/* 游戏库标题旁的小刷新按钮：纯图标、透明底，hover 才浮出底色 */
QPushButton#libraryRefresh {{
    background: transparent; border: none; border-radius: 4px; padding: 0;
}}
QPushButton#libraryRefresh:hover {{ background-color: #233c53; }}
QPushButton#libraryRefresh:pressed {{ background-color: #2f5170; }}
QPushButton#libraryRefresh:disabled {{ background: transparent; }}
/* 每个游戏条目最右侧的纯白 📤 分享按钮，透明底不抢行内容 */
QPushButton#gameShare {{
    background: transparent; border: none; border-radius: 4px; padding: 0;
    min-width: 24px; max-width: 24px; min-height: 24px; max-height: 24px;
}}
QPushButton#gameShare:hover {{ background-color: #3b6383; }}
QPushButton#gameShare:pressed {{ background-color: #2f5170; }}
QLineEdit#searchBox {{
    background-color: #101822; border: 1px solid #26394d; border-radius: 3px;
    padding: 7px 10px; color: {TEXT}; selection-background-color: {ACCENT_DEEP};
}}
QLineEdit#searchBox:focus {{ border-color: {ACCENT_DEEP}; }}
QScrollArea#gameScroll {{ border: none; background: transparent; }}
QScrollArea#gameScroll > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: #101822; width: 9px; margin: 0; border: none; }}
QScrollBar::handle:vertical {{ background: #3a5670; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #4d7292; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ height: 0; }}

/* ---------- 内容模式开关（绿=一般向 / 黄=全部 / 红=R18 Only） ---------- */
QFrame#modeSwitch {{ background-color: #101822; border: 1px solid #2a3d50; border-radius: 12px; }}
QPushButton#modeAll, QPushButton#modeEvery, QPushButton#modeR18 {{
    background: transparent; color: {TEXT_MUTED}; border: none; border-radius: 10px;
    padding: 2px 6px; font-size: 10px; font-weight: 600; min-width: 0;
}}
QPushButton#modeAll {{ color: #8fb562; }}
QPushButton#modeEvery {{ color: {GOLD}; }}
QPushButton#modeR18 {{ color: #d98780; }}
QPushButton#modeAll:hover, QPushButton#modeEvery:hover, QPushButton#modeR18:hover {{
    color: {TEXT_BRIGHT};
}}
QPushButton#modeAll:checked {{ background-color: #75b022; color: #ffffff; }}
QPushButton#modeEvery:checked {{ background-color: #d9a11b; color: #1b2838; }}
QPushButton#modeR18:checked {{ background-color: #d3423b; color: #ffffff; }}

/* ---------- 游戏条目 ---------- */
QWidget#gameItem {{ background-color: transparent; border-bottom: 1px solid #22303f; }}
QWidget#gameItem:hover {{ background-color: #233c53; }}
QWidget#gameItem[selected="true"] {{ background-color: {CARD_SELECTED}; border-left: 3px solid {ACCENT}; }}
QLabel#gameName {{ color: {TEXT_BRIGHT}; font-size: 13px; font-weight: 600; }}
QLabel#gameMeta {{ color: {TEXT_MUTED}; font-size: 11px; }}
QLabel#gameBadge {{
    background-color: #1c3b55; color: {ACCENT}; border-radius: 2px;
    padding: 1px 5px; font-size: 10px;
}}

/* ---------- 右侧详情 ---------- */
QWidget#detailPane {{ background-color: {BASE}; }}
QWidget#headerFrame {{ background-color: #101822; border: 1px solid #2a3d50; }}
QLabel#detailTitle {{ color: {TEXT_BRIGHT}; font-size: 26px; font-weight: 600; }}
QLabel#detailSub {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#detailPath {{ color: #9fb6c9; font-size: 11px; }}
QLabel#pathOk {{ color: #8dc153; font-size: 11px; }}
QLabel#pathBad {{ color: #e07b6f; font-size: 11px; }}
QLabel#groupTitle {{ color: {TEXT_BRIGHT}; font-size: 13px; font-weight: 600; }}
QLabel#patchName {{ color: {TEXT_BRIGHT}; font-size: 13px; font-weight: 600; }}
QLabel#patchDesc {{ color: {TEXT_MUTED}; font-size: 11px; }}
QLabel#patchTag {{ font-size: 10px; padding: 2px 7px; border-radius: 2px; }}
QLabel#patchState {{ font-size: 11px; color: {TEXT_MUTED}; }}
QFrame#patchCard {{ background-color: {CARD}; border: 1px solid #3a546d; border-radius: 4px; }}
QFrame#patchCard:hover {{ background-color: #30506b; }}
QFrame#divider {{ background-color: #2a3d50; max-height: 1px; }}

/* ---------- 按钮 ---------- */
QPushButton#installButton {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #8bc53f, stop:1 #5c911c);
    color: #ffffff; font-size: 13px; font-weight: 600;
    border: none; border-radius: 3px; padding: 11px 22px;
}}
QPushButton#installButton:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #a4d95b, stop:1 #6ba323);
}}
QPushButton#installButton:pressed {{ background-color: #4c7a17; }}
QPushButton#installButton:disabled {{ background-color: #3a4a57; color: #77848d; }}
QPushButton#secondaryButton {{
    background-color: #2a475e; color: {TEXT_BRIGHT};
    border: 1px solid #3f6585; border-radius: 3px; padding: 8px 16px;
}}
QPushButton#secondaryButton:hover {{ background-color: #3b6383; }}
QPushButton#secondaryButton:disabled {{ background-color: #243543; color: #66727b; }}
QPushButton#smallButton {{
    background-color: #1b3a55; color: {ACCENT}; border: 1px solid #2f6189;
    border-radius: 2px; padding: 5px 12px; font-size: 11px;
}}
QPushButton#smallButton:hover {{ background-color: #26547c; color: white; }}
QPushButton#smallButton:disabled {{ color: #5d6b76; border-color: #33485a; }}
/* 详情操作行里的纯白 📤 分享按钮（与「安装全部补丁」等高） */
QPushButton#shareButton {{
    background-color: #2a475e; border: 1px solid #3f6585; border-radius: 3px;
    padding: 0; min-width: 40px; max-width: 40px;
    min-height: 40px; max-height: 40px;
}}
QPushButton#shareButton:hover {{ background-color: #3b6383; }}
QPushButton#shareButton:pressed {{ background-color: #1f3a52; }}
QPushButton#shareButton:disabled {{ background-color: #243543; border-color: #33485a; }}

/* ---------- 进度 / 日志 ---------- */
QProgressBar#mainProgress {{
    background-color: #101822; border: 1px solid #2a3d50; border-radius: 3px;
    height: 16px; text-align: center; color: {TEXT_BRIGHT}; font-size: 10px;
}}
QProgressBar#mainProgress::chunk {{ background-color: {ACCENT_DEEP}; border-radius: 2px; }}
QTextEdit#logView {{
    background-color: #101822; border: 1px solid #26394d; border-radius: 3px;
    color: #9fb6c9; font-family: "Cascadia Mono", "Consolas", monospace; font-size: 11px;
}}
QCheckBox {{ color: {TEXT_MUTED}; spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid #4a6a86; border-radius: 2px; background: #101822; }}
QCheckBox::indicator:checked {{ background-color: {ACCENT_DEEP}; border-color: {ACCENT_DEEP}; }}
QToolTip {{ background-color: #2a475e; color: white; border: 1px solid #66c0f4; padding: 4px; }}
"""


def placeholder_background(width: int, height: int) -> QPixmap:
    """占位图底版：深色渐变 + 斜向纹理，不含任何文字 / 图标。

    头图占位与列表缩略占位共用这一层，保证两处底色完全一致。
    """
    pix = QPixmap(width, height)
    pix.fill(QColor(BASE_DARK))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    gradient = QLinearGradient(0, 0, width, height)
    gradient.setColorAt(0, QColor("#1b3a55"))
    gradient.setColorAt(1, QColor("#101a25"))
    painter.fillRect(pix.rect(), gradient)
    painter.setPen(QColor("#2c4a63"))
    for i in range(0, width + height, 28):
        painter.drawLine(i, 0, i - height, height)
    painter.end()
    return pix


def placeholder_header(appid: str, name: str, width: int = 460, height: int = 215) -> QPixmap:
    """联网失败时画一张 Steam 风格的占位头图（文字版，用于右侧大头图）。"""
    pix = placeholder_background(width, height)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)

    painter.setPen(QColor(TEXT_BRIGHT))
    font = QFont("Segoe UI", 15, QFont.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect().adjusted(24, 0, -24, -34), Qt.AlignLeft | Qt.AlignBottom, name or "Steam")
    painter.setPen(QColor(TEXT_MUTED))
    painter.setFont(QFont("Segoe UI", 9))
    painter.drawText(pix.rect().adjusted(24, 0, -24, -14), Qt.AlignLeft | Qt.AlignBottom, f"APPID {appid}")
    painter.end()
    return pix


def fitted_pixmap(source: QPixmap, width: int, height: int) -> QPixmap:
    """等比裁剪填充，头图不变形。"""
    if source.isNull():
        return source
    scaled = source.scaled(width, height, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = max(0, (scaled.width() - width) // 2)
    y = max(0, (scaled.height() - height) // 2)
    return scaled.copy(x, y, width, height)
