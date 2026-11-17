"""Linux **体系内**的 UI 画像适配层（Linux-only，不做 Windows 兼容判断）。

用户约定：Windows 版 UI 是单独一套，SteamOS / Linux 版只需在 Linux 内部跨平台。
本模块不设计 Windows profile、不判断 Windows、不写 Windows 分支，只解决这些差异：

* 发行版       SteamOS(Arch) / Arch / Debian·Ubuntu / Fedora / Alpine / 通用
* 会话         gamescope 游戏模式 / 桌面模式 / 无显示
* 显示协议     Wayland / X11 / 未知
* 桌面环境     KDE Plasma / GNOME / gamescope / XFCE / 其他
* 分发形态     Flatpak / AppImage / PyInstaller 冻结 / 源码运行
* 屏幕         1280×800 掌机 / 1080p 外接 / 高分屏缩放
* 根文件系统   SteamOS 只读 / 可写

结构约定（用户选择「只加适配层，结构不动」）：**不改** ``src/ui/main_window.py``，
``SteamDeckWindow`` 继续继承共享主窗口；本模块只提供画像检测与把画像应用到窗口外观，
不复制业务代码、不重写一套独立 UI。

所有 Qt 调用都延迟到函数内部，构建链自检（无 PySide6 的 Windows 开发机）也能安全导入。
"""
from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "LinuxProfile", "detect_linux_profile", "preconfigure_qt",
    "apply_linux_profile", "profile_summary",
]


# --------------------------------------------------------------------- 基础探测
def _os_release() -> dict[str, str]:
    """读取 /etc/os-release；非 Linux 上文件不存在，直接返回空字典。"""
    data: dict[str, str] = {}
    try:
        text = Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return data
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip().upper()] = value.strip().strip('"').strip("'").lower()
    return data


def _dmi_product() -> str:
    try:
        return Path("/sys/class/dmi/id/product_name").read_text(
            encoding="utf-8", errors="ignore"
        ).strip().lower()
    except OSError:
        return ""


def _deck_marker() -> bool:
    """Steam Deck 硬件 / 会话标记（仅 Linux 体系用）。"""
    if os.environ.get("STEAM_DECK") or os.environ.get("STEAMOS_GAMESCOPE"):
        return True
    dmi = _dmi_product()
    return any(k in dmi for k in ("steam deck", "jupiter", "galileo"))


def _detect_distro() -> tuple[str, str, bool]:
    """返回 (发行版 id, 包管理家族, 是否 SteamOS)。"""
    rel = _os_release()
    ident = rel.get("ID", "")
    like = rel.get("ID_LIKE", "")
    variant = rel.get("VARIANT_ID", "")
    name = rel.get("NAME", "")
    haystack = " ".join((ident, like, variant, name, _dmi_product()))
    is_steamos = any(
        key in haystack
        for key in ("steamos", "steamdeck", "steam deck", "holo", "jupiter", "galileo")
    )
    if is_steamos:
        return "steamos", "arch", True
    if ident in ("arch", "manjaro", "endeavouros", "garuda", "cachyos") or "arch" in like:
        return ident or "arch", "arch", False
    if ident in ("debian", "ubuntu", "linuxmint", "pop", "kali") or "debian" in like:
        return ident or "debian", "debian", False
    if (ident in ("fedora", "nobara", "rhel", "centos", "bazzite")
            or "fedora" in like or "rhel" in like):
        return ident or "fedora", "fedora", False
    if "alpine" in ident or "alpine" in like:
        return ident or "alpine", "alpine", False
    return ident or "unknown", "unknown", False


def _detect_session() -> str:
    """game(gamescope 游戏模式) / desktop(桌面模式) / unknown。"""
    override = os.environ.get("STEAMPATCH_SESSION", "").strip().lower()
    if override in ("game", "gamescope", "gaming"):
        return "game"
    if override in ("desktop", "desktop-mode"):
        return "desktop"
    current = " ".join(
        os.environ.get(key, "")
        for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")
    ).lower()
    wayland = os.environ.get("WAYLAND_DISPLAY", "").lower()
    if "gamescope" in current or "gamescope" in wayland:
        return "game"
    if os.environ.get("STEAM_GAMESCOPE") or os.environ.get("STEAMOS_GAMESCOPE"):
        return "game"
    if os.environ.get("DISPLAY") or wayland:
        return "desktop"
    return "unknown"


def _detect_display_server() -> str:
    kind = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if kind in ("wayland", "x11"):
        return kind
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


def _detect_desktop_env(session: str) -> str:
    current = " ".join(
        os.environ.get(key, "")
        for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")
    ).lower()
    if "gamescope" in current:
        return "gamescope"
    if "kde" in current or "plasma" in current:
        return "kde"
    if "gnome" in current:
        return "gnome"
    if "xfce" in current or "xfwm" in current:
        return "xfce"
    if "cinnamon" in current:
        return "cinnamon"
    return "gamescope" if session == "game" else "unknown"


def _detect_packaging() -> str:
    """flatpak / appimage / snap / frozen / source。"""
    if os.environ.get("FLATPAK_ID") or Path("/.flatpak-info").is_file():
        return "flatpak"
    if os.environ.get("APPIMAGE") or os.environ.get("APPDIR"):
        return "appimage"
    if os.environ.get("SNAP"):
        return "snap"
    if getattr(sys, "frozen", False):
        return "frozen"
    return "source"


def _readonly_root() -> bool:
    """SteamOS 根文件系统只读判定；非 Linux 上 /proc/mounts 不存在，返回 False。"""
    try:
        for line in Path("/proc/mounts").read_text(
            encoding="utf-8", errors="ignore"
        ).splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[1] in ("/", "/usr"):
                if "ro" in parts[3].split(","):
                    return True
    except OSError:
        return False
    try:
        return (not os.access("/usr", os.W_OK)) and os.geteuid() != 0
    except (AttributeError, OSError):
        return False


def _screen_metrics(app: Any = None) -> tuple[int, int, float]:
    """优先用 Qt 的主屏可用区域；Qt 不可用时按掌机 / 桌面给默认值。"""
    try:
        from PySide6.QtGui import QGuiApplication
        instance = app if app is not None else QGuiApplication.instance()
        if instance is not None:
            screen = instance.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                if geo.width() > 0 and geo.height() > 0:
                    return geo.width(), geo.height(), float(screen.devicePixelRatio() or 1.0)
    except Exception:  # noqa: BLE001 - 无 PySide6 / 无显示服务时走默认值
        pass
    if _deck_marker() or _detect_distro()[2]:
        return 1280, 800, 1.0
    return 1920, 1080, 1.0


def _env_bool(name: str) -> bool | None:
    value = os.environ.get(name, "").strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return None


# --------------------------------------------------------------------- 画像对象
@dataclass(frozen=True)
class LinuxProfile:
    """Linux 体系内的一份运行画像；只读，便于日志与自检复现。"""

    distro: str
    distro_family: str
    is_steamos: bool
    session: str                 # game / desktop / unknown
    display_server: str          # wayland / x11 / unknown
    desktop_env: str             # kde / gnome / gamescope / xfce / ...
    packaging: str               # flatpak / appimage / snap / frozen / source
    readonly_root: bool
    width: int
    height: int
    scale: float
    touch_first: bool
    needs_fullscreen: bool
    qt_platform: str             # "" 表示让 Qt 自动选择平台插件

    @property
    def font_point_size(self) -> int:
        # 触控**不再放大字号**：在 1280 宽下 12pt 会把侧栏标题行撑出 78px，
        # 三档开关的文字直接被截断。点击目标由 QSS 的 min-height 保证，与字号无关。
        if self.width <= 1100:
            return 9
        return 10

    @property
    def compact(self) -> bool:
        return self.width <= 1366 or self.height <= 900

    def label(self) -> str:
        base = "SteamOS" if self.is_steamos else (
            self.distro.capitalize() if self.distro != "unknown" else "Linux"
        )
        bits = [base]
        bits.append({"game": "游戏模式", "desktop": "桌面模式",
                     "unknown": "无显示"}[self.session])
        bits.append({"wayland": "Wayland", "x11": "X11",
                     "unknown": "未知显示协议"}[self.display_server])
        env_label = {"kde": "KDE", "gnome": "GNOME", "xfce": "XFCE",
                     "cinnamon": "Cinnamon"}.get(self.desktop_env)
        if env_label:
            bits.append(env_label)
        if self.packaging in ("flatpak", "appimage", "snap"):
            bits.append(self.packaging.capitalize())
        return " · ".join(bits)

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["label"] = self.label()
        data["font_point_size"] = self.font_point_size
        data["compact"] = self.compact
        return data


def detect_linux_profile(app: Any = None) -> LinuxProfile:
    """检测当前 Linux 运行画像；允许在无 Qt / 无显示环境下安全降级。"""
    distro, family, is_steamos = _detect_distro()
    session = _detect_session()
    display = _detect_display_server()
    desktop = _detect_desktop_env(session)
    packaging = _detect_packaging()
    readonly = _readonly_root()
    width, height, scale = _screen_metrics(app)

    touch = _env_bool("STEAMPATCH_TOUCH")
    if touch is None:
        touch = is_steamos and (session == "game" or (width <= 1366 and height <= 900))

    fullscreen = _env_bool("STEAMPATCH_FULLSCREEN")
    if fullscreen is None:
        fullscreen = session == "game"

    # 不强制指定平台插件：Qt 6 在 Wayland 下会自选 wayland 插件；
    # 纯 X11 会话显式给 xcb，避免 gamescope/Xwayland 组合下挑错插件。
    if os.environ.get("STEAMPATCH_QPA_PLATFORM") or os.environ.get("QT_QPA_PLATFORM"):
        qt_platform = ""
    elif display == "x11":
        qt_platform = "xcb"
    else:
        qt_platform = ""

    return LinuxProfile(
        distro=distro, distro_family=family, is_steamos=is_steamos,
        session=session, display_server=display, desktop_env=desktop,
        packaging=packaging, readonly_root=readonly,
        width=width, height=height, scale=scale,
        touch_first=bool(touch), needs_fullscreen=bool(fullscreen),
        qt_platform=qt_platform,
    )


# --------------------------------------------------------------- Qt 预处理 / 应用
def _detect_qt_input_method() -> str:
    """探测本机可用的 Qt 输入法模块，找不到返回空串。

    只在 QT_IM_MODULE 完全没设时兜底；探测依据是插件文件真实存在，
    不猜、不覆盖用户选择。fcitx5 优先（Deck 社区常用），其次 ibus。
    """
    for name, so_name in (
        ("fcitx", "libfcitxplatforminputcontextplugin.so"),
        ("ibus", "libibusplatforminputcontextplugin.so"),
    ):
        # Qt5 / Qt6 / Debian 多架构 / Arch 常见路径全覆盖
        dirs = (
            "/usr/lib/qt/plugins/platforminputcontexts",
            "/usr/lib/qt6/plugins/platforminputcontexts",
            "/usr/lib/x86_64-linux-gnu/qt5/plugins/platforminputcontexts",
            "/usr/lib/x86_64-linux-gnu/qt6/plugins/platforminputcontexts",
        )
        for d in dirs:
            try:
                if (Path(d) / so_name).is_file():
                    return name
            except OSError:  # pragma: no cover - 非 POSIX / 权限异常
                continue
    return ""


def preconfigure_qt(profile: LinuxProfile | None = None) -> LinuxProfile:
    """在创建 QApplication **之前**设置好 Linux Qt 环境变量，返回画像。"""
    p = profile or detect_linux_profile()
    override = os.environ.get("STEAMPATCH_QPA_PLATFORM", "").strip()
    if override:
        os.environ.setdefault("QT_QPA_PLATFORM", override)
    elif p.qt_platform and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = p.qt_platform
    # 输入法模块：Qt 文本控件（搜索框、分享码输入框）在 Deck 上如果拿不到
    # 输入上下文就会「打不出中文」，表现为输入法起不来。项目自身从不指定，
    # 全靠会话继承；gamescope 下常常是空的。这里只做保守兜底：
    #   - 用户/会话已经设了 QT_IM_MODULE → 一律不动；
    #   - 否则探测到本机确实装了 fcitx5 / ibus 的 Qt 插件才补设，避免设错更糟。
    if not os.environ.get("QT_IM_MODULE"):
        im_module = _detect_qt_input_method()
        if im_module:
            os.environ["QT_IM_MODULE"] = im_module
    # Wayland 会话必须有 XDG_RUNTIME_DIR，否则 Qt 会退回 xcb 并报错
    if p.display_server == "wayland" and not os.environ.get("XDG_RUNTIME_DIR"):
        runtime = Path("/run/user")
        try:
            uid = os.getuid()
            candidate = runtime / str(uid)
            if candidate.is_dir():
                os.environ["XDG_RUNTIME_DIR"] = str(candidate)
        except AttributeError:  # pragma: no cover - 仅非 POSIX 环境
            pass
    return p


def apply_linux_profile(window: Any, profile: LinuxProfile) -> dict[str, Any]:
    """把画像应用到窗口外观：尺寸 / 最小尺寸 / 全屏 / 字体 / 触控滚动。

    只动外观，不动共享主窗口的业务逻辑与控件结构。
    """
    applied: dict[str, Any] = {"profile": profile.label()}
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QScroller
    except ImportError:
        applied["error"] = "PySide6 不可用，跳过外观适配"
        return applied

    # 尺寸：不超出可用区域，也不小于掌机最小可操作区域
    min_w = min(900, max(640, int(profile.width * 0.72)))
    min_h = min(560, max(420, int(profile.height * 0.70)))
    try:
        window.setMinimumSize(min_w, min_h)
        applied["minimum_size"] = f"{min_w}x{min_h}"
    except Exception:  # noqa: BLE001
        pass

    if profile.needs_fullscreen:
        try:
            window.showFullScreen()
            applied["fullscreen"] = True
        except Exception:  # noqa: BLE001
            applied["fullscreen"] = False
    else:
        # 以前把窗口上限写死成 1240×730，外接 1080p / 2K 屏也开不大，像是「分辨率不兼容」。
        # 改成按可用区域取比例，只保留一个宽松上限。
        width = min(1680, max(min_w, int(profile.width * 0.96)))
        height = min(1050, max(min_h, int(profile.height * 0.92)))
        try:
            window.resize(width, height)
            applied["size"] = f"{width}x{height}"
        except Exception:  # noqa: BLE001
            pass

    # 字体：掌机 / 触控下放大字号，桌面高分屏保持 9pt
    try:
        app = QApplication.instance()
        if app is not None:
            font = app.font()
            font.setPointSize(profile.font_point_size)
            app.setFont(font)
            applied["font_point_size"] = profile.font_point_size
    except Exception:  # noqa: BLE001
        pass

    # 触控：接受触摸事件 + 让滚动区域支持拖动惯性滚动
    if profile.touch_first:
        try:
            window.setAttribute(Qt.WA_AcceptTouchEvents, True)
            applied["touch_events"] = True
        except Exception:  # noqa: BLE001
            pass
        grabbed = 0
        try:
            for area in window.findChildren(QAbstractScrollArea):
                viewport = area.viewport()
                if viewport is not None:
                    QScroller.grabGesture(viewport, QScroller.LeftMouseButtonGesture)
                    grabbed += 1
        except Exception:  # noqa: BLE001
            pass
        applied["kinetic_scroll_areas"] = grabbed
    return applied


def profile_summary(profile: LinuxProfile) -> str:
    """给启动日志用的一行描述。"""
    extras = []
    if profile.readonly_root:
        extras.append("只读根文件系统")
    if profile.packaging in ("flatpak", "appimage", "snap"):
        extras.append(f"{profile.packaging} 沙箱")
    tail = ("；" + "、".join(extras)) if extras else ""
    return (f"{profile.label()}，{profile.width}×{profile.height} "
            f"@ {profile.scale:g}x，字号 {profile.font_point_size}pt"
            f"{tail}")
