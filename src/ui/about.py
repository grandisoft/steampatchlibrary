"""关于对话框：版本号、版权信息，以及 Gamediso 的宣传位。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from .sponsor import SponsorDialog

# SteamPatchLibrary 项目自身地址：2026-11 起主仓库在 GitLab。
# GitHub 账号停用期间 github.com/wknet1988 旧址一律 404，关于页里的推荐位
# 也统一指向这里，不再保留指向 GitHub 的死链。
PROJECT_URL = "https://gitlab.com/wknet1988/steampatchlibrary"

# 与主题保持一致的 Steam 风格样式
ABOUT_QSS = """
QDialog { background-color: #1b2838; }
QWidget#aboutBanner { background-color: #16202d; border-bottom: 1px solid #0e1218; }
QLabel#aboutTitle { color: #ffffff; font-size: 19px; font-weight: 600; letter-spacing: 1px; }
QLabel#aboutVersion { color: #66c0f4; font-size: 12px; }
QLabel#aboutSection { color: #8f98a0; font-size: 10px; font-weight: 600; letter-spacing: 1px; }
QLabel#aboutText { color: #c7d5e0; font-size: 12px; }
QFrame#adCard {
    background-color: #2a475e; border: 1px solid #3f6585; border-radius: 4px;
}
QLabel#adTitle { color: #ffffff; font-size: 13px; font-weight: 600; }
QLabel#adText { color: #c7d5e0; font-size: 11px; }
QLabel#adLink { color: #66c0f4; font-size: 11px; }
QLabel#adLink:hover { color: #8fd0f7; }
QLabel#copyright { color: #8f98a0; font-size: 11px; }
QPushButton#aboutClose {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #8bc53f, stop:1 #5c911c);
    color: #ffffff; font-size: 12px; font-weight: 600;
    border: none; border-radius: 3px; padding: 9px 26px;
}
QPushButton#aboutClose:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #a4d95b, stop:1 #6ba323);
}
QPushButton#aboutVisit {
    background-color: #1b3a55; color: #66c0f4; border: 1px solid #2f6189;
    border-radius: 3px; padding: 8px 18px; font-size: 12px;
}
QPushButton#aboutVisit:hover { background-color: #26547c; color: #ffffff; }
QPushButton#aboutSponsor {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffd45e, stop:1 #e0a319);
    color: #2c1a0c; font-size: 12px; font-weight: 600;
    border: none; border-radius: 3px; padding: 9px 22px;
}
QPushButton#aboutSponsor:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffe189, stop:1 #f0b429);
}
"""


def _icon_path() -> Path | None:
    candidates: list[Path] = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "assets" / "icon.png")
    candidates.append(Path(__file__).resolve().parents[2] / "assets" / "icon.png")
    for path in candidates:
        if path.exists():
            return path
    return None


class AboutDialog(QDialog):
    """展示版本、版权与 Gamediso 宣传位的对话框。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于 SteamPatchLibrary")
        self.setFixedSize(480, 420)
        # 去掉 Windows 默认的「?」帮助按钮
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setStyleSheet(ABOUT_QSS)
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 顶部横幅：图标 + 标题 + 版本 ----
        banner = QWidget(self)
        banner.setObjectName("aboutBanner")
        banner.setFixedHeight(96)
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(24, 0, 24, 0)
        bl.setSpacing(16)

        icon = _icon_path()
        if icon:
            pix = QLabel(banner)
            pix.setPixmap(
                QPixmap(str(icon)).scaled(
                    56, 56, Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
            )
            pix.setFixedSize(56, 56)
            bl.addWidget(pix)

        titles = QVBoxLayout()
        titles.setSpacing(4)
        title = QLabel("SteamPatchLibrary", banner)
        title.setObjectName("aboutTitle")
        titles.addWidget(title)
        ver = QLabel(f"版本 v{__version__}", banner)
        ver.setObjectName("aboutVersion")
        titles.addWidget(ver)
        bl.addLayout(titles)
        bl.addStretch(1)
        root.addWidget(banner)

        # ---- 正文区域 ----
        body = QVBoxLayout()
        body.setContentsMargins(24, 18, 24, 18)
        body.setSpacing(14)
        root.addLayout(body)

        intro = QLabel(
            "自动下载并安装 Steam 游戏补丁的桌面管理器：\n"
            "按 APPID 读取独立配置，支持压缩包直装与安装包引导两种补丁形式。",
            self,
        )
        intro.setObjectName("aboutText")
        intro.setWordWrap(True)
        body.addWidget(intro)

        # ---- 项目地址 ----
        proj = QVBoxLayout()
        proj.setSpacing(5)
        proj_label = QLabel("项目地址", self)
        proj_label.setObjectName("aboutSection")
        proj.addWidget(proj_label)
        proj_link = QLabel(f'<a href="{PROJECT_URL}">{PROJECT_URL}</a>', self)
        proj_link.setObjectName("adLink")
        proj_link.setOpenExternalLinks(True)
        proj.addWidget(proj_link)
        body.addLayout(proj)

        # ---- Gamediso 宣传位（GitHub 旧址停用，入口统一指向 GitLab 主仓库）----
        ad = QFrame(self)
        ad.setObjectName("adCard")
        ad_layout = QVBoxLayout(ad)
        ad_layout.setContentsMargins(16, 13, 16, 13)
        ad_layout.setSpacing(7)

        ad_title = QLabel("顺手推荐 · Gamediso", ad)
        ad_title.setObjectName("adTitle")
        ad_layout.addWidget(ad_title)

        ad_text = QLabel(
            "多平台游戏聚合管理器 —— 把不同平台的游戏集中收纳、统一检索，"
            "一处管理你所有的游戏库。\n"
            "GitHub 旧址已停用，入口现指向本项目 GitLab 主页。",
            ad,
        )
        ad_text.setObjectName("adText")
        ad_text.setWordWrap(True)
        ad_layout.addWidget(ad_text)

        ad_link = QLabel(f'<a href="{PROJECT_URL}">{PROJECT_URL}</a>', ad)
        ad_link.setObjectName("adLink")
        ad_link.setOpenExternalLinks(True)
        ad_layout.addWidget(ad_link)

        visit = QPushButton("访问 GitLab 仓库", ad)
        visit.setObjectName("aboutVisit")
        visit.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(PROJECT_URL)))
        ad_layout.addWidget(visit, 0, Qt.AlignLeft)
        body.addWidget(ad)

        body.addStretch(1)

        # ---- 版权 + 赞助 + 关闭 ----
        foot = QHBoxLayout()
        foot.setContentsMargins(24, 0, 24, 0)
        foot.setSpacing(8)
        copyright_ = QLabel(f"© {datetime.now().year} Grandisoft", self)
        copyright_.setObjectName("copyright")
        foot.addWidget(copyright_)
        foot.addStretch(1)
        sponsor = QPushButton("赞助", self)
        sponsor.setObjectName("aboutSponsor")
        sponsor.setCursor(Qt.PointingHandCursor)
        sponsor.setToolTip("支持后续开发与维护")
        sponsor.clicked.connect(self._open_sponsor)
        foot.addWidget(sponsor)
        close = QPushButton("关闭", self)
        close.setObjectName("aboutClose")
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        body.addLayout(foot)

    def _open_sponsor(self) -> None:
        """以本对话框为父窗口打开赞助页，保持模态层级。"""
        SponsorDialog(self).exec()
