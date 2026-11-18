"""自定义控件：左侧游戏条目、右侧补丁卡片、头图标签。"""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import (
    QByteArray, QPointF, QRect, QRectF, QSize, Qt, Signal,
)
from PySide6.QtGui import (
    QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap,
    QPolygonF,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..language import language_label, normalize_language
from ..models import CERT_OFFICIAL, CERT_VENDOR, GameConfig, PatchCategory, PatchEntry, PatchState
from ..settings import (
    LANG_HANS, LANG_HANT, MODE_ALL, MODE_GENERAL, MODE_LABELS, MODE_R18,
    VALID_CONTENT_MODES, VALID_LANGUAGES,
)
from .i18n import LANG_LABELS
from .theme import ACCENT, fitted_pixmap, placeholder_background, placeholder_header

# 认证徽标配色：绿底=Grandisoft 官方仓库认证，蓝底=游戏厂商官方认证
CERT_COLORS = {
    CERT_OFFICIAL: "#2db15d",
    CERT_VENDOR: "#1a9fff",
}

# 官方 Steam 完整徽标（Valve 官方 CDN logo_steam.svg），拆成两段：
#   _STEAM_VALVE_MARK  = 左侧阀标图标（圆形 + 内点 + 斜杠），坐标范围 89.333 见方
#   _STEAM_WORDMARK    = 右侧 STEAM 字标
# 完整徽标用于顶栏；只有阀标的那份用于列表缩略图占位（无文字）。
# 来源：https://store.akamai.steamstatic.com/public/shared/images/header/logo_steam.svg
_STEAM_VALVE_MARK = (
    '<path d="M44.238,0.601C21,0.601,1.963,18.519,0.154,41.29l23.71,9.803c2.009-1.374,4.436-2.179,7.047-2.179 '
    'c0.234,0,0.467,0.008,0.698,0.021l10.544-15.283c0-0.073-0.001-0.144-0.001-0.216c0-9.199,7.483-16.683,16.683-16.683 '
    'c9.199,0,16.682,7.484,16.682,16.683c0,9.199-7.483,16.684-16.682,16.684c-0.127,0-0.253-0.003-0.379-0.006l-15.038,10.73 '
    'c0.008,0.195,0.015,0.394,0.015,0.592c0,6.906-5.617,12.522-12.522,12.522c-6.061,0-11.129-4.326-12.277-10.055L1.678,56.893 '
    'c5.25,18.568,22.309,32.181,42.56,32.181c24.432,0,44.237-19.806,44.237-44.235C88.475,20.406,68.669,0.601,44.238,0.601"/>'
    '<path d="M27.875,67.723l-5.434-2.245c0.963,2.005,2.629,3.684,4.841,4.606c4.782,1.992,10.295-0.277,12.288-5.063 '
    'c0.965-2.314,0.971-4.869,0.014-7.189c-0.955-2.321-2.757-4.131-5.074-5.097c-2.299-0.957-4.762-0.922-6.926-0.105l5.613,2.321 '
    'c3.527,1.47,5.195,5.52,3.725,9.047C35.455,67.526,31.402,69.194,27.875,67.723"/>'
    '<path d="M69.95,33.436c0-6.129-4.986-11.116-11.116-11.116c-6.129,0-11.116,4.987-11.116,11.116 '
    'c0,6.13,4.987,11.115,11.116,11.115C64.964,44.55,69.95,39.565,69.95,33.436 M50.502,33.417c0-4.612,3.739-8.35,8.351-8.35 '
    'c4.612,0,8.351,3.738,8.351,8.35s-3.739,8.35-8.351,8.35C54.241,41.767,50.502,38.028,50.502,33.417"/>'
)

_STEAM_WORDMARK = (
    '<path d="M135.718,30.868l-2.964,5.21c-2.283-1.595-5.377-2.555-8.078-2.555c-3.087,0-4.997,1.278-4.997,3.567 '
    'c0,2.781,3.393,3.428,8.436,5.238c5.421,1.917,8.537,4.17,8.537,9.135c0,6.793-5.342,10.608-13.02,10.608 '
    'c-3.742,0-8.256-0.966-11.726-3.077l2.162-5.776c2.819,1.489,6.191,2.372,9.197,2.372c4.052,0,5.978-1.495,5.978-3.705 '
    'c0-2.529-2.937-3.289-7.678-4.859c-5.403-1.804-9.147-4.171-9.147-9.666c0-6.197,4.963-9.756,12.104-9.756 '
    'C129.499,27.604,133.499,29.181,135.718,30.868"/>'
    '<polygon points="158.888,34.161 158.888,61.5 151.909,61.5 151.909,34.161 141.779,34.161 141.779,28.175 '
    '168.988,28.175 168.988,34.161 "/>'
    '<polygon points="183.7,34.143 183.7,41.652 197.056,41.652 197.056,47.638 183.7,47.638 183.7,55.459 '
    '199.196,55.459 199.196,61.5 176.723,61.5 176.723,28.175 199.196,28.175 199.196,34.143 "/>'
    '<path d="M214.773,55.03l-2.206,6.471h-7.316l12.495-33.325h7.025L237.619,61.5h-7.563l-2.254-6.471H214.773z '
    'M221.219,36.125l-4.551,13.343h9.196L221.219,36.125z"/>'
    '<polygon points="273.436,41.056 264.316,60.529 260.378,60.529 251.406,41.23 251.406,61.5 244.723,61.5 '
    '244.723,28.175 251.391,28.175 262.591,52.231 273.393,28.175 280.119,28.175 280.119,61.5 273.437,61.5 "/>'
    '<path d="M293.611,32.379c0,2.864-2.146,4.649-4.609,4.649c-2.472,0-4.623-1.785-4.623-4.649 '
    'c0-2.863,2.151-4.636,4.623-4.636C291.466,27.743,293.611,29.516,293.611,32.379 M285.154,32.379c0,2.396,1.726,3.901,3.848,3.901 '
    'c2.114,0,3.833-1.505,3.833-3.901c0-2.403-1.719-3.885-3.833-3.885C286.886,28.494,285.154,29.994,285.154,32.379 M289.066,30.01 '
    'c1.195,0,1.597,0.632,1.597,1.315c0,0.626-0.371,1.046-0.823,1.26l1.071,2.007h-0.877l-0.903-1.779H288.2v1.779h-0.73V30.01 '
    'H289.066z M288.207,32.142h0.814c0.527,0,0.838-0.331,0.838-0.747c0-0.42-0.223-0.69-0.84-0.69h-0.813V32.142z"/>'
)

_STEAM_LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 355.666 89.333">'
    '<g fill="{color}">' + _STEAM_VALVE_MARK + _STEAM_WORDMARK + '</g></svg>'
)

# 只有阀标的方形图标（无 STEAM 字标），用于列表缩略图占位
_STEAM_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 89.333 89.333">'
    '<g fill="{color}">' + _STEAM_VALVE_MARK + '</g></svg>'
)


def _alpha_bbox(img: QImage, threshold: int = 8) -> "QRect | None":
    """返回不透明墨迹的最小包围盒；整张全透明时返回 None。

    逐字节读 alpha 通道（比 pixelColor 快两个数量级），只在建控件时调一次。
    """
    img = img.convertToFormat(QImage.Format_ARGB32)
    w, h = img.width(), img.height()
    buf = bytes(img.constBits())
    stride = img.bytesPerLine()

    left, top, right, bottom = w, h, -1, -1
    for y in range(h):
        row = buf[y * stride: y * stride + w * 4]
        x0 = -1
        for x in range(w):
            if row[x * 4 + 3] > threshold:
                x0 = x
                break
        if x0 < 0:
            continue
        x1 = x0
        for x in range(w - 1, x0 - 1, -1):
            if row[x * 4 + 3] > threshold:
                x1 = x
                break
        if y < top:
            top = y
        bottom = y
        left = min(left, x0)
        right = max(right, x1)

    if right < 0:
        return None
    rect = QRect(left, top, right - left + 1, bottom - top + 1)
    # 留 1px 余量，避免把边缘抗锯齿的半透明像素切掉（圆形的相切点只有 1~2px）
    return rect.adjusted(-1, -1, 1, 1).intersected(QRect(0, 0, w, h))


def make_steam_logo(size: int = 26, color: str = "#C5C3C0") -> QPixmap:
    """渲染官方 Steam 完整徽标（阀标图标 + STEAM 字标，来源 Valve 官方 CDN）。

    以 2x 分辨率渲染并标注 devicePixelRatio，保证高分屏清晰；不依赖外部图片资源。
    """
    dpr = 2.0
    view_w, view_h = 355.666, 89.333
    h = int(size * dpr)
    w = int(round(h * view_w / view_h))
    pix = QPixmap(w, h)            # 渲染阶段保持 1:1 设备像素，不带 dpr
    pix.fill(Qt.transparent)
    renderer = QSvgRenderer()
    svg = _STEAM_LOGO_SVG.format(color=color)
    if renderer.load(QByteArray(svg.encode("utf-8"))):
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        renderer.render(p, QRectF(0, 0, w, h))   # 显式目标矩形，避免 dpr 误算
        p.end()
    pix.setDevicePixelRatio(dpr)   # 标注后 QLabel 按逻辑尺寸（约 size 高）显示

    # 官方 svg 的 viewBox 比图形宽（内容只到 293/355.7），右侧自带约 18% 透明留白，
    # 直接显示会让徽标与后面的文字之间空出一大截，所以按实际墨迹裁掉透明边。
    img = pix.toImage()
    rect = _alpha_bbox(img)
    if rect is not None and (rect.width() < img.width() or rect.height() < img.height()):
        pix = QPixmap.fromImage(img.copy(rect))
        pix.setDevicePixelRatio(dpr)
    return pix


def make_steam_icon(size: int = 24, color: str = "#C5C3C0", dpr: float = 2.0) -> QPixmap:
    """渲染只有阀标的 Steam 图标（方形，无 STEAM 字标）。

    以 dpr 倍超采样渲染并标注 devicePixelRatio；绘制前请转回 1:1 像素
    再按目标矩形缩放（见 placeholder_thumb），避免 dpr 参与坐标换算。
    """
    px = max(2, int(round(size * dpr)))
    pix = QPixmap(px, px)
    pix.fill(Qt.transparent)
    renderer = QSvgRenderer()
    if renderer.load(QByteArray(_STEAM_ICON_SVG.format(color=color).encode("utf-8"))):
        p = QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        renderer.render(p, QRectF(0, 0, px, px))
        p.end()
    pix.setDevicePixelRatio(dpr)
    return pix


def placeholder_thumb(width: int, height: int, color: str = "#C5C3C0",
                      opacity: float = 0.8, ratio: float = 0.58) -> QPixmap:
    """列表缩略图占位：底版与头图占位完全一致，中间只叠一个 Steam 图标（无文字）。"""
    pix = placeholder_background(width, height)
    side = max(8, int(round(min(width, height) * ratio)))
    icon = make_steam_icon(side, color)
    icon.setDevicePixelRatio(1.0)          # 转回 1:1 像素，显式按目标矩形缩放
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.setOpacity(opacity)
    painter.drawPixmap(
        QRectF((width - side) / 2.0, (height - side) / 2.0, side, side),
        icon, QRectF(icon.rect()),
    )
    painter.end()
    return pix


def make_steam_logo_label(parent=None, size: int = 26, color: str = "#C5C3C0") -> QLabel:
    """封装好的官方 Steam 徽标标签：按位图逻辑尺寸固定、居中。"""
    label = QLabel(parent)
    label.setObjectName("steamLogo")
    pix = make_steam_logo(size, color)
    label.setPixmap(pix)
    dpr = pix.devicePixelRatio() or 1.0
    label.setFixedSize(
        int(round(pix.width() / dpr)), int(round(pix.height() / dpr))
    )
    label.setAlignment(Qt.AlignCenter)
    label.setToolTip("Steam")
    return label


def _render_check_pixmap(size: int = 18, color: str = CERT_COLORS[CERT_OFFICIAL]) -> QPixmap:
    """自绘认证徽标：彩色圆底 + 白色对勾（2x 渲染保证清晰，不依赖字体）。"""
    dpr = 2.0
    pix = QPixmap(int(size * dpr), int(size * dpr))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(0, 0, size, size)
    pen = QPen(QColor("#ffffff"), size * 0.14)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    path = QPainterPath()
    path.moveTo(size * 0.27, size * 0.54)
    path.lineTo(size * 0.45, size * 0.71)
    path.lineTo(size * 0.74, size * 0.33)
    p.drawPath(path)
    p.end()
    return pix


def make_cert_badge(parent=None, tooltip: str = "", kind: str = CERT_OFFICIAL) -> QLabel:
    """彩色圆底 + 白色对勾的认证徽标（纯图标，无文字）。

    kind=official → 绿底（Grandisoft 官方仓库）；kind=vendor → 蓝底（游戏厂商）。
    """
    badge = QLabel(parent)
    badge.setObjectName("certBadge")
    badge.setPixmap(_render_check_pixmap(color=CERT_COLORS.get(kind, CERT_COLORS[CERT_OFFICIAL])))
    badge.setProperty("certKind", kind)
    badge.setFixedSize(18, 18)
    badge.setAlignment(Qt.AlignCenter)
    if tooltip:
        badge.setToolTip(tooltip)
    return badge


def _render_globe_pixmap(size: int = 18, color: str = "#2f9fd6") -> QPixmap:
    """自绘代理提示徽标：蓝色地球 + 白色经纬线（2x 渲染，不依赖字体 / emoji）。"""
    dpr = 2.0
    pix = QPixmap(int(size * dpr), int(size * dpr))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    # 蓝色地球底
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(0, 0, size, size)
    # 经纬线裁切在地球轮廓内
    clip = QPainterPath()
    clip.addEllipse(0, 0, size, size)
    p.setClipPath(clip)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#ffffff"), size * 0.075, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawEllipse(0, 0, size, size)                        # 外圈
    p.drawEllipse(size * 0.28, 0, size * 0.44, size)      # 中央经线
    p.drawLine(QPointF(0, size * 0.5), QPointF(size, size * 0.5))     # 赤道
    p.drawLine(QPointF(0, size * 0.27), QPointF(size, size * 0.27))   # 北纬
    p.drawLine(QPointF(0, size * 0.73), QPointF(size, size * 0.73))   # 南纬
    p.end()
    return pix


def make_proxy_badge(parent=None, tooltip: str = "可能需要代理网络") -> QLabel:
    """蓝色地球徽标（🌐 语义），提示该补丁的下载源可能需要代理网络。"""
    badge = QLabel(parent)
    badge.setObjectName("proxyBadge")
    badge.setPixmap(_render_globe_pixmap(color="#2f9fd6"))
    badge.setProperty("proxyGlobe", True)
    badge.setFixedSize(18, 18)
    badge.setAlignment(Qt.AlignCenter)
    badge.setToolTip(tooltip)
    return badge


def _render_refresh_pixmap(size: int = 16, color: str = ACCENT) -> QPixmap:
    """自绘刷新图标：带缺口的圆环 + 顺时针箭头（2x 渲染，不依赖字体 / emoji）。"""
    dpr = 2.0
    pix = QPixmap(int(size * dpr), int(size * dpr))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    center = size / 2.0
    radius = size * 0.31
    stroke = max(1.2, size * 0.115)
    # 圆环从 72° 逆时针画到 358°，缺口留在右上角
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(color), stroke, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawArc(
        QRectF(center - radius, center - radius, radius * 2, radius * 2),
        int(72 * 16), int(286 * 16),
    )
    # 箭头贴在 72° 起点，指向顺时针切向（右下），形成「↻」的旋转感
    angle = math.radians(72)
    ax = center + radius * math.cos(angle)
    ay = center - radius * math.sin(angle)
    ux, uy = math.sin(angle), math.cos(angle)   # 顺时针切向
    nx, ny = -uy, ux                           # 切向法线
    tip = size * 0.22
    half = size * 0.115
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawPolygon(QPolygonF([
        QPointF(ax + ux * tip, ay + uy * tip),
        QPointF(ax - ux * tip * 0.35 + nx * half, ay - uy * tip * 0.35 + ny * half),
        QPointF(ax - ux * tip * 0.35 - nx * half, ay - uy * tip * 0.35 - ny * half),
    ]))
    p.end()
    return pix


def make_library_refresh_button(
    parent=None, tooltip: str = "重新扫描 config 目录，刷新游戏库",
) -> QPushButton:
    """游戏库标题旁的小刷新按钮：纯图标、无文字，不占侧栏宽度。"""
    btn = QPushButton(parent)
    btn.setObjectName("libraryRefresh")
    btn.setIcon(QIcon(_render_refresh_pixmap()))
    btn.setIconSize(QSize(14, 14))
    btn.setFixedSize(20, 20)
    btn.setFlat(True)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setToolTip(tooltip)
    return btn


class ContentModeSwitch(QFrame):
    """游戏库三档开关：绿色「一般向」/ 黄色「全部」/ 红色「R18 Only」。

    - general：只显示一般向游戏，隐藏 R18 游戏与 R18 分类补丁
    - all    ：显示全部游戏与全部补丁（不做内容过滤）
    - r18    ：只显示 R18 游戏，一般向游戏整款隐藏

    只负责展示与发信号，真正的过滤逻辑在主窗口，方便测试与复用。
    """

    modeChanged = Signal(str)  # 发出 MODE_GENERAL / MODE_ALL / MODE_R18

    def __init__(self, mode: str | bool = MODE_GENERAL, parent=None):
        super().__init__(parent)
        self.setObjectName("modeSwitch")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(24)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)

        # btn_all 沿用旧名（一般向），新增的「全部」叫 btn_every，避免语义混淆
        self.btn_all = QPushButton("一般向", self)
        self.btn_all.setObjectName("modeAll")
        self.btn_all.setCheckable(True)
        self.btn_all.setCursor(Qt.PointingHandCursor)
        self.btn_all.setToolTip("一般向档（绿色）：只显示一般向游戏与补丁，隐藏所有 R18 内容")

        self.btn_every = QPushButton("全部", self)
        self.btn_every.setObjectName("modeEvery")
        self.btn_every.setCheckable(True)
        self.btn_every.setCursor(Qt.PointingHandCursor)
        self.btn_every.setToolTip("全部档（黄色）：显示全部游戏与全部补丁，不做内容过滤")

        self.btn_r18 = QPushButton("R18 Only", self)
        self.btn_r18.setObjectName("modeR18")
        self.btn_r18.setCheckable(True)
        self.btn_r18.setCursor(Qt.PointingHandCursor)
        self.btn_r18.setToolTip("R18 Only 档（红色）：只显示 R18 游戏及其补丁，一般向游戏已隐藏")

        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.btn_all, 0)
        group.addButton(self.btn_every, 1)
        group.addButton(self.btn_r18, 2)

        layout.addWidget(self.btn_all)
        layout.addWidget(self.btn_every)
        layout.addWidget(self.btn_r18)

        self.btn_all.clicked.connect(lambda: self.modeChanged.emit(MODE_GENERAL))
        self.btn_every.clicked.connect(lambda: self.modeChanged.emit(MODE_ALL))
        self.btn_r18.clicked.connect(lambda: self.modeChanged.emit(MODE_R18))
        self.set_mode(mode)

    @staticmethod
    def _normalize(mode: str | bool) -> str:
        if isinstance(mode, bool):          # 兼容旧版按布尔构造
            return MODE_R18 if mode else MODE_GENERAL
        return mode if mode in VALID_CONTENT_MODES else MODE_GENERAL

    def set_mode(self, mode: str | bool) -> None:
        """只更新显示，不触发 modeChanged（避免回环）。"""
        self._mode = self._normalize(mode)
        self.btn_all.setChecked(self._mode == MODE_GENERAL)
        self.btn_every.setChecked(self._mode == MODE_ALL)
        self.btn_r18.setChecked(self._mode == MODE_R18)
        self.setToolTip(
            f"当前：{MODE_LABELS[self._mode]}档 —— " + {
                MODE_GENERAL: "R18 游戏与 R18 补丁已隐藏",
                MODE_ALL: "显示全部游戏与全部补丁",
                MODE_R18: "只显示 R18 游戏，一般向游戏已隐藏",
            }[self._mode]
        )

    def current_mode(self) -> str:
        return self._mode

    def is_r18(self) -> bool:
        return self._mode == MODE_R18

    def is_every(self) -> bool:
        return self._mode == MODE_ALL


class LangSwitch(QFrame):
    """顶栏小开关：简 / 繁。

    只管显示与发信号；真正的文案转换与全量重设在 src/ui/i18n.py 里做。
    尺寸压到 50x22，紧贴「设置」左侧，不抢顶栏的视觉重心。
    """

    languageChanged = Signal(str)

    def __init__(self, language: str = LANG_HANS, parent=None):
        super().__init__(parent)
        self.setObjectName("langSwitch")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedSize(54, 22)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)

        self.btn_hans = QPushButton(LANG_LABELS[LANG_HANS], self)
        self.btn_hans.setObjectName("langHans")
        self.btn_hans.setCheckable(True)
        self.btn_hans.setCursor(Qt.PointingHandCursor)
        self.btn_hans.setToolTip("简体中文界面")

        self.btn_hant = QPushButton(LANG_LABELS[LANG_HANT], self)
        self.btn_hant.setObjectName("langHant")
        self.btn_hant.setCheckable(True)
        self.btn_hant.setCursor(Qt.PointingHandCursor)
        self.btn_hant.setToolTip("繁體中文介面")

        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.btn_hans, 0)
        group.addButton(self.btn_hant, 1)

        layout.addWidget(self.btn_hans)
        layout.addWidget(self.btn_hant)

        self.btn_hans.clicked.connect(lambda: self.languageChanged.emit(LANG_HANS))
        self.btn_hant.clicked.connect(lambda: self.languageChanged.emit(LANG_HANT))
        self._lang = LANG_HANS
        self.set_language(language)

    def set_language(self, language: str) -> None:
        lang = language if language in VALID_LANGUAGES else LANG_HANS
        self._lang = lang
        self.btn_hans.setChecked(lang == LANG_HANS)
        self.btn_hant.setChecked(lang == LANG_HANT)
        self.setToolTip("界面语言：简体 / 繁体（本地字表转换，点一下即切换）")

    def current_language(self) -> str:
        return self._lang


class HeaderLabel(QLabel):
    """固定比例显示 Steam 头图，加载失败时自动用占位图。

    icon_only=True 时占位图只画 Steam 图标、不带游戏名 / APPID 文字，
    用于左侧列表的小缩略图；右侧大头图保持文字版占位。
    """

    def __init__(self, width: int, height: int, appid: str, name: str,
                 parent=None, icon_only: bool = False):
        super().__init__(parent)
        self._w = width
        self._h = height
        self._appid = appid
        self._name = name
        self._icon_only = icon_only
        self.setFixedSize(width, height)
        self.setAlignment(Qt.AlignCenter)
        self.setScaledContents(False)
        self.set_placeholder()

    def set_identity(self, appid: str, name: str) -> None:
        self._appid = appid
        self._name = name

    def set_placeholder(self) -> None:
        if self._icon_only:
            self.setPixmap(placeholder_thumb(self._w, self._h))
        else:
            self.setPixmap(placeholder_header(self._appid, self._name, self._w, self._h))

    def show_image(self, path: str | Path) -> None:
        pix = QPixmap(str(path))
        if pix.isNull():
            self.set_placeholder()
            return
        self.setPixmap(fitted_pixmap(pix, self._w, self._h))

    def resize_to(self, width: int, height: int) -> None:
        self._w, self._h = width, height
        self.setFixedSize(width, height)
        if self._icon_only:
            self.set_placeholder()          # 图标占位按新尺寸重画，别拉伸旧图
            return
        current = self.pixmap()
        if current and not current.isNull():
            self.setPixmap(fitted_pixmap(current, width, height))


class GameItemWidget(QWidget):
    """左侧列表的一行：缩略头图 + 游戏名 + APPID + 补丁数量/分类。"""

    clicked = Signal(str)

    THUMB_W, THUMB_H = 92, 43

    def __init__(self, game: GameConfig, parent=None):
        super().__init__(parent)
        self.game = game
        self.setObjectName("gameItem")
        # 纯 QWidget 子类必须打开 WA_StyledBackground，QSS 背景/选中态才会绘制
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setProperty("selected", "false")
        self.setFixedHeight(62)
        self.setCursor(Qt.PointingHandCursor)
        self._selected = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(10)

        self.thumb = HeaderLabel(
            self.THUMB_W, self.THUMB_H, game.appid, game.display_name, self,
            icon_only=True,          # 列表缩略占位只要 Steam 图标，不画文字
        )
        self.thumb.setStyleSheet("border-radius:2px; background:#101822;")
        layout.addWidget(self.thumb, 0, Qt.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(3)
        self.name_label = QLabel(game.display_name, self)
        self.name_label.setObjectName("gameName")
        self.name_label.setMinimumWidth(0)
        self.name_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        info.addWidget(self.name_label)

        self.meta_label = QLabel("", self)
        self.meta_label.setObjectName("gameMeta")
        self.meta_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        info.addWidget(self.meta_label)
        layout.addLayout(info, 1)

        self.set_content_mode(True)

    def set_content_mode(self, show_r18: bool) -> None:
        """show_r18=False（一般向档）时，列表条目不显示 R18 分类标签与计数。

        「全部」与「R18 Only」档传 True，条目按配置原样显示全部补丁分类。
        """
        patches = [
            p for p in self.game.enabled_patches
            if show_r18 or p.category is not PatchCategory.R18
        ]
        cats = []
        for cat in PatchCategory:
            if not show_r18 and cat is PatchCategory.R18:
                continue
            if any(p.category is cat for p in patches):
                cats.append(cat.label)
        meta = f"APPID {self.game.appid}  ·  {len(patches)} 个补丁"
        if cats:
            meta += "  ·  " + " / ".join(cats)
        self.meta_label.setText(meta)

    def set_selected(self, selected: bool) -> None:
        if self._selected == selected:
            return
        self._selected = selected
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_header(self, path: str) -> None:
        self.thumb.show_image(path)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.game.appid)
        super().mousePressEvent(event)


_STATE_TEXT = {
    PatchState.IDLE: "待安装",
    PatchState.DOWNLOADING: "下载中…",
    PatchState.INSTALLING: "安装中…",
    PatchState.WAITING_USER: "等待执行安装向导",
    PatchState.DONE: "已安装",
    PatchState.ERROR: "失败，可重试",
}
_STATE_COLOR = {
    PatchState.IDLE: "#8f98a0",
    PatchState.DOWNLOADING: "#66c0f4",
    PatchState.INSTALLING: "#66c0f4",
    PatchState.WAITING_USER: "#e5b84b",
    PatchState.DONE: "#8dc153",
    PatchState.ERROR: "#e07b6f",
}


class PatchCard(QFrame):
    """右侧详情里的一张补丁卡片。"""

    installClicked = Signal(str)
    rollbackClicked = Signal(str)
    netdiskClicked = Signal(str)

    def __init__(self, patch: PatchEntry, parent=None):
        super().__init__(parent)
        self.patch = patch
        self.setObjectName("patchCard")
        self.setFrameShape(QFrame.NoFrame)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.name_label = QLabel(patch.name, self)
        self.name_label.setObjectName("patchName")
        self.name_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.name_label.setMinimumWidth(0)
        top.addWidget(self.name_label, 1)

        if patch.is_certified:
            if patch.cert_kind == CERT_VENDOR:
                vendor = patch.vendor_name
                # 官网直链能认出厂商名；网盘 / 厂商自营 PATCH 站分发的不一定有，
                # 这时别再拼「由 游戏厂商（官方渠道） 官方发布」这种重复话
                tip = (f"厂商认证 · 由 {vendor} 官方发布（蓝底白勾）" if vendor
                       else "厂商认证 · 厂商官网 / 官方下载渠道发布（蓝底白勾）")
            else:
                tip = "官方认证 · 来源 github.com / gitlab.com 的 wknet1988（Grandisoft 官方仓库，绿底白勾）"
            cert = make_cert_badge(self, tip, patch.cert_kind)
            top.addWidget(cert, 0, Qt.AlignRight)

        if patch.proxy_recommended:
            globe = make_proxy_badge(self)
            top.addWidget(globe, 0, Qt.AlignRight)

        if patch.version:
            version = QLabel(f"v{patch.version}", self)
            version.setObjectName("gameMeta")
            top.addWidget(version, 0, Qt.AlignRight)
        root.addLayout(top)

        tags = QHBoxLayout()
        tags.setSpacing(6)
        cat_tag = QLabel(patch.category.label, self)
        cat_tag.setObjectName("patchTag")
        # Qt 样式表的 8 位 #RRGGBBAA 会被当作 #AARRGGBB 解析，这里显式用 rgba
        color = QColor(patch.category.color)
        r, g, b = color.red(), color.green(), color.blue()
        cat_tag.setStyleSheet(
            f"background:rgba({r},{g},{b},38); color:{patch.category.color};"
            f" border:1px solid rgba({r},{g},{b},130);"
        )
        tags.addWidget(cat_tag)
        type_tag = QLabel(patch.type.label, self)
        type_tag.setObjectName("patchTag")
        type_tag.setStyleSheet("background:#12293a; color:#8fb8d6; border:1px solid #2c5372;")
        tags.addWidget(type_tag)

        # 补丁声明的适用语言：装 R18 补丁前会跟游戏当前语言比对（见 src/language.py）
        if patch.language and normalize_language(patch.language):
            lang_tag = QLabel(f"适用语言：{language_label(patch.language)}", self)
            lang_tag.setObjectName("patchTag")
            lang_tag.setStyleSheet(
                "background:rgba(143,184,214,18); color:#a9c4d8; border:1px solid rgba(143,184,214,70);"
            )
            lang_tag.setToolTip(
                "该补丁对应的游戏语言。安装 R18 补丁前会与游戏当前语言比对，"
                "不一致时会先询问是否继续。"
            )
            tags.addWidget(lang_tag)

        # 分卷压缩包：点一次「下载并安装」会自动逐卷下载并合并
        if patch.is_multipart:
            part_tag = QLabel(f"分卷 {len(patch.parts)} 卷", self)
            part_tag.setObjectName("patchTag")
            part_tag.setStyleSheet(
                "background:rgba(224,163,90,22); color:#e0a35a; border:1px solid rgba(224,163,90,80);"
            )
            part_tag.setToolTip(
                "该补丁是分卷压缩包。点一次「下载并安装」即可：程序会按顺序依次下载各卷，"
                "自动合并成一个完整的压缩包后再解压安装，无需手动下载拼包。"
            )
            tags.addWidget(part_tag)

        source_tag = QLabel(patch.source_label, self)
        source_tag.setObjectName("patchTag")
        if patch.is_netdisk:
            source_tag.setStyleSheet(
                "background:rgba(224,123,57,28); color:#e9a06b; border:1px solid rgba(224,123,57,120);"
            )
        elif patch.has_local:
            source_tag.setStyleSheet(
                "background:rgba(141,193,83,30); color:#a8d47f; border:1px solid rgba(141,193,83,110);"
            )
        else:
            source_tag.setStyleSheet(
                "background:rgba(143,184,214,22); color:#8fb8d6; border:1px solid rgba(143,184,214,80);"
            )
        tags.addWidget(source_tag)
        if not patch.enabled:
            disabled_tag = QLabel("已禁用", self)
            disabled_tag.setObjectName("patchTag")
            disabled_tag.setStyleSheet("background:#3a2a2a; color:#c98b8b; border:1px solid #6a4444;")
            tags.addWidget(disabled_tag)
        tags.addStretch(1)
        root.addLayout(tags)

        if patch.description:
            desc = QLabel(patch.description, self)
            desc.setObjectName("patchDesc")
            desc.setWordWrap(True)
            root.addWidget(desc)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.state_label = QLabel(_STATE_TEXT[PatchState.IDLE], self)
        self.state_label.setObjectName("patchState")
        self.state_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.state_label.setMinimumWidth(0)
        bottom.addWidget(self.state_label, 1)

        self.rollback_button = QPushButton("回滚", self)
        self.rollback_button.setObjectName("smallButton")
        self.rollback_button.setToolTip("把最近一次安装前的备份文件还原回去")
        self.rollback_button.hide()
        self.rollback_button.clicked.connect(lambda: self.rollbackClicked.emit(patch.id))
        bottom.addWidget(self.rollback_button)

        # 非直链来源（云盘 / 需登录领取的官网补丁页）：复制链接 + 打开下载来源
        self.netdisk_button = QPushButton("复制链接并打开下载页", self)
        self.netdisk_button.setObjectName("smallButton")
        self.netdisk_button.setMinimumWidth(120)
        self.netdisk_button.setToolTip(
            "把下载链接复制到剪贴板，并用默认浏览器打开资源页面（网盘分享页 / 官网下载页 / 文档页）；"
            "Archive.org 条目通常会自动解析直链下载，此按钮用于手动挑文件或回退"
        )
        self.netdisk_button.clicked.connect(lambda: self.netdiskClicked.emit(patch.id))
        self.netdisk_button.setVisible(patch.is_netdisk or patch.is_archive_item)
        bottom.addWidget(self.netdisk_button)

        if patch.is_netdisk:
            install_label = "选择文件并安装"
            install_tip = (
                "选中你在网盘 / 官网 / 金山文档下载好的补丁包，程序会先把它移动到 "
                "downloads/<APPID>/ 归档，再继续解压安装；"
                "若补丁带安装脚本，完成后请按日志栏的「下一步」提示手动运行"
            )
        elif patch.type.value == "installer":
            install_label = "下载并运行安装程序"
            install_tip = ""
        else:
            install_label = "安装补丁"
            install_tip = ""
        self.install_button = QPushButton(install_label, self)
        self.install_button.setObjectName("smallButton")
        self.install_button.setMinimumWidth(96)
        self.install_button.setToolTip(install_tip)
        self.install_button.setEnabled(patch.enabled)
        self.install_button.clicked.connect(lambda: self.installClicked.emit(patch.id))
        bottom.addWidget(self.install_button)
        root.addLayout(bottom)

    def refresh(self) -> None:
        state = self.patch.state
        self.state_label.setText(self.patch.message or _STATE_TEXT.get(state, ""))
        self.state_label.setStyleSheet(
            f"color: {_STATE_COLOR.get(state, '#8f98a0')}; font-size: 11px;"
        )
        busy = state in (PatchState.DOWNLOADING, PatchState.INSTALLING)
        if self.patch.is_netdisk:
            self.netdisk_button.setVisible(True)
            # 非直链来源：文件由用户点按钮后在对话框里选择，无需预填 localFile
            self.install_button.setEnabled(self.patch.enabled and not busy)
            self.install_button.setText("处理中…" if busy else "选择文件并安装")
        else:
            self.netdisk_button.setVisible(self.patch.is_archive_item)
            self.install_button.setEnabled(self.patch.enabled and not busy)
            self.install_button.setText("处理中…" if busy else
                                        ("下载并运行安装程序" if self.patch.type.value == "installer" else "安装补丁"))
        self.rollback_button.setVisible(bool(self._has_backup()))

    def _has_backup(self) -> bool:
        # 备份目录由主窗口在任务结束后注入
        return bool(getattr(self, "_backup_dir", None))

    def set_backup(self, path: Path | None) -> None:
        self._backup_dir = path
        self.refresh()
