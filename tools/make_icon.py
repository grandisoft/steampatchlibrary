"""生成窗口图标 assets/icon.png 与 assets/icon.ico（无需第三方图像库）。"""
from __future__ import annotations

import struct
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
SIZE = 128


def draw() -> QImage:
    img = QImage(SIZE, SIZE, QImage.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)

    bg = QPainterPath()
    bg.addRoundedRect(4, 4, SIZE - 8, SIZE - 8, 24, 24)
    grad = QLinearGradient(0, 0, SIZE, SIZE)
    grad.setColorAt(0, QColor("#234a6b"))
    grad.setColorAt(1, QColor("#101822"))
    p.fillPath(bg, QBrush(grad))
    p.setPen(QPen(QColor("#3f7196"), 3))
    p.drawPath(bg)

    # 补丁包（方块）+ 向下安装箭头
    color = QColor("#66c0f4")
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(color))
    p.drawRoundedRect(30, 24, 68, 40, 6, 6)
    p.setBrush(QBrush(QColor("#1b2838")))
    p.drawRect(60, 24, 8, 40)
    p.drawRect(30, 40, 68, 6)

    p.setBrush(QBrush(QColor("#8dc153")))
    arrow = QPainterPath()
    arrow.moveTo(64, 108)
    arrow.lineTo(42, 82)
    arrow.lineTo(52, 82)
    arrow.lineTo(52, 66)
    arrow.lineTo(76, 66)
    arrow.lineTo(76, 82)
    arrow.lineTo(86, 82)
    arrow.closeSubpath()
    p.drawPath(arrow)
    p.end()
    return img


def write_ico(png_bytes: bytes, dest: Path, size: int = SIZE) -> None:
    """ICO 容器直接内嵌 PNG 数据（Windows Vista+ 支持）。"""
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack(
        "<BBBBHHII",
        size if size < 256 else 0,
        size if size < 256 else 0,
        0, 0, 1, 32, len(png_bytes), 22,
    )
    dest.write_bytes(header + entry + png_bytes)


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    img = draw()
    png_path = ASSETS / "icon.png"
    img.save(str(png_path), "PNG")
    write_ico(png_path.read_bytes(), ASSETS / "icon.ico")
    print(f"已生成 {png_path} 与 {ASSETS / 'icon.ico'}")


if __name__ == "__main__":
    main()
