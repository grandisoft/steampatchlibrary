"""赞助对话框：支付宝 / 微信收款二维码，外加 PayPal 链接。

二维码图见 ``assets/sponsor/``：原始素材是带蓝色/绿色背景、大标题与「打开支付宝扫一扫」
提示的收款截图，码心还叠了头像（微信那张右下角带绿色对勾）。直接擦除会把中间若干
模块一起涂没，所以改法是先用 zxing 解出码内容，再用 segno 按**同样的内容和纠错等级**
重新排一张纯黑白码（版本 6、41 模块，含 4 模块静区共 49 模块）。内容不变、可扫性更好，
界面上就只剩一枚干净的方块码。
"""
from __future__ import annotations

import sys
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

#: 海外用户可用，直接跳浏览器
PAYPAL_URL = "https://www.paypal.me/wknet1988"

#: 二维码卡片边长（px）。
QR_DISPLAY = 224

#: 卡片里二维码的实际边长。两张码都是 49 模块（41 + 4×2 静区），
#: 取 49 的整数倍 196（每模块正好 4px），最近邻缩放后每个黑块等宽，边缘不会糊。
QR_INNER = 196

SPONSOR_QSS = """
QDialog { background-color: #1b2838; }
QWidget#sponsorBanner { background-color: #16202d; border-bottom: 1px solid #0e1218; }
QLabel#sponsorTitle { color: #ffffff; font-size: 19px; font-weight: 600; letter-spacing: 1px; }
QLabel#sponsorSub { color: #8f98a0; font-size: 11px; }
QLabel#sponsorText { color: #c7d5e0; font-size: 12px; }
QLabel#qrCard { background-color: #ffffff; border-radius: 6px; color: #6b7785; font-size: 12px; }
QLabel#qrName { color: #c7d5e0; font-size: 12px; font-weight: 600; }
QLabel#qrHint { color: #8f98a0; font-size: 11px; }
QLabel#sponsorPaypalTip { color: #8f98a0; font-size: 11px; }
QLabel#sponsorThanks { color: #8f98a0; font-size: 11px; }
QPushButton#sponsorClose {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #8bc53f, stop:1 #5c911c);
    color: #ffffff; font-size: 12px; font-weight: 600;
    border: none; border-radius: 3px; padding: 9px 26px;
}
QPushButton#sponsorClose:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #a4d95b, stop:1 #6ba323);
}
QPushButton#sponsorPaypal {
    background-color: #1b3a55; color: #66c0f4; border: 1px solid #2f6189;
    border-radius: 3px; padding: 7px 16px; font-size: 12px;
}
QPushButton#sponsorPaypal:hover { background-color: #26547c; color: #ffffff; }
"""


def _qr_path(name: str) -> Path | None:
    """按「打包态 _MEIPASS → 源码根」的顺序找二维码图。"""
    candidates: list[Path] = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "assets" / "sponsor" / name)
    candidates.append(Path(__file__).resolve().parents[2] / "assets" / "sponsor" / name)
    for path in candidates:
        if path.is_file():
            return path
    return None


class SponsorDialog(QDialog):
    """展示支付宝 / 微信收款码与 PayPal 入口。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("赞助 SteamPatchLibrary")
        self.setFixedSize(600, 548)
        # 去掉 Windows 默认的「?」帮助按钮
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setStyleSheet(SPONSOR_QSS)
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 顶部横幅 ----
        banner = QWidget(self)
        banner.setObjectName("sponsorBanner")
        banner.setFixedHeight(84)
        bl = QVBoxLayout(banner)
        bl.setContentsMargins(24, 0, 24, 0)
        bl.setSpacing(4)
        bl.addStretch(1)
        title = QLabel("赞助支持", banner)
        title.setObjectName("sponsorTitle")
        bl.addWidget(title)
        sub = QLabel("SteamPatchLibrary · 免费且无广告", banner)
        sub.setObjectName("sponsorSub")
        bl.addWidget(sub)
        bl.addStretch(1)
        root.addWidget(banner)

        # ---- 正文 ----
        body = QVBoxLayout()
        body.setContentsMargins(24, 18, 24, 18)
        body.setSpacing(16)
        root.addLayout(body)

        intro = QLabel(
            "本软件完全免费，所有功能都可以直接使用，不需要为任何功能付费。\n"
            "如果它帮你省了事，欢迎赞助一杯咖啡，支持后续的开发与维护。",
            self,
        )
        intro.setObjectName("sponsorText")
        intro.setWordWrap(True)
        body.addWidget(intro)

        # ---- 两个二维码并排 ----
        codes = QHBoxLayout()
        codes.setSpacing(28)
        codes.addStretch(1)
        codes.addLayout(self._qr_block("支付宝", "alipay.png"))
        codes.addLayout(self._qr_block("微信支付", "wechat.png"))
        codes.addStretch(1)
        body.addLayout(codes)

        hint = QLabel("打开对应 App 的扫一扫，扫描上方二维码即可", self)
        hint.setObjectName("qrHint")
        hint.setAlignment(Qt.AlignHCenter)
        body.addWidget(hint)

        # ---- PayPal（海外用户）----
        paypal = QHBoxLayout()
        paypal.setSpacing(10)
        paypal.addStretch(1)
        tip = QLabel("海外可用 PayPal", self)
        tip.setObjectName("sponsorPaypalTip")
        paypal.addWidget(tip)
        paypal_btn = QPushButton("通过 PayPal 赞助", self)
        paypal_btn.setObjectName("sponsorPaypal")
        paypal_btn.setCursor(Qt.PointingHandCursor)
        paypal_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(PAYPAL_URL)))
        paypal.addWidget(paypal_btn)
        paypal.addStretch(1)
        body.addLayout(paypal)

        body.addStretch(1)

        # ---- 页脚：感谢 + 关闭 ----
        foot = QHBoxLayout()
        foot.setSpacing(8)
        thanks = QLabel("感谢您的支持！", self)
        thanks.setObjectName("sponsorThanks")
        foot.addWidget(thanks)
        foot.addStretch(1)
        close = QPushButton("关闭", self)
        close.setObjectName("sponsorClose")
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        body.addLayout(foot)

    def _qr_block(self, name: str, filename: str) -> QVBoxLayout:
        """二维码卡片 + 下方名称，两块等宽居中。"""
        block = QVBoxLayout()
        block.setSpacing(8)

        card = QLabel(self)
        card.setObjectName("qrCard")
        card.setFixedSize(QR_DISPLAY, QR_DISPLAY)
        card.setAlignment(Qt.AlignCenter)
        path = _qr_path(filename)
        if path:
            # 图比卡片小一圈，让 QSS 的圆角白底露出来；二维码自带静区，视觉上仍然连成一片
            card.setPixmap(
                QPixmap(str(path)).scaled(
                    QR_INNER, QR_INNER, Qt.KeepAspectRatio, Qt.FastTransformation
                )
            )
            card.setToolTip(f"{name}收款码")
        else:
            card.setText("二维码缺失")
        block.addWidget(card, 0, Qt.AlignHCenter)

        label = QLabel(name, self)
        label.setObjectName("qrName")
        label.setAlignment(Qt.AlignHCenter)
        block.addWidget(label)
        return block
