"""更新提示与下载进度对话框（Steam 深色风格）。"""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..updater import ReleaseInfo
from .theme import ACCENT, ACCENT_DEEP, BASE, BASE_DARK, BORDER, TEXT, TEXT_BRIGHT, TEXT_MUTED

QSS = f"""
QDialog {{ background-color: {BASE}; }}
QWidget#updateBanner {{ background-color: {BASE_DARK}; border-bottom: 1px solid #0e1218; }}
QLabel#updateTitle {{ color: #ffffff; font-size: 18px; font-weight: 600; }}
QLabel#updateSub {{ color: {TEXT_MUTED}; font-size: 11px; }}
QLabel#updateNew {{ color: {ACCENT}; font-size: 13px; font-weight: 600; }}
QLabel#updateSection {{ color: #8f98a0; font-size: 10px; font-weight: 600; letter-spacing: 1px; }}
QLabel#updateMeta {{ color: {TEXT_MUTED}; font-size: 11px; }}
QTextEdit#updateNotes {{
    background-color: #101822; border: 1px solid {BORDER}; border-radius: 3px;
    color: {TEXT}; font-size: 12px; padding: 8px;
}}
QPushButton#updatePrimary {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #8bc53f, stop:1 #5c911c);
    color: #ffffff; font-size: 12px; font-weight: 600;
    border: none; border-radius: 3px; padding: 9px 22px;
}}
QPushButton#updatePrimary:hover {{
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #a4d95b, stop:1 #6ba323);
}}
QPushButton#updateSecondary {{
    background-color: #1b3a55; color: {ACCENT}; border: 1px solid #2f6189;
    border-radius: 3px; padding: 8px 16px; font-size: 12px;
}}
QPushButton#updateSecondary:hover {{ background-color: #26547c; color: #ffffff; }}
QPushButton#updateGhost {{
    background-color: transparent; color: {TEXT_MUTED}; border: none;
    padding: 9px 10px; font-size: 11px;
}}
QPushButton#updateGhost:hover {{ color: {TEXT_BRIGHT}; }}
QProgressBar#updateProgress {{
    background-color: #101822; border: 1px solid {BORDER}; border-radius: 3px;
    height: 18px; text-align: center; color: {TEXT_BRIGHT}; font-size: 10px;
}}
QProgressBar#updateProgress::chunk {{ background-color: {ACCENT_DEEP}; border-radius: 2px; }}
"""

MAX_NOTES = 4000


def human_size(num: int) -> str:
    if num <= 0:
        return "未知"
    mb = num / 1048576
    return f"{mb:.1f} MB" if mb >= 1 else f"{num / 1024:.0f} KB"


class UpdateDialog(QDialog):
    """发现新版本时的提示框：更新说明 + 立即更新 / 跳过此版本 / 稍后。"""

    def __init__(self, info: ReleaseInfo, parent=None):
        super().__init__(parent)
        self.info = info
        self.choice = "later"          # update / later / skip
        self.setWindowTitle("发现新版本")
        self.setStyleSheet(QSS)
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        banner = QWidget(self)
        banner.setObjectName("updateBanner")
        b_layout = QVBoxLayout(banner)
        b_layout.setContentsMargins(22, 18, 22, 16)
        b_layout.setSpacing(4)
        title = QLabel("发现新版本", banner)
        title.setObjectName("updateTitle")
        b_layout.addWidget(title)
        new_line = QLabel(f"v{info.version}　（当前版本 v{__version__}）", banner)
        new_line.setObjectName("updateNew")
        b_layout.addWidget(new_line)
        layout.addWidget(banner)

        body = QVBoxLayout()
        body.setContentsMargins(22, 16, 22, 12)
        body.setSpacing(8)

        meta_bits = []
        if info.published_at:
            meta_bits.append(f"发布于 {info.published_at[:10]}")
        if info.is_config_only:
            meta_bits.append("仅配置包（只更新配置库，不需要重启）")
        if info.asset_size:
            meta_bits.append(f"{'配置包' if info.is_config_only else '安装包'} "
                             f"{human_size(info.asset_size)}")
        if not info.has_asset:
            meta_bits.append("该版本暂无可自动下载的安装包")
        if info.asset_sha256:
            meta_bits.append("含 SHA256 校验")
        if meta_bits:
            meta = QLabel("　·　".join(meta_bits), self)
            meta.setObjectName("updateMeta")
            body.addWidget(meta)

        section = QLabel("更新说明", self)
        section.setObjectName("updateSection")
        body.addWidget(section)

        notes = QTextEdit(self)
        notes.setObjectName("updateNotes")
        notes.setReadOnly(True)
        notes.setMinimumHeight(170)
        text = (info.notes or "").strip() or "作者没有填写更新说明，点「打开发布页」可查看详情。"
        if len(text) > MAX_NOTES:
            text = text[:MAX_NOTES].rstrip() + "\n…（说明过长，已截断）"
        notes.setPlainText(text)
        body.addWidget(notes, 1)

        hint = QLabel(
            ("这是一个仅配置包：下载后会直接覆盖配置库并刷新游戏列表，"
             "不替换程序本体、也不需要重启；你自己添加或导入的配置不会被删除。")
            if info.is_config_only else
            ("更新时会自动下载安装包、校验体积与 SHA256，然后替换当前程序并自动重启。"
             "配置文件与下载目录不受影响。"),
            self,
        )
        hint.setObjectName("updateMeta")
        hint.setWordWrap(True)
        body.addWidget(hint)
        layout.addLayout(body, 1)

        row = QHBoxLayout()
        row.setContentsMargins(22, 0, 22, 16)
        row.setSpacing(8)
        self.btn_page = QPushButton("打开发布页", self)
        self.btn_page.setObjectName("updateSecondary")
        self.btn_page.clicked.connect(self._open_page)
        row.addWidget(self.btn_page)
        row.addStretch(1)
        self.btn_skip = QPushButton("跳过此版本", self)
        self.btn_skip.setObjectName("updateGhost")
        self.btn_skip.clicked.connect(self._skip)
        row.addWidget(self.btn_skip)
        self.btn_later = QPushButton("稍后提醒", self)
        self.btn_later.setObjectName("updateSecondary")
        self.btn_later.clicked.connect(self.reject)
        row.addWidget(self.btn_later)
        self.btn_update = QPushButton("立即更新", self)
        self.btn_update.setObjectName("updatePrimary")
        self.btn_update.setDefault(True)
        self.btn_update.clicked.connect(self._accept)
        row.addWidget(self.btn_update)
        layout.addLayout(row)

        if not info.has_asset:
            # 没有本平台的安装包就只能去发布页手动下载
            self.btn_update.setEnabled(False)
            self.btn_update.setToolTip("该版本没有适用于本平台的安装包")

    def _open_page(self) -> None:
        QDesktopServices.openUrl(QUrl(
            self.info.page_url or "https://gitlab.com/wknet1988/steampatchlibrary/-/releases"
        ))

    def _skip(self) -> None:
        self.choice = "skip"
        self.accept()

    def _accept(self) -> None:
        self.choice = "update"
        self.accept()


class UpdateProgressDialog(QDialog):
    """下载 / 校验阶段的进度框，支持取消。"""

    def __init__(self, info: ReleaseInfo, parent=None):
        super().__init__(parent)
        self.cancelled = False
        self.setWindowTitle("正在更新")
        self.setStyleSheet(QSS)
        self.setMinimumWidth(440)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)

        kind = "配置包" if info.is_config_only else "安装包"
        title = QLabel(f"正在下载 v{info.version} {kind}", self)
        title.setObjectName("updateTitle")
        layout.addWidget(title)

        self.status = QLabel("准备下载 …", self)
        self.status.setObjectName("updateMeta")
        layout.addWidget(self.status)

        self.bar = QProgressBar(self)
        self.bar.setObjectName("updateProgress")
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        # 百分比写在下面的状态行里：条内的白字压在亮色 chunk 上不好认
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.setObjectName("updateSecondary")
        self.btn_cancel.clicked.connect(self._cancel)
        row.addWidget(self.btn_cancel)
        layout.addLayout(row)

    def set_progress(self, done: int, total: int) -> None:
        if total > 0:
            percent = min(100, int(done * 100 / total))
            self.bar.setRange(0, 100)
            self.bar.setValue(percent)
            self.status.setText(
                f"已下载 {human_size(done)} / {human_size(total)}（{percent}%）"
            )
        else:
            self.bar.setRange(0, 0)
            self.status.setText(f"已下载 {human_size(done)}")

    def set_message(self, text: str) -> None:
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.status.setText(text)

    def _cancel(self) -> None:
        self.cancelled = True
        self.btn_cancel.setEnabled(False)
        self.status.setText("正在取消 …")
