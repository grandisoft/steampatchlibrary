"""生成窗口图标 assets/icon.png 与 assets/icon.ico（无需第三方图像库）。

ICO 采用 Windows 惯例的多尺寸组合：16/20/24/32/40/48/64/128 用 32bpp BMP(DIB)
条目，256 用 PNG 条目。只放单一 128px 的 PNG 条目时，任务栏/资源管理器取小尺寸
图标会出现空白或回退到默认图标。
"""
from __future__ import annotations

import struct
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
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
BASE = 128          # 设计基准尺寸，所有坐标按此比例缩放
PNG_SIZE = 256      # 窗口图标与 ICO 最大条目
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128)


def draw(px: int = PNG_SIZE) -> QImage:
    """按目标像素尺寸矢量重绘（比直接缩放 128px 位图清晰）。"""
    img = QImage(px, px, QImage.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    s = px / BASE

    def rect(x: float, y: float, w: float, h: float) -> QRectF:
        return QRectF(x * s, y * s, w * s, h * s)

    bg = QPainterPath()
    bg.addRoundedRect(rect(4, 4, BASE - 8, BASE - 8), 24 * s, 24 * s)
    grad = QLinearGradient(0, 0, px, px)
    grad.setColorAt(0, QColor("#234a6b"))
    grad.setColorAt(1, QColor("#101822"))
    p.fillPath(bg, QBrush(grad))
    p.setPen(QPen(QColor("#3f7196"), max(1.0, 3 * s)))
    p.drawPath(bg)

    # 补丁包（方块）+ 向下安装箭头
    color = QColor("#66c0f4")
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(color))
    p.drawRoundedRect(rect(30, 24, 68, 40), 6 * s, 6 * s)
    p.setBrush(QBrush(QColor("#1b2838")))
    p.drawRect(rect(60, 24, 8, 40))
    p.drawRect(rect(30, 40, 68, 6))

    p.setBrush(QBrush(QColor("#8dc153")))
    arrow = QPainterPath()
    points = [(64, 108), (42, 82), (52, 82), (52, 66), (76, 66), (76, 82), (86, 82)]
    arrow.moveTo(points[0][0] * s, points[0][1] * s)
    for x, y in points[1:]:
        arrow.lineTo(x * s, y * s)
    arrow.closeSubpath()
    p.drawPath(arrow)
    p.end()
    return img


def bmp_entry(img: QImage) -> bytes:
    """把 QImage 编码成 ICO 内的 32bpp BMP(DIB) 条目（含 AND mask）。"""
    img = img.convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    stride = img.bytesPerLine()
    bits = bytes(img.constBits())

    # BITMAPINFOHEADER：高度取 2 倍（图像 + AND mask）
    mask_row = ((w + 31) // 32) * 4
    mask_size = mask_row * h
    header = struct.pack(
        "<IiiHHIIiiII",
        40, w, h * 2, 1, 32, 0, w * h * 4 + mask_size, 0, 0, 0, 0,
    )

    # 像素自下而上；ARGB32 内存序为 BGRA，正好是 BMP 要求的顺序
    rows = bytearray()
    for y in range(h - 1, -1, -1):
        rows += bits[y * stride: y * stride + w * 4]
    # AND mask 全 0：透明信息交给 alpha 通道
    rows += b"\x00" * mask_size
    return header + bytes(rows)


def write_ico(entries: list[tuple[int, bytes]], dest: Path) -> None:
    """按 ICO 容器格式写多尺寸条目。"""
    count = len(entries)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    directory = bytearray()
    blob = bytearray()
    for size, data in entries:
        dim = 0 if size >= 256 else size     # 0 表示 256
        directory += struct.pack(
            "<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset,
        )
        offset += len(data)
        blob += data
    dest.write_bytes(header + bytes(directory) + bytes(blob))


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    png_path = ASSETS / "icon.png"
    draw(PNG_SIZE).save(str(png_path), "PNG")

    entries: list[tuple[int, bytes]] = [(size, bmp_entry(draw(size))) for size in ICO_SIZES]
    entries.append((PNG_SIZE, png_path.read_bytes()))
    ico_path = ASSETS / "icon.ico"
    write_ico(entries, ico_path)
    print(f"已生成 {png_path}（{PNG_SIZE}px）与 {ico_path}（{len(entries)} 个尺寸）")


if __name__ == "__main__":
    main()
