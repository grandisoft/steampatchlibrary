"""配置分享的两个小窗口：展示混淆字符串 / 粘贴并导入。

* :class:`ShareConfigDialog` —— 游戏详情或列表里的「📤」点开后弹出，内容是
  ``config_share.encode_game()`` 生成的一行字符串，提示语固定为
  「可以把这段字符串用于分享。」
* :class:`ImportShareDialog` —— 顶栏「+」点开后弹出，粘贴朋友发来的字符串；
  真正的解码 / 合并由主窗口调用 ``config_share.import_shared()`` 完成，
  对话框本身不碰磁盘，方便离线回归直接构造。

两个窗口共用一套深色 QSS，和赞助窗口一样自带样式，不依赖主窗口的 QSS 继承。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

SHARE_QSS = """
QDialog { background-color: #1b2838; }
QLabel#shareTitle { color: #ffffff; font-size: 17px; font-weight: 600; }
QLabel#shareHint { color: #c7d5e0; font-size: 12px; }
QLabel#shareStatus { color: #8f98a0; font-size: 11px; }
QTextEdit#shareText {
    background-color: #101822; border: 1px solid #2a3d50; border-radius: 3px;
    color: #9fb6c9; font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px; padding: 8px; selection-background-color: #1a9fff;
}
QPushButton#sharePrimary {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #8bc53f, stop:1 #5c911c);
    color: #ffffff; font-size: 12px; font-weight: 600;
    border: none; border-radius: 3px; padding: 8px 22px;
}
QPushButton#sharePrimary:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #a4d95b, stop:1 #6ba323);
}
QPushButton#shareSecondary {
    background-color: #2a475e; color: #ffffff; border: 1px solid #3f6585;
    border-radius: 3px; padding: 8px 18px; font-size: 12px;
}
QPushButton#shareSecondary:hover { background-color: #3b6383; }
"""

SHARE_HINT = "可以把这段字符串用于分享。"
IMPORT_HINT = "把朋友分享的配置字符串粘贴到这里；同一款游戏会自动取补丁并集。"


def _text_box(parent, read_only: bool) -> QTextEdit:
    box = QTextEdit(parent)
    box.setObjectName("shareText")
    box.setReadOnly(read_only)
    # 一行几百字符的 base64 默认不折行，强行按任意字符换行才看得全
    box.setWordWrapMode(QTextOption.WrapAnywhere)
    box.setMinimumHeight(150)
    return box


class ShareConfigDialog(QDialog):
    """展示当前游戏配置的混淆分享字符串，一行「复制」按钮。"""

    def __init__(self, game_name: str, token: str, parent=None):
        super().__init__(parent)
        self.token = token
        self.setWindowTitle("分享配置")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setMinimumSize(520, 280)
        self.resize(580, 300)
        self.setStyleSheet(SHARE_QSS)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        title = QLabel(f"📤  分享配置 · {game_name}", self)
        title.setObjectName("shareTitle")
        layout.addWidget(title)

        hint = QLabel(SHARE_HINT, self)
        hint.setObjectName("shareHint")
        layout.addWidget(hint)

        self.text_box = _text_box(self, read_only=True)
        self.text_box.setPlainText(token)
        layout.addWidget(self.text_box, 1)

        self.status = QLabel("", self)
        self.status.setObjectName("shareStatus")
        layout.addWidget(self.status)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        btn_copy = QPushButton("复制到剪贴板", self)
        btn_copy.setObjectName("sharePrimary")
        btn_copy.setCursor(Qt.PointingHandCursor)
        btn_copy.clicked.connect(self._copy)
        row.addWidget(btn_copy)
        btn_close = QPushButton("关闭", self)
        btn_close.setObjectName("shareSecondary")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        layout.addLayout(row)

        btn_copy.setDefault(True)
        self.text_box.setFocus()
        self.text_box.selectAll()

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.token)
        self.status.setText("已复制到剪贴板，发给朋友后让对方点主界面右上角的「+」导入。")


class ImportShareDialog(QDialog):
    """粘贴分享字符串；点「导入」前只做非空检查，解码交给主窗口。"""

    def __init__(self, parent=None, initial: str = ""):
        super().__init__(parent)
        self.setWindowTitle("导入分享配置")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setMinimumSize(520, 280)
        self.resize(580, 300)
        self.setStyleSheet(SHARE_QSS)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        title = QLabel("导入分享配置", self)
        title.setObjectName("shareTitle")
        layout.addWidget(title)

        hint = QLabel(IMPORT_HINT, self)
        hint.setObjectName("shareHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.text_box = _text_box(self, read_only=False)
        if initial:
            self.text_box.setPlainText(initial)
        layout.addWidget(self.text_box, 1)

        self.status = QLabel("", self)
        self.status.setObjectName("shareStatus")
        layout.addWidget(self.status)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        btn_cancel = QPushButton("取消", self)
        btn_cancel.setObjectName("shareSecondary")
        btn_cancel.clicked.connect(self.reject)
        row.addWidget(btn_cancel)
        btn_import = QPushButton("导入", self)
        btn_import.setObjectName("sharePrimary")
        btn_import.setCursor(Qt.PointingHandCursor)
        btn_import.clicked.connect(self._accept)
        row.addWidget(btn_import)
        layout.addLayout(row)

        btn_import.setDefault(True)
        self.text_box.setFocus()

    def text(self) -> str:
        return self.text_box.toPlainText()

    def set_status(self, message: str) -> None:
        self.status.setText(message)

    def _accept(self) -> None:
        if not self.text().strip():
            self.set_status("请先粘贴以 SPL1. 开头的分享字符串。")
            return
        self.accept()
