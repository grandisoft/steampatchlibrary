"""依赖自动安装（只在 Linux / SteamOS 运行时生效，纯标准库、无第三方 import）。

用户要求「如果需要依赖，则会自动安装」。分两层：

1. **Python 包**：源码运行缺 PySide6 / requests / py7zr / PySocks / certifi 时，
   自动建 ``steamos/.venv`` 装 ``requirements.txt``，再用新解释器重启本进程
   （只重启一次，用环境变量防循环）。冻结版依赖已随程序附带，跳过。
2. **Linux 系统依赖**：7-Zip、Noto CJK 字体、xdg-open、wl-copy/xclip、Qt xcb 库。
   按发行版包管理器（pacman / apt / dnf / zypper / apk）用 ``sudo -n`` 非交互安装；
   SteamOS 只读根文件系统先临时 ``steamos-readonly disable``，装完恢复。
   装不了就下载官方 Linux 静态版 7zzs 到 ``~/.local/bin``；都失败只记录提示，
   **绝不阻塞主程序启动**。

范围说明：这里没有 Windows 兼容分支——非 Linux 环境直接跳过（构建自检用）。
Windows 版依赖由根目录 ``requirements.txt`` / ``build.py`` 自行管理。

手动使用：
    python -m steamos.deps --check      # 只检查不安装，输出 JSON 报告
    python -m steamos.deps              # 立即补齐缺失依赖，输出 JSON 报告
"""
from __future__ import annotations

import argparse
import ctypes.util
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REQUIREMENTS = HERE / "requirements.txt"
VENV = HERE / ".venv"
USER_BIN = Path.home() / ".local" / "bin"

BOOTSTRAP_FLAG = "STEAMPATCH_DEPS_BOOTSTRAPPED"
DISABLE_FLAG = "STEAMPATCH_NO_AUTO_DEPS"
SUDO_FLAG = "STEAMPATCH_NO_SUDO"

PY_MODULES: dict[str, str] = {
    "PySide6": "PySide6>=6.8,<7",
    "requests": "requests>=2.31",
    "py7zr": "py7zr>=0.20",
    "socks": "PySocks>=1.7.1",
    "certifi": "certifi>=2023.7.22",
}

SEVENZIP_NAMES = ("7zzs", "7zz", "7z", "7za", "7zr")
SEVENZIP_PAGE = "https://www.7-zip.org/download.html"
#: 7-Zip 26 起新版只挂在 GitHub Releases，站内 /a/ 只剩老版本（实测 2301 还能下，
#: 2500/2409 都已 404）。下载页抓不到时用这条兜底。
SEVENZIP_FALLBACKS = (
    "https://www.7-zip.org/a/7z2301-linux-x64.tar.xz",
    "https://github.com/ip7z/7zip/releases/download/26.06/7z2606-linux-x64.tar.xz",
)

# 各发行版家族的系统包名（Linux 体系内跨平台，不含 Windows）
PM_TABLE: dict[str, dict[str, Any]] = {
    "pacman": {
        "install": ["pacman", "-S", "--noconfirm", "--needed"],
        "p7zip": ["p7zip"],
        "fonts": ["noto-fonts-cjk"],
        "clipboard": ["wl-clipboard", "xclip"],
        "xdg": ["xdg-utils"],
        "qt_xcb": ["libxcb", "libxkbcommon-x11"],
    },
    "apt": {
        "install": ["apt-get", "install", "-y", "--no-install-recommends"],
        "p7zip": ["p7zip-full"],
        "fonts": ["fonts-noto-cjk"],
        "clipboard": ["wl-clipboard", "xclip"],
        "xdg": ["xdg-utils"],
        "qt_xcb": ["libxcb-cursor0", "libxcb-xinerama0", "libxkbcommon-x11-0"],
    },
    "dnf": {
        "install": ["dnf", "install", "-y"],
        "p7zip": ["p7zip"],
        "fonts": ["google-noto-sans-cjk-fonts"],
        "clipboard": ["wl-clipboard", "xclip"],
        "xdg": ["xdg-utils"],
        "qt_xcb": ["libxcb", "libxkbcommon-x11"],
    },
    "zypper": {
        "install": ["zypper", "--non-interactive", "install"],
        "p7zip": ["p7zip"],
        "fonts": ["noto-sans-cjk-fonts"],
        "clipboard": ["wl-clipboard", "xclip"],
        "xdg": ["xdg-utils"],
        "qt_xcb": ["libxcb1", "libxkbcommon-x11-0"],
    },
    "apk": {
        "install": ["apk", "add", "--no-cache"],
        "p7zip": ["p7zip"],
        "fonts": ["font-noto-cjk"],
        "clipboard": ["wl-clipboard", "xclip"],
        "xdg": ["xdg-utils"],
        "qt_xcb": ["libxcb", "libxkbcommon-x11"],
    },
}

LogFn = Callable[[str], None]


# ------------------------------------------------------------------ 通用小工具
def _is_linux() -> bool:
    return sys.platform.startswith("linux")


def _disabled() -> bool:
    return os.environ.get(DISABLE_FLAG, "").strip().lower() in ("1", "true", "yes")


def _run(cmd: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    """永不抛异常、永不交互、永不使用 shell=True。"""
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))


def _tail(proc: subprocess.CompletedProcess, limit: int = 160) -> str:
    text = (proc.stderr or proc.stdout or "").strip().replace("\n", " ")
    return text[-limit:]


def _root_prefix() -> list[str] | None:
    """返回提权前缀；不能用 sudo -n 时返回 None（只给提示，不弹密码框）。"""
    if os.environ.get(SUDO_FLAG, "").strip().lower() in ("1", "true", "yes"):
        return None
    try:
        if os.geteuid() == 0:
            return []
    except AttributeError:  # pragma: no cover - 非 POSIX
        return None
    sudo = shutil.which("sudo")
    return [sudo, "-n"] if sudo else None


def _is_steamos() -> bool:
    try:
        text = Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False
    return any(k in text for k in ("steamos", "steamdeck", "holo"))


def _readonly_root() -> bool:
    """根文件系统是否只读。

    SteamOS 是 ``/usr`` 只读、``/`` 可写，只看 ``/`` 会判成「可写」，
    于是 pacman 安装必然失败、退化成手动提示。所以和
    ``steamos/ui/linux_profile.py::_readonly_root`` 保持同一口径：两处都看。
    """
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


def _package_manager() -> str:
    for manager in ("pacman", "apt-get", "dnf", "zypper", "apk"):
        if shutil.which(manager):
            return {"apt-get": "apt"}.get(manager, manager)
    return "unknown"


def _add_user_bin_to_path() -> None:
    current = os.environ.get("PATH", "")
    if str(USER_BIN) not in current.split(os.pathsep):
        os.environ["PATH"] = f"{USER_BIN}{os.pathsep}{current}"


# ------------------------------------------------------------- Python 依赖自动装
def missing_python_modules() -> list[str]:
    missing: list[str] = []
    for module, spec in PY_MODULES.items():
        try:
            if importlib.util.find_spec(module) is None:
                missing.append(spec)
        except (ImportError, ValueError):
            missing.append(spec)
    return missing


def ensure_python_dependencies(reexec: bool = True) -> dict[str, Any]:
    """缺 Python 包时建 venv 安装，并用新解释器重启一次（仅源码运行）。"""
    if not _is_linux():
        return {"action": "skipped", "detail": "非 Linux 环境，依赖自动安装只服务 SteamOS/Linux"}
    if getattr(sys, "frozen", False):
        return {"action": "bundled", "detail": "冻结版依赖已随程序附带"}
    if _disabled():
        return {"action": "disabled", "detail": f"{DISABLE_FLAG}=1"}

    missing = missing_python_modules()
    if not missing:
        return {"action": "none", "installed": [], "detail": "Python 依赖齐全"}

    python = VENV / "bin" / "python"
    if not (VENV / "pyvenv.cfg").is_file():
        created = _run([sys.executable, "-m", "venv", str(VENV)], timeout=240)
        if created.returncode != 0:
            return {"action": "failed", "missing": missing,
                    "detail": f"无法创建 venv：{_tail(created)}"}
    if not python.is_file():
        return {"action": "failed", "missing": missing,
                "detail": f"venv 解释器不存在：{python}"}

    _run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
          "--upgrade", "pip"], timeout=300)
    installed = _run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                      "-r", str(REQUIREMENTS)], timeout=900)
    result: dict[str, Any] = {
        "action": "installed" if installed.returncode == 0 else "failed",
        "missing": missing,
        "venv": str(VENV),
        "detail": ("已安装 steamos/requirements.txt" if installed.returncode == 0
                   else f"pip 安装失败：{_tail(installed)}"),
    }
    # 用装好依赖的解释器重新执行入口，避免当前进程继续 import 失败的 PySide6
    if (reexec and installed.returncode == 0
            and os.environ.get(BOOTSTRAP_FLAG) != "1"):
        env = dict(os.environ)
        env[BOOTSTRAP_FLAG] = "1"
        entry = str(HERE / "main.py")
        os.execve(str(python), [str(python), entry, *sys.argv[1:]], env)
    return result


# --------------------------------------------------------------- 系统依赖探测
def _bundled_bin_dirs() -> list[Path]:
    """冻结版随包 7-Zip 的候选目录。

    onedir 的 ``sys._MEIPASS`` 是「<程序目录>/_internal」，而 build_steamos.py 把
    7-Zip 放在 exe 同级的 ``bin/``；onefile 则在 ``_MEIPASS/bin``。两个位置都要查，
    否则 tar.gz / 目录版永远找不到随包的 7-Zip，会白跑一次包管理器再联网下载。
    """
    if not getattr(sys, "frozen", False):
        return []
    dirs: list[Path] = []
    try:
        dirs.append(Path(sys.executable).resolve().parent / "bin")
    except OSError:
        pass
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        dirs.append(Path(meipass) / "bin")
    return dirs


def _has_7zip() -> Path | None:
    # 冻结版优先用随包带的 bin/
    for bundled in _bundled_bin_dirs():
        for name in SEVENZIP_NAMES:
            candidate = bundled / name
            if candidate.is_file():
                return candidate
    _add_user_bin_to_path()
    for name in SEVENZIP_NAMES:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _has_xdg_open() -> bool:
    return shutil.which("xdg-open") is not None or shutil.which("gio") is not None


def _has_clipboard_tool() -> bool:
    return any(shutil.which(name) for name in ("wl-copy", "xclip", "xsel"))


def _has_cjk_fonts() -> bool:
    fc_list = shutil.which("fc-list")
    if not fc_list:
        return True  # 无法判断时不阻塞，Qt 字体链会回退
    proc = _run([fc_list, ":lang=zh", "family"], timeout=20)
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _has_qt_xcb_libs() -> bool:
    # PySide6 wheel 自带 Qt 平台插件，但 xcb 插件还依赖若干系统 xcb 库
    return bool(ctypes.util.find_library("xcb")
                and ctypes.util.find_library("xkbcommon-x11"))


def system_check() -> dict[str, Any]:
    """只读检查，供 --check 与后台安装判定使用。"""
    sevenzip = _has_7zip()
    return {
        "manager": _package_manager(),
        "readonly_root": _readonly_root(),
        "is_steamos": _is_steamos(),
        "python_modules_missing": missing_python_modules(),
        "tools": {
            "7zip": str(sevenzip) if sevenzip else None,
            "xdg_open": _has_xdg_open(),
            "clipboard_tool": _has_clipboard_tool(),
            "cjk_fonts": _has_cjk_fonts(),
            "qt_xcb_libs": _has_qt_xcb_libs(),
        },
    }


# --------------------------------------------------------------- 系统依赖自动装
def _install_packages(manager: str, groups: list[str]) -> dict[str, Any]:
    info = PM_TABLE.get(manager)
    if not info:
        return {"status": "hint", "detail": "未识别的 Linux 包管理器，请手动安装对应依赖"}
    packages: list[str] = []
    for group in groups:
        packages.extend(info.get(group, []))
    if not packages:
        return {"status": "none", "detail": "无需安装"}

    root = _root_prefix()
    if root is None:
        return {"status": "hint",
                "detail": f"无免密 sudo，请手动安装：{' '.join(packages)}"}

    readonly_disabled = False
    if _readonly_root():
        toggled = _run(root + ["steamos-readonly", "disable"], timeout=120)
        if toggled.returncode != 0:
            return {"status": "hint",
                    "detail": (f"SteamOS 只读根文件系统无法解除，请先在桌面模式执行 "
                               f"`sudo steamos-readonly disable` 后安装：{' '.join(packages)}")}
        readonly_disabled = True

    proc = subprocess.CompletedProcess([], 127, "", "未执行")
    try:
        proc = _run(root + info["install"] + packages, timeout=600)
    finally:
        if readonly_disabled:
            _run(root + ["steamos-readonly", "enable"], timeout=120)

    if proc.returncode == 0:
        return {"status": "installed", "packages": packages,
                "detail": f"已自动安装：{' '.join(packages)}"}
    return {"status": "hint", "packages": packages,
            "detail": f"自动安装未成功（{_tail(proc)}），请手动安装：{' '.join(packages)}"}


def ensure_system_dependencies() -> dict[str, Any]:
    """按 Linux 发行版自动补齐系统工具；失败只返回提示，不抛异常。"""
    if not _is_linux():
        return {"enabled": False, "detail": "非 Linux 环境，跳过系统依赖安装"}
    if _disabled():
        return {"enabled": False, "detail": f"{DISABLE_FLAG}=1"}
    # Flatpak / AppImage 沙箱里改宿主系统既不可行也不安全：只给提示，
    # 让沙箱自带的运行时（Flatpak 平台、AppImage 内打包的依赖）负责。
    sandbox = os.environ.get("FLATPAK_ID") or os.environ.get("APPIMAGE")
    if sandbox:
        return {"enabled": False, "manager": "sandbox",
                "detail": f"{sandbox} 沙箱内不改动宿主系统；缺工具请在沙箱运行时内补齐"}

    before = system_check()
    manager = before["manager"]
    wanted: dict[str, list[str]] = {}
    if not before["tools"]["xdg_open"]:
        wanted["xdg"] = ["xdg"]
    if not before["tools"]["clipboard_tool"]:
        wanted["clipboard"] = ["clipboard"]
    if not before["tools"]["cjk_fonts"]:
        wanted["cjk_fonts"] = ["fonts"]
    if not before["tools"]["qt_xcb_libs"]:
        wanted["qt_xcb_libs"] = ["qt_xcb"]

    groups: dict[str, Any] = {}
    if wanted:
        combined = _install_packages(manager, [g for gs in wanted.values() for g in gs])
        for name in wanted:
            groups[name] = dict(combined)
    else:
        groups["all"] = {"status": "ok", "detail": "系统工具齐全，无需安装"}

    after = system_check()
    return {
        "enabled": True, "manager": manager,
        "readonly_root": before["readonly_root"],
        "groups": groups,
        "tools_before": before["tools"], "tools_after": after["tools"],
    }


def ensure_fonts_and_clipboard_tools() -> dict[str, Any]:
    """薄封装：只关心字体与剪贴板工具（供外部单独调用 / 自检）。"""
    if not _is_linux():
        return {"enabled": False, "fonts": None, "clipboard": None}
    result = ensure_system_dependencies()
    before = result.get("tools_before", {})
    after = result.get("tools_after", {})
    return {
        "enabled": True,
        "fonts": {"before": before.get("cjk_fonts"), "after": after.get("cjk_fonts"),
                  "detail": result.get("groups", {}).get("cjk_fonts", {}).get("detail", "已具备")},
        "clipboard": {"before": before.get("clipboard_tool"),
                      "after": after.get("clipboard_tool"),
                      "detail": result.get("groups", {}).get("clipboard", {}).get("detail", "已具备")},
    }


# ------------------------------------------------------------ 7-Zip 兜底自动装
def _candidate_7zip_urls() -> list[str]:
    """按优先级列出可下载的 Linux 静态版 7-Zip。

    下载页里新版是 GitHub Releases 的**绝对链接**，只有老版本才是站内
    ``a/7zXXXX-linux-x64.tar.xz``。以前是「抓到文件名再拼 /a/」，新版必然 404
    （实测 7z2606 拼出来就是 Not Found），所以这里按 href 原样解析。
    """
    urls: list[str] = []
    override = os.environ.get("STEAMPATCH_7Z_URL", "").strip()
    if override:
        urls.append(override)
    try:
        with urllib.request.urlopen(SEVENZIP_PAGE, timeout=10) as response:
            page = response.read(2_000_000).decode("utf-8", "ignore")
        for href in re.findall(r'href="([^"]*7z\d{4}-linux-x64\.tar\.xz)"', page):
            absolute = urllib.parse.urljoin(SEVENZIP_PAGE, href)
            if absolute not in urls:
                urls.append(absolute)
    except Exception:  # noqa: BLE001 - 离线时只用已知兜底
        pass
    for fallback in SEVENZIP_FALLBACKS:
        if fallback not in urls:
            urls.append(fallback)
    return urls


def _resolve_7zip_url() -> str:
    """首选下载地址（保留给需要单值的调用方）。"""
    return _candidate_7zip_urls()[0]


def _download_static_7zip() -> Path | None:
    """下载官方 Linux 静态版 7zzs 到 ~/.local/bin（无 root 也能用）。

    候选地址逐个试：GitHub 上的最新版在国内常被拦，站内 /a/ 的老版本往往还能下。
    """
    for url in _candidate_7zip_urls():
        binary = _fetch_7zzs(url)
        if not binary:
            continue
        try:
            USER_BIN.mkdir(parents=True, exist_ok=True)
            dest = USER_BIN / "7zzs"
            dest.write_bytes(binary)
            dest.chmod(dest.stat().st_mode | 0o111)
            _add_user_bin_to_path()
            return dest
        except OSError:
            continue
    return None


def _fetch_7zzs(url: str) -> bytes | None:
    """从一个地址取 7zzs/7zz 的可执行内容；失败返回 None。"""
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            payload = response.read()
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "7z-linux.tar.xz"
            archive.write_bytes(payload)
            with tarfile.open(archive, "r:xz") as tar:
                # 优先 7zzs（静态链接，SteamOS 上不依赖系统库）；7zz 是动态版，仅兜底
                members = [m for m in tar.getmembers()
                           if m.isfile() and Path(m.name).name in ("7zzs", "7zz")]
                members.sort(key=lambda m: 0 if Path(m.name).name == "7zzs" else 1)
                member = members[0] if members else None
                if member is None:
                    return None
                handle = tar.extractfile(member)
                return handle.read() if handle is not None else None
    except Exception:  # noqa: BLE001 - 离线 / 404 / 被代理拦截都只换下一个地址
        return None


def ensure_7zip() -> Path | None:
    """随包 → PATH → 包管理器装 p7zip → 下载官方静态版，四级兜底。"""
    found = _has_7zip()
    if found:
        return found
    if not _is_linux() or _disabled():
        return None

    if _is_linux():
        # AppImage / Flatpak 沙箱内不改宿主系统：直接走用户目录静态版
        sandbox = (os.environ.get("APPIMAGE") or os.environ.get("APPDIR")
                   or os.environ.get("FLATPAK_ID"))
        if not sandbox:
            manager = _package_manager()
            if not _readonly_root() or _root_prefix() is not None:
                _install_packages(manager, ["p7zip"])
            found = _has_7zip()
            if found:
                return found
    return _download_static_7zip()


# ------------------------------------------------------------------ 编排 / 日志
def bootstrap(reexec_python: bool = False, install_system: bool = True) -> dict[str, Any]:
    """完整同步引导；供 CLI 与后台线程调用，绝不抛异常。"""
    if not _is_linux():
        return {"enabled": False, "detail": "非 Linux 环境，依赖自动安装只服务 SteamOS/Linux"}
    if _disabled():
        return {"enabled": False, "detail": f"{DISABLE_FLAG}=1"}

    out: dict[str, Any] = {"enabled": True}
    try:
        out["python"] = ensure_python_dependencies(reexec=reexec_python)
    except Exception as exc:  # noqa: BLE001
        out["python"] = {"action": "failed", "detail": f"{type(exc).__name__}: {exc}"}
    try:
        sevenzip = ensure_7zip()
        out["7zip"] = {"path": str(sevenzip) if sevenzip else None,
                       "status": "ready" if sevenzip else "hint",
                       "detail": ("7-Zip 可用" if sevenzip else
                                  "未能自动安装 7-Zip；RAR 补丁需在桌面模式装 p7zip")}
    except Exception as exc:  # noqa: BLE001
        out["7zip"] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
    if install_system:
        try:
            out["system"] = ensure_system_dependencies()
        except Exception as exc:  # noqa: BLE001
            out["system"] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
    return out


def summarize(result: dict[str, Any]) -> str:
    """把 bootstrap 结果压成一行，供启动日志输出。"""
    if not result.get("enabled"):
        return f"依赖自动安装未启用（{result.get('detail', '')}）"
    python_action = result.get("python", {}).get("action", "?")
    sevenzip = result.get("7zip", {})
    system = result.get("system", {})
    hints: list[str] = []
    for group in system.get("groups", {}).values():
        if isinstance(group, dict) and group.get("status") in ("hint", "failed"):
            hints.append(str(group.get("detail", ""))[:80])
    if sevenzip.get("status") == "hint":
        hints.append(str(sevenzip.get("detail", "")))
    bits = [f"Python={python_action}", f"7-Zip={sevenzip.get('status', '?')}"]
    if hints:
        bits.append(f"{len(hints)} 项需手动处理")
    return "依赖自动引导：" + "，".join(bits) + ("；" + "；".join(hints[:2]) if hints else "")


class BootstrapJob:
    """后台安装任务；主线程通过 done/result 轮询，避免跨线程操作 Qt 控件。"""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: dict[str, Any] = {}
        self.thread: threading.Thread | None = None

    def start(self) -> "BootstrapJob":
        def worker() -> None:
            try:
                self.result = bootstrap(reexec_python=False, install_system=True)
            except Exception as exc:  # noqa: BLE001
                self.result = {"enabled": True,
                               "detail": f"{type(exc).__name__}: {exc}"}
            finally:
                self.done.set()

        self.thread = threading.Thread(target=worker, name="steamos-deps", daemon=True)
        self.thread.start()
        return self


def start_background_bootstrap() -> BootstrapJob:
    """立即返回，不阻塞 UI 启动；非 Linux 环境返回一个已完成的空任务。"""
    if not _is_linux() or _disabled():
        job = BootstrapJob()
        job.result = {"enabled": False, "detail": "非 Linux 环境 / 已禁用"}
        job.done.set()
        return job
    return BootstrapJob().start()


def check() -> dict[str, Any]:
    """只读检查（CI / 手动排障用），不安装任何东西。"""
    from steamos.ui.linux_profile import detect_linux_profile
    return {
        "linux": _is_linux(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "disabled": _disabled(),
        "requirements": str(REQUIREMENTS),
        "system": system_check(),
        "profile": detect_linux_profile().as_dict(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="SteamOS/Linux 依赖自动安装")
    parser.add_argument("--check", action="store_true", help="只检查不安装")
    parser.add_argument("--install", action="store_true", help="立即安装缺失依赖（默认）")
    args = parser.parse_args()
    report = check() if args.check else bootstrap(reexec_python=False)
    print(json.dumps(report, ensure_ascii=False, indent=2))
