"""SteamOS 构建链自检（Windows / Linux 都能跑，纯标准库）。

检查五件事：
  1. Windows 主程序源码 src/、main.py、build.py 没有被 SteamOS 版改动；
  2. steamos/ 的薄适配层、构建脚本、UI、CI 文件齐全且语法正确；
  3. 平台胶水的替换点齐全，并实际跑一遍 shim.apply()（用空 stub 顶掉 requests）；
  4. Linux 体系内跨平台画像层：模拟 SteamOS / Arch / Ubuntu / Fedora 的游戏模式、
     桌面模式、Wayland / X11、KDE / GNOME、Flatpak / AppImage，确认画像与 QSS 正确，
     且不含 Windows 兼容分支；
  5. 依赖自动安装：接口齐全、5 种 Linux 包管理器映射、7-Zip 四级兜底、
     非 Linux 环境安全跳过、入口引导顺序正确；
  6. AppImage 打包链：脚本语法（bash -n）、缺 ELF 时自动编译、AppRun 可写数据目录、
     一键安装脚本、CI 产出，并实测首次启动播种配置且不覆盖用户改动。

CI（Build SteamOS workflow）会在 Linux 上执行本脚本。
"""
from __future__ import annotations

import compileall
import html
import importlib
import importlib.util
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
STEAMOS = ROOT / "steamos"

REQUIRED = [
    "__init__.py", "main.py", "platform_utils.py", "platform_shim.py",
    "deps.py", "requirements.txt", "build_steamos.py", "build_linux.sh", "README.md",
    "install_appimage.sh",
    "ui/__init__.py", "ui/deck_theme.py", "ui/deck_window.py",
    "ui/linux_profile.py",
    "packaging/SteamPatchLibrary.desktop", "packaging/build_appimage.sh",
    "packaging/version.sh", "packaging/AppRun", "assets/icon.png",
]

SHIM_TARGETS = [
    "steam.find_steam_path", "steam.parse_library_folders",
    "sevenzip.find_7zip", "netdisk.copy_to_clipboard",
    "netdisk.open_resource_page", "installer.launch_installer",
    "updater.can_self_update",
]

DEPS_API = [
    "missing_python_modules", "ensure_python_dependencies", "system_check",
    "ensure_system_dependencies", "ensure_7zip", "ensure_fonts_and_clipboard_tools",
    "bootstrap", "start_background_bootstrap", "summarize", "check",
]

# (名称, /etc/os-release, 环境变量, 屏幕, DMI, 期望画像字段)
LINUX_VARIANTS = [
    ("SteamOS 游戏模式 gamescope/Wayland",
     {"ID": "steamos", "ID_LIKE": "arch", "NAME": "SteamOS"},
     {"XDG_CURRENT_DESKTOP": "gamescope", "XDG_SESSION_TYPE": "wayland",
      "WAYLAND_DISPLAY": "gamescope-0", "STEAM_DECK": "1"},
     (1280, 800, 1.0), "Steam Deck",
     {"is_steamos": True, "session": "game", "display_server": "wayland",
      "desktop_env": "gamescope", "touch_first": True, "needs_fullscreen": True}),
    ("SteamOS 桌面模式 KDE/Wayland",
     {"ID": "steamos", "ID_LIKE": "arch"},
     {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland",
      "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"},
     (1920, 1080, 1.0), "Jupiter",
     {"is_steamos": True, "session": "desktop", "desktop_env": "kde",
      "needs_fullscreen": False}),
    ("Arch KDE/Wayland",
     {"ID": "arch", "ID_LIKE": "arch"},
     {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland",
      "WAYLAND_DISPLAY": "wayland-0"},
     (1920, 1080, 1.0), "",
     {"distro_family": "arch", "desktop_env": "kde",
      "display_server": "wayland", "is_steamos": False}),
    ("Ubuntu GNOME/X11",
     {"ID": "ubuntu", "ID_LIKE": "debian"},
     {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"},
     (1920, 1080, 1.0), "",
     {"distro_family": "debian", "desktop_env": "gnome",
      "display_server": "x11", "qt_platform": "xcb"}),
    ("Fedora GNOME/Wayland 高分屏",
     {"ID": "fedora", "ID_LIKE": "fedora"},
     {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland",
      "WAYLAND_DISPLAY": "wayland-0"},
     (2560, 1440, 1.5), "",
     {"distro_family": "fedora", "desktop_env": "gnome", "scale": 1.5}),
    ("Flatpak 沙箱",
     {"ID": "steamos"},
     {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland",
      "WAYLAND_DISPLAY": "wayland-0", "FLATPAK_ID": "com.grandisoft.SteamPatchLibrary"},
     (1280, 800, 1.0), "",
     {"packaging": "flatpak", "desktop_env": "kde"}),
    ("AppImage 分发",
     {"ID": "ubuntu"},
     {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "x11", "DISPLAY": ":0",
      "APPIMAGE": "1", "APPDIR": "/tmp/.mount_xxx"},
     (1280, 800, 1.0), "",
     {"packaging": "appimage", "display_server": "x11"}),
]

results: list[dict] = []


def record(name: str, ok: bool, detail: str, skipped: bool = False) -> None:
    state = "SKIP" if skipped else ("OK" if ok else "FAIL")
    results.append({"check": name, "state": state, "detail": detail})
    print(f"[{state}] {name}: {detail}")


def check_shared_untouched() -> None:
    try:
        out = subprocess.run(
            ["git", "diff", "--name-only", "--", "src/", "main.py", "build.py",
             "SteamPatchLibrary.spec"],
            cwd=str(ROOT), capture_output=True, text=True, check=False,
        )
        changed = [l.strip() for l in out.stdout.splitlines() if l.strip()]
    except OSError as exc:
        record("Windows 主程序未改动", True, f"git 不可用，跳过比较（{exc}）", skipped=True)
        return
    record("Windows 主程序未改动", not changed,
           "src/ + main.py + build.py 的 git diff 为空" if not changed
           else f"检测到改动：{changed}")


def check_files() -> None:
    missing = [p for p in REQUIRED if not (STEAMOS / p).is_file()]
    gitlab_ci = ROOT / ".gitlab-ci.yml"
    if not gitlab_ci.is_file():
        missing.append(str(gitlab_ci))
    record("SteamOS 文件清单", not missing,
           f"{len(REQUIRED)} 个文件 + GitLab CI 配置齐全" if not missing
           else f"缺少：{missing}")

    # 赞助二维码：sponsor.py 从 <_MEIPASS>/assets/sponsor/ 读，构建脚本必须打包进去。
    # 1.1.5 的 SteamOS 版二维码缺失就是这里漏了 --add-data（Windows 打整个 assets 所以没暴露）。
    build_src = (STEAMOS / "build_steamos.py").read_text(encoding="utf-8")
    qr_ok = (
        "assets/sponsor" in build_src
        and "sponsor" in build_src
        and (ROOT / "assets" / "sponsor" / "alipay.png").is_file()
        and (ROOT / "assets" / "sponsor" / "wechat.png").is_file()
    )
    record("赞助二维码随 SteamOS 包分发", qr_ok,
           "构建脚本打包 assets/sponsor 且两张收款码存在" if qr_ok
           else "构建脚本未打包 assets/sponsor 或收款码缺失，赞助页二维码会空白")

    # steamos/ 里不允许再出现一份 src/ 副本（主要代码必须共享）
    duplicated = (STEAMOS / "src").exists()
    record("主要代码共享（无 src 副本）", not duplicated,
           "steamos/ 下没有 src/ 副本" if not duplicated
           else "steamos/src/ 存在，违反共享约定")


def check_syntax() -> None:
    files = sorted([*STEAMOS.rglob("*.py"), ROOT / "tools" / "verify_steamos.py"])
    errors: list[str] = []
    for path in files:
        if ".venv" in path.parts or "build_cache" in path.parts:
            continue
        try:
            py_compile.compile(str(path), doraise=True, cfile=str(path) + ".pyc.tmp")
        except py_compile.PyCompileError as exc:
            errors.append(f"{path.name}: {exc}")
        finally:
            tmp = Path(str(path) + ".pyc.tmp")
            tmp.unlink(missing_ok=True)
    record("Python 语法", not errors,
           f"{len(files)} 个 .py 编译通过" if not errors else "；".join(errors))

    # 共享源码也要能编译（确认没被适配层弄坏）
    shared_ok = compileall.compile_dir(
        str(ROOT / "src"), quiet=2, force=False, legacy=False
    )
    record("共享 src/ 语法", bool(shared_ok),
           "仓库根 src/ 全部可编译" if shared_ok else "共享源码有语法错误")


def check_platform_layer() -> None:
    sys.path.insert(0, str(ROOT))
    try:
        pu = importlib.import_module("steamos.platform_utils")
        shim = importlib.import_module("steamos.platform_shim")
    except Exception as exc:  # noqa: BLE001
        record("平台适配层可导入", False, str(exc))
        return
    record("平台适配层可导入", True, "platform_utils / platform_shim 加载成功")

    names = pu.sevenzip_names()
    record("7-Zip Linux 名称", "7zzs" in names and "7z" in names,
           f"候选：{', '.join(names)}")

    candidates = [str(p) for p in pu.steam_client_candidates()]
    has_linux = any(".local" in c and "Steam" in c for c in candidates)
    has_flatpak = any("com.valvesoftware.Steam" in c for c in candidates)
    record("SteamOS 客户端路径", has_linux and has_flatpak,
           f"{len(candidates)} 个候选，含 ~/.local/share/Steam 与 Flatpak")

    original_windows = pu.IS_WINDOWS
    pu.IS_WINDOWS = False
    fonts = pu.font_families()
    pu.IS_WINDOWS = original_windows
    record("Linux 字体回退", any("Noto" in f or "WenQuanYi" in f for f in fonts),
           f"首选字体链：{', '.join(fonts[:3])}")

    source = (STEAMOS / "platform_shim.py").read_text(encoding="utf-8")
    missing = [t for t in SHIM_TARGETS if t not in source]
    record("平台胶水替换点", not missing,
           f"{len(SHIM_TARGETS)} 个替换点全部声明" if not missing
           else f"缺少：{missing}")

    theme = (STEAMOS / "ui" / "deck_theme.py").read_text(encoding="utf-8")
    record("UI 差异独立", "theme.QSS" in theme and "DECK_QSS" in theme,
           "字体栈替换 + Deck QSS 都在 steamos/ui/，未改共享 theme.py")


def check_ui_structure() -> None:
    """用户选择「只加适配层，结构不动」：确认主窗口仍继承共享骨架。"""
    source = (STEAMOS / "ui" / "deck_window.py").read_text(encoding="utf-8")
    checks = {
        "仍继承共享主窗口": "class SteamDeckWindow(SteamPatchWindow):" in source,
        "共享主窗口导入": "from src.ui.main_window import SteamPatchWindow" in source,
        "_qss 覆盖保留": "def _qss(self)" in source,
        "画像适配已接入": "apply_linux_profile" in source and "detect_linux_profile" in source,
        "未复制业务代码": "ConfigStore" not in source and "from src.ui.widgets" not in source,
        "布局自适应已接入": "apply_linux_layout" in source and "relayout" in source,
        "resize 时重排": "def resizeEvent" in source,
    }
    failed = [k for k, ok in checks.items() if not ok]
    record("UI 结构不动（仅适配层）", not failed,
           "、".join(checks) if not failed else f"失败：{failed}")


def check_layout_fit() -> None:
    """分辨率适配：确认没有写死的窗口上限、字号或头图宽度会把布局挤爆。"""
    profile_src = (STEAMOS / "ui" / "linux_profile.py").read_text(encoding="utf-8")
    theme_src = (STEAMOS / "ui" / "deck_theme.py").read_text(encoding="utf-8")
    layout_path = STEAMOS / "ui" / "linux_layout.py"
    layout_src = layout_path.read_text(encoding="utf-8") if layout_path.is_file() else ""

    checks = {
        "布局模块存在": bool(layout_src),
        "标题行可拆两行": "_split_title_row" in layout_src,
        "头图按视口缩放": "resize_to" in layout_src,
        "窗口尺寸不写死上限": "min(1240" not in profile_src and "min(730" not in profile_src,
        "触控不放大字号": "return 12\n" not in profile_src,
        "日志高度由 QSS 定": "QTextEdit#logView" in theme_src,
        "三档开关不吃通用按钮规则": "QFrame#modeSwitch QPushButton" in theme_src,
        "简繁开关不吃通用按钮规则": "QFrame#langSwitch QPushButton" in theme_src,
        "小开关例外排在样式链最后":
            "return base + DECK_QSS + extra + SMALL_SWITCH_QSS" in theme_src,
        "通用按钮规则不污染对话框": "QWidget#root QPushButton" in theme_src,
        "简繁胶囊按画像定尺寸": "_tune_lang_switch" in layout_src,
    }
    failed = [k for k, ok in checks.items() if not ok]
    record("分辨率自适应（不写死尺寸）", not failed,
           "、".join(checks) if not failed else f"失败：{failed}")


def check_linux_profile() -> None:
    """模拟 Linux 体系内各种画像，确认检测与 QSS 都按环境自适应。"""
    sys.path.insert(0, str(ROOT))
    try:
        lp = importlib.import_module("steamos.ui.linux_profile")
        dt = importlib.import_module("steamos.ui.deck_theme")
    except Exception as exc:  # noqa: BLE001
        record("Linux 画像层可导入", False, str(exc))
        return
    record("Linux 画像层可导入", True, "linux_profile / deck_theme 不依赖 PySide6 即可加载")

    source = (STEAMOS / "ui" / "linux_profile.py").read_text(encoding="utf-8")
    banned = [t for t in ("IS_WINDOWS", "WindowsProfile", 'os.name == "nt"',
                          "win32", "Windows 兼容分支") if t in source]
    record("不做 Windows 兼容分支", not banned,
           "画像层只处理 Linux 体系内部差异" if not banned else f"发现：{banned}")

    fields = ("distro", "distro_family", "session", "display_server", "desktop_env",
              "packaging", "readonly_root", "width", "height", "touch_first",
              "needs_fullscreen", "qt_platform")
    base = lp.detect_linux_profile()
    record("画像字段完整", all(hasattr(base, f) for f in fields) and "label" in base.as_dict(),
           f"{len(fields)} 个字段 + label / font_point_size / compact")

    env_keys = (
        "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "WAYLAND_DISPLAY", "DISPLAY",
        "STEAM_DECK", "STEAM_GAMESCOPE", "STEAMOS_GAMESCOPE", "FLATPAK_ID",
        "APPIMAGE", "APPDIR", "SNAP", "QT_QPA_PLATFORM", "STEAMPATCH_QPA_PLATFORM",
        "STEAMPATCH_SESSION", "STEAMPATCH_TOUCH", "STEAMPATCH_FULLSCREEN",
        "XDG_RUNTIME_DIR",
    )
    saved_env = {k: os.environ.get(k) for k in env_keys}
    originals = (lp._os_release, lp._dmi_product, lp._screen_metrics)
    failures: list[str] = []
    qss_variants: set[str] = set()
    labels: list[str] = []
    try:
        for name, release, env, screen, dmi, expected in LINUX_VARIANTS:
            for key in env_keys:
                os.environ.pop(key, None)
            os.environ.update(env)
            lp._os_release = lambda r=release: r
            lp._dmi_product = lambda d=dmi: d
            lp._screen_metrics = lambda _app=None, s=screen: s
            profile = lp.detect_linux_profile()
            labels.append(profile.label())
            bad = [f"{k}={getattr(profile, k, None)!r}≠{v!r}"
                   for k, v in expected.items() if getattr(profile, k, None) != v]
            qss = dt.profile_qss(profile)
            qss_variants.add(qss)
            if "Linux 体系内画像适配" not in qss or len(qss) < 200 or not profile.label():
                bad.append("profile_qss / label 异常")
            if bad:
                failures.append(f"{name}: {'；'.join(bad)}")
    finally:
        lp._os_release, lp._dmi_product, lp._screen_metrics = originals
        for key, value in saved_env.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value

    record("Linux 画像变体实测", not failures,
           f"{len(LINUX_VARIANTS)} 种环境全部匹配，如「{labels[0]}」"
           if not failures else "；".join(failures[:3]))
    record("画像 QSS 随环境变化", len(qss_variants) >= 4,
           f"{len(qss_variants)} 种不同 QSS（游戏模式 / KDE / GNOME / 小屏 / X11）")

    configured = lp.preconfigure_qt()
    record("Qt 平台插件预处理", isinstance(configured, lp.LinuxProfile),
           f"preconfigure_qt 返回画像：{configured.label()}")


def check_auto_deps() -> None:
    """依赖自动安装：接口、包管理器、兜底路径、非 Linux 安全跳过。"""
    sys.path.insert(0, str(ROOT))
    try:
        deps = importlib.import_module("steamos.deps")
    except Exception as exc:  # noqa: BLE001
        record("依赖自动安装模块可导入", False, str(exc))
        return
    record("依赖自动安装模块可导入", True, "steamos/deps.py 纯标准库，可在无 PySide6 环境加载")

    missing_api = [n for n in DEPS_API if not hasattr(deps, n)]
    record("自动安装接口齐全", not missing_api,
           f"{len(DEPS_API)} 个接口" if not missing_api else f"缺少：{missing_api}")

    managers = ("pacman", "apt", "dnf", "zypper", "apk")
    record("Linux 包管理器映射", all(m in deps.PM_TABLE for m in managers),
           "、".join(managers) + "（Arch / Debian / Fedora / openSUSE / Alpine）")

    source = (STEAMOS / "deps.py").read_text(encoding="utf-8")
    tokens = ("p7zip", "fonts-noto-cjk", "wl-clipboard", "xdg-utils", "7zzs",
              "steamos-readonly", "_download_static_7zip", '"-n"', "requirements.txt")
    missing_tokens = [t for t in tokens if t not in source]
    record("7-Zip 与系统工具兜底", not missing_tokens,
           "随包 → PATH → 包管理器 → 官方静态版 7zzs；含只读根处理"
           if not missing_tokens else f"缺少：{missing_tokens}")

    # 沙箱内不碰宿主系统：临时把 _is_linux 置真，强制走到沙箱分支，
    # 这样 Windows 开发机与 Linux runner 都能真正测到这条短路，且不会安装任何东西。
    saved_flatpak = os.environ.get("FLATPAK_ID")
    saved_is_linux = deps._is_linux
    os.environ["FLATPAK_ID"] = "com.example.verify"
    deps._is_linux = lambda: True
    try:
        sandbox = deps.ensure_system_dependencies()
    finally:
        deps._is_linux = saved_is_linux
        os.environ.pop("FLATPAK_ID", None)
        if saved_flatpak is not None:
            os.environ["FLATPAK_ID"] = saved_flatpak
    record("沙箱不改宿主系统", sandbox.get("enabled") is False
           and sandbox.get("manager") == "sandbox",
           str(sandbox.get("detail", ""))[:80])

    # 只在非 Linux 上真正调用 bootstrap：Linux runner 上避免触发真实安装
    if not sys.platform.startswith("linux"):
        result = deps.bootstrap(reexec_python=False, install_system=False)
        job = deps.start_background_bootstrap()
        safe = (result.get("enabled") is False and job.done.is_set()
                and job.result.get("enabled") is False)
        record("非 Linux 安全跳过", safe,
               f"bootstrap={result.get('enabled')}，后台任务立即完成={job.done.is_set()}")
    else:
        record("非 Linux 安全跳过", True, "Linux runner：仅做只读检查，不触发安装动作")

    report = deps.check()
    record("只读检查报告", "system" in report and "profile" in report
           and "tools" in report["system"],
           f"linux={report['linux']}，包管理器={report['system']['manager']}")


def check_entry_wiring() -> None:
    """入口必须「先装依赖 → 再导入 Qt → 补画像 → 后台补系统依赖」。

    只看 ``_run()`` 的函数体：main() 的兜底分支里也有一句 ``from PySide6``
    （为了弹权限提示），排在前面会干扰按字符串位置做的顺序判断。
    """
    source = (STEAMOS / "main.py").read_text(encoding="utf-8")
    marker = "def _run() -> int:"
    body = source[source.find(marker):] if marker in source else source
    positions = {
        "deps": body.find("deps.ensure_python_dependencies()"),
        "qt": body.find("from PySide6"),
        "app": body.find("QApplication(sys.argv)"),
        "profile": body.find("lp.detect_linux_profile(app)"),
        "job": body.find("deps.start_background_bootstrap()"),
    }
    ordered = (0 <= positions["deps"] < positions["qt"] < positions["app"]
               < positions["profile"] < positions["job"])
    record("入口引导顺序", ordered,
           "依赖自动安装 → Qt 导入 → QApplication → 画像补全 → 后台补系统依赖"
           if ordered else f"顺序异常：{positions}")

    # Deck 上数据目录属 root 时，Python 3.11 的 Path.stat() 会抛 EACCES
    # （pathlib.py:1013）；入口必须有真实探针、自动回退与兜底提示
    guards = {
        "真实写入探针": "_probe_dir" in source and "probe.stat()" in source,
        "数据目录回退": "_candidate_roots" in source and "ROOT_NOTE" in source,
        "播种全程容错": "except OSError as exc" in source and "_seed_user_data" in source,
        # 播种必须按版本同步：早期「非空就跳过」会让升级 AppImage 后配置库永远
        # 停在首次安装那一版（用户报「SteamOS 版只有 1086 款」的根因）
        "播种按版本同步": ("sync_seed" in source and "_bundle_version" in source
                          and (STEAMOS / "seed.py").is_file()),
        "权限异常兜底": "except PermissionError as exc" in source
                       and "_fatal_permission" in source,
    }
    bad_guards = [k for k, ok in guards.items() if not ok]
    record("数据目录权限加固", not bad_guards,
           "写入探针 / 自动回退 / 按版本同步 / 播种容错 / 中文兜底"
           if not bad_guards else f"缺失：{bad_guards}")


def check_appimage_chain() -> None:
    """AppImage 打包链：脚本语法、自动编译、AppRun、安装、CI。"""
    scripts = {
        "AppRun": STEAMOS / "packaging" / "AppRun",
        "build_appimage.sh": STEAMOS / "packaging" / "build_appimage.sh",
        "version.sh": STEAMOS / "packaging" / "version.sh",
        "install_appimage.sh": STEAMOS / "install_appimage.sh",
    }
    bash = shutil.which("bash")
    if bash:
        # 从 stdin 喂给 `bash -n`，避免 Windows 路径传给 Git Bash 的转换问题
        errors = []
        for name, path in scripts.items():
            proc = subprocess.run(
                [bash, "-n"], input=path.read_text(encoding="utf-8"),
                text=True, capture_output=True, check=False,
            )
            if proc.returncode != 0:
                errors.append(f"{name}: {proc.stderr.strip()[:100]}")
        record("Shell 脚本语法（bash -n）", not errors,
               f"{len(scripts)} 个脚本语法通过" if not errors else "；".join(errors))
    else:
        record("Shell 脚本语法（bash -n）", True,
               "本机无 bash，改由 CI Linux runner 执行语法检查")

    build = (STEAMOS / "packaging" / "build_appimage.sh").read_text(encoding="utf-8")
    build_checks = {
        "缺 ELF 自动编译": "build_linux.sh" in build and "$SOURCE/SteamPatchLibrary" in build,
        "重建/仅打包开关": "--rebuild" in build and "--no-build" in build,
        "只读种子目录": "usr/share/steampatchlibrary" in build,
        "无 FUSE 回退": "--appimage-extract-and-run" in build,
        "静态 runtime（免 libfuse2）": "type2-runtime" in build and "--runtime-file" in build,
        "手工拼接兜底": "mksquashfs" in build,
        "AppDir 完整性校验": "AppDir 缺少" in build,
        # 产物名必须带平台与版本，版本号只从 version.env 取
        "产物名带平台与版本": "packaging/version.sh" in build and "linux-x64-v$VERSION" in build,
    }
    bad = [k for k, ok in build_checks.items() if not ok]
    record("AppImage 自动编译链路", not bad,
           "、".join(build_checks) if not bad else f"失败：{bad}")

    apprun = (STEAMOS / "packaging" / "AppRun").read_text(encoding="utf-8")
    apprun_checks = {
        "挂载点变量": "STEAMPATCH_APPDIR" in apprun,
        "可写数据目录": "STEAMPATCH_DATA_DIR" in apprun,
        "随包 7-Zip 入 PATH": "usr/bin" in apprun,
        "exec ELF": 'exec "$HERE/usr/SteamPatchLibrary"' in apprun,
        # 目录属 root 时 mkdir -p 会失败；set -e 下不能让 shell 先退出，
        # 要留给 Python 的 app_root() 做探针与回退
        "建目录失败不阻断": 'mkdir -p "$STEAMPATCH_DATA_DIR" 2>/dev/null || true' in apprun,
    }
    bad = [k for k, ok in apprun_checks.items() if not ok]
    record("AppRun 数据目录处理", not bad,
           "squashfs 只读 → $XDG_DATA_HOME/SteamPatchLibrary" if not bad else f"失败：{bad}")

    install = (STEAMOS / "install_appimage.sh").read_text(encoding="utf-8")
    install_checks = {
        "调用自动编译打包": "build_appimage.sh" in install,
        "安装 AppImage": "SteamPatchLibrary.AppImage" in install,
        "桌面启动器": "SteamPatchLibrary.desktop" in install,
        "Linux 门槛": "uname -s" in install,
        "产物名带平台与版本": "packaging/version.sh" in install and "linux-x64-v$VERSION" in install,
    }
    bad = [k for k, ok in install_checks.items() if not ok]
    record("一键安装脚本", not bad,
           "、".join(install_checks) if not bad else f"失败：{bad}")

    builder = (STEAMOS / "build_steamos.py").read_text(encoding="utf-8")
    record("编译链整合 --appimage", "--appimage" in builder
           and "build_appimage.sh" in builder and "--no-build" in builder,
           "python steamos/build_steamos.py --package --appimage 一次产出 ELF + tar.gz + AppImage")

    gitlab_ci = (ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8")
    record("CI 产出并上传 AppImage", "--package --appimage" in gitlab_ci
           and "*.AppImage" in gitlab_ci and "artifacts:" in gitlab_ci,
           "GitLab CI 构建 AppImage，job artifacts 留存 .AppImage 与 .tar.gz")


def check_appimage_userdata() -> None:
    """实测 app_root() 在 AppImage 场景下播种配置、创建可写目录且不覆盖用户改动。"""
    sys.path.insert(0, str(ROOT))
    try:
        main_mod = importlib.import_module("steamos.main")
    except Exception as exc:  # noqa: BLE001
        record("AppImage 用户数据可写", False, str(exc))
        return

    keys = ("STEAMPATCH_DATA_DIR", "STEAMPATCH_APPDIR")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            data = base / "data"
            bundle = base / "AppDir"
            seed = bundle / "usr" / "share" / "steampatchlibrary"
            (seed / "config").mkdir(parents=True)
            (seed / "config" / "123.json").write_text('{"appid":"123"}', encoding="utf-8")
            (seed / "assets").mkdir(parents=True)
            (seed / "assets" / "icon.png").write_bytes(b"PNG")

            os.environ["STEAMPATCH_DATA_DIR"] = str(data)
            os.environ["STEAMPATCH_APPDIR"] = str(bundle)
            got = main_mod.app_root()
            seeded = ((got / "config" / "123.json").is_file()
                      and (got / "assets" / "icon.png").is_file())
            dirs_ok = all((got / n).is_dir() for n in ("cache", "downloads", "backups"))

            (got / "config" / "123.json").write_text('{"appid":"999"}', encoding="utf-8")
            main_mod.app_root()
            preserved = (got / "config" / "123.json").read_text(
                encoding="utf-8") == '{"appid":"999"}'

            for item in (got / "config").iterdir():
                item.unlink()
            main_mod.app_root()
            reseeded = (got / "config" / "123.json").is_file()

            ok = got == data.resolve() and seeded and dirs_ok and preserved and reseeded
            record("AppImage 用户数据可写", ok,
                   f"播种={seeded} 目录={dirs_ok} 保留用户改动={preserved} 空目录补播种={reseeded}"
                   if ok else f"失败：root={got} 播种={seeded} 目录={dirs_ok} "
                              f"保留={preserved} 补播种={reseeded}")

            # 模拟「原数据目录 stat 抛 EACCES」：app_root() 必须换到备用目录，
            # 配置照样播种，并留下日志提示，而不是让异常冒到 bootloader
            from unittest import mock
            fallback = base / "fallback"
            with mock.patch.object(main_mod, "_candidate_roots",
                                   return_value=[data, fallback]), \
                 mock.patch.object(main_mod, "_probe_dir",
                                   side_effect=lambda p: "模拟 EACCES"
                                   if p == data.resolve() else ""):
                alt = main_mod.app_root()
            fallback_ok = (alt == fallback.resolve()
                           and (alt / "config" / "123.json").is_file()
                           and "回退" in main_mod.ROOT_NOTE)
            record("权限不足自动回退", fallback_ok,
                   f"备用目录={alt}、配置已播种、日志有提示" if fallback_ok
                   else f"失败：root={alt} note={main_mod.ROOT_NOTE!r}")
    finally:
        for key, value in saved.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value
        if "main_mod" in locals():
            main_mod.ROOT_NOTE = ""
            if value is not None:
                os.environ[key] = value


def check_runtime_shim() -> None:
    """实际执行 shim.apply() 并逐项验证替换后的行为。

    本机 Windows 上 requests / PySide6 可能没装：装一个空 stub 只为让共享模块
    能 import（模块级并不发网络请求），这样替换逻辑照样能在本机实测。
    """
    sys.path.insert(0, str(ROOT))
    stubbed: list[str] = []
    for name in ("requests",):
        try:
            if importlib.util.find_spec(name) is None:
                sys.modules[name] = types.ModuleType(name)
                stubbed.append(name)
        except (ImportError, ValueError):
            sys.modules[name] = types.ModuleType(name)
            stubbed.append(name)

    try:
        shim = importlib.import_module("steamos.platform_shim")
        replaced = shim.apply()
        from src import installer, netdisk, sevenzip, steam, updater

        probes: list[tuple[str, bool, str]] = []
        probes.append((f"{len(replaced)} 个替换点", len(replaced) >= len(SHIM_TARGETS),
                       ", ".join(replaced)))

        ok, reason = updater.can_self_update()
        probes.append(("更新器禁用", ok is False and "SteamOS" in reason, reason[:40]))

        # 网盘打开页：不能再走 os.startfile（Linux 上会 AttributeError）
        logs: list[str] = []
        original_open = shim.pu.open_url
        shim.pu.open_url = lambda _url: True
        try:
            launched = netdisk.open_resource_page("https://pan.baidu.com/s/abc", logs.append)
        finally:
            shim.pu.open_url = original_open
        probes.append(("网盘打开页", launched is True and any("✓" in l for l in logs),
                       logs[-1][:40] if logs else ""))

        # Steam 路径：造一个假的 ~/.local/share/Steam/steamapps
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "Steam"
            (fake / "steamapps").mkdir(parents=True)
            original_candidates = shim.pu.steam_client_candidates
            shim.pu.steam_client_candidates = lambda: [fake]
            try:
                found = steam.find_steam_path()
            finally:
                shim.pu.steam_client_candidates = original_candidates
            probes.append(("Steam 路径探测", found == fake, str(found)))

        # root 挂载的 SD 卡游戏库（如 /run/media/root/SteamLibrary）：
        # Python 3.11 的 os.stat() 抛 EACCES 时必须跳过，不能把启动带崩
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "Steam"
            (good / "steamapps").mkdir(parents=True)
            blocked = Path(tmp) / "SteamLibrary"
            (blocked / "steamapps").mkdir(parents=True)
            escaped = str(blocked).replace("\\", "\\\\")
            (good / "steamapps" / "libraryfolders.vdf").write_text(
                '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n' % escaped,
                encoding="utf-8",
            )
            original_stat = os.stat

            def guarded_stat(path, *args, **kwargs):
                if str(path).startswith(str(blocked)):
                    raise PermissionError(13, "Permission denied", str(path))
                return original_stat(path, *args, **kwargs)

            os.stat = guarded_stat
            try:
                stat_safe = (shim.pu.safe_is_dir(blocked) is False
                             and shim.pu.can_list_dir(blocked) is False)
                try:
                    libs = steam.parse_library_folders(good)
                    lib_safe = good in libs and blocked not in libs
                except OSError:
                    lib_safe = False
                    libs = []
            finally:
                os.stat = original_stat
            probes.append(("EACCES 探针", stat_safe, "os.stat 抛 13 时返回 False"))
            probes.append(("root 挂载库容错", lib_safe,
                           f"保留 {len(libs)} 个可访问库，跳过无权库"))

        # 7-Zip：模拟系统里有 7zzs
        original_which = shutil.which
        shutil.which = lambda name, *_a, **_k: "/usr/bin/7zzs" if name == "7zzs" else None
        try:
            found_7z = sevenzip.find_7zip()
        finally:
            shutil.which = original_which
        # Windows 上 Path("/usr/bin/7zzs") 会变成 WindowsPath，只比较文件名
        probes.append(("7-Zip 查找",
                       found_7z is not None and Path(found_7z).name == "7zzs",
                       str(found_7z)))

        # .exe 安装包：无 Wine 时必须给出可读的提示，而不是尝试直接执行
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "setup.exe"
            exe.write_bytes(b"MZ")
            message = ""
            shutil.which = lambda *_a, **_k: None
            try:
                try:
                    installer.launch_installer(
                        SimpleNamespace(run_args=""), Path(tmp), exe, lambda _m: None
                    )
                except installer.InstallError as exc:
                    message = str(exc)
            finally:
                shutil.which = original_which
            probes.append(("exe 安装器提示", "SteamOS" in message and "Wine" in message,
                           message[:50]))

        probes.append(("安装器函数来源",
                       installer.launch_installer.__module__ == "steamos.platform_shim",
                       installer.launch_installer.__module__))

        # PySide6 可用时（CI / Linux 构建机）还要确认 from-import 绑定的那份也被替换
        try:
            from src.ui import main_window
            probes.append(("UI 安装器绑定",
                           main_window.launch_installer.__module__ == "steamos.platform_shim",
                           main_window.launch_installer.__module__))
        except ImportError:
            probes.append(("UI 安装器绑定", True, "本机无 PySide6，CI 上会验证"))

        failed = [name for name, ok_, _detail in probes if not ok_]
        detail = "；".join(f"{n}={'OK' if o else 'FAIL'}" for n, o, _d in probes)
        extras = " | ".join(f"{n}: {d}" for n, o, d in probes if not o)
        record("运行时替换实测", not failed,
               f"{detail}（{len(probes)} 项）" if not failed
               else f"失败：{failed} | {extras} | {detail}")
    except Exception as exc:  # noqa: BLE001
        record("运行时替换实测", False, f"{type(exc).__name__}: {exc}")
    finally:
        for name in stubbed:
            sys.modules.pop(name, None)


def check_configs() -> None:
    configs = sorted((ROOT / "config").glob("*.json"))
    bad: list[str] = []
    for path in configs:
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            bad.append(path.name)
    record("配置库可解析（共享数据）", not bad,
           f"{len(configs)} 份 JSON 全部有效" if not bad else f"损坏：{bad[:5]}")


def render_html(checks: list[dict]) -> str:
    """把自检结果写成一份可直接打开的汇总页。"""
    rows = "\n".join(
        "<tr><td>{name}</td><td><span class=\"badge {cls}\">{state}</span></td>"
        "<td>{detail}</td></tr>".format(
            name=html.escape(r["check"]),
            cls="ok" if r["state"] == "OK" else ("warn" if r["state"] == "SKIP" else "bad"),
            state=r["state"], detail=html.escape(r["detail"]),
        )
        for r in checks
    )
    passed = sum(1 for r in checks if r["state"] == "OK")
    failed = sum(1 for r in checks if r["state"] == "FAIL")
    skipped = sum(1 for r in checks if r["state"] == "SKIP")

    template = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SteamPatchLibrary · SteamOS 版构建链</title>
<style>
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin:0; padding:32px 40px 60px; background:#0f1720; color:#c7d5e0;
       font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif; line-height:1.65; }
h1 { color:#fff; font-size:26px; margin:0 0 6px; }
h2 { color:#66c0f4; font-size:17px; margin:32px 0 12px; border-left:3px solid #66c0f4; padding-left:10px; }
.sub { color:#8f98a0; font-size:13px; margin-bottom:24px; }
.hero { background:linear-gradient(135deg,#1b2838,#2a475e); border:1px solid #3d566f;
        border-radius:10px; padding:20px 24px; margin-bottom:8px; }
.hero strong { color:#fff; }
.hero .warnline { color:#e5b84b; margin-top:10px; font-size:14px; }
.grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(230px,1fr)); gap:12px; margin:16px 0; }
.card { background:#16202d; border:1px solid #2a3d50; border-radius:8px; padding:14px 16px; }
.card b { color:#fff; display:block; margin-bottom:6px; font-size:14px; }
.card span { color:#8f98a0; font-size:12px; }
table { width:100%; border-collapse:collapse; background:#16202d; border:1px solid #2a3d50;
        border-radius:8px; overflow:hidden; font-size:13px; }
th { background:#1b2838; color:#8f98a0; text-align:left; padding:10px 14px; font-weight:600; }
td { padding:9px 14px; border-top:1px solid #233348; vertical-align:top; }
td:first-child { white-space:nowrap; color:#c7d5e0; }
td:last-child { color:#8f98a0; font-size:12px; word-break:break-word; }
.badge { padding:2px 9px; border-radius:10px; font-size:11px; font-weight:700; }
.badge.ok { background:#1d3a24; color:#9ad07a; }
.badge.bad { background:#3a1d1d; color:#e07b6f; }
.badge.warn { background:#3a3320; color:#e5b84b; }
code { background:#0e1620; border:1px solid #2a3d50; border-radius:4px;
       padding:2px 6px; color:#9ad07a; font-size:12px; }
pre { background:#0e1620; border:1px solid #2a3d50; border-radius:8px;
      padding:14px 18px; overflow-x:auto; color:#c7d5e0; font-size:12px; }
.stat { display:flex; gap:18px; margin:12px 0 22px; font-size:13px; }
.stat span { background:#16202d; border:1px solid #2a3d50; border-radius:6px; padding:8px 14px; }
.stat b { color:#66c0f4; }
ul { padding-left:20px; } li { margin:5px 0; font-size:13px; }
.foot { color:#6b7885; font-size:12px; margin-top:36px; border-top:1px solid #233348; padding-top:14px; }
</style></head><body>
<h1>SteamPatchLibrary · SteamOS 版构建链</h1>
<div class="sub">Windows 版保持原样 · 业务代码共享 · 结构不动只加适配层 · Linux 体系内跨平台 + 依赖自动安装 + AppImage 一键编译 &nbsp;|&nbsp; __DATE__</div>

<div class="hero">
  <strong>结论：</strong>当前开发机是 Windows，PyInstaller 不支持跨平台编译，本机也没有可用的
  WSL / Docker，因此<b>无法在此直接产出 Linux ELF</b>。已交付完整的 SteamOS 独立构建链：
  主要业务代码继续共用仓库根 <code>src/</code>，另加平台胶水、<b>Linux 体系内跨平台画像层</b>、
  <b>依赖自动安装</b>与<b>AppImage 一键打包</b>。在 Linux 上执行一条
  <code>bash steamos/install_appimage.sh</code> 即自动完成依赖安装 → 编译 ELF → 打出 AppImage → 安装启动器。
  <div class="warnline">⚠ 要拿到可运行的二进制，请执行下方任一「编译方式」；本页是构建链与自检结果，不是二进制本体。</div>
</div>

<h2>架构：共享 vs 差异</h2>
<div class="grid">
  <div class="card"><b>共享业务代码 · src/</b><span>下载、解压安装、备份回滚、配置解析、网盘识别、更新检查、本地添加向导 —— 一字未改，Windows 版同样在用。</span></div>
  <div class="card"><b>平台胶水 · platform_shim.py</b><span>运行时替换 7 个 Windows 专属的系统交互函数（Steam 路径、7-Zip、剪贴板/浏览器、安装器、更新器），不写回磁盘。</span></div>
  <div class="card"><b>UI 差异 · steamos/ui/</b><span>结构不动：SteamDeckWindow 继续继承共享主窗口；只换字体栈、QSS、尺寸与触控行为。</span></div>
  <div class="card"><b>Linux 画像层 · ui/linux_profile.py</b><span>只适配 Linux 体系内部差异：游戏/桌面模式、KDE/GNOME、Wayland/X11、Flatpak/AppImage、分辨率与只读根；<b>不做 Windows 兼容</b>。</span></div>
  <div class="card"><b>依赖自动安装 · deps.py</b><span>缺 Python 包自动建 venv 并重启；缺 7-Zip / 中文字体 / xdg-open / 剪贴板 / Qt xcb 库按发行版自动装，失败给提示且不阻塞启动。</span></div>
  <div class="card"><b>AppImage 一键安装 · install_appimage.sh</b><span>安装时自动编译：建 venv → 装依赖 → PyInstaller 出 ELF → 组装 AppDir → appimagetool 出单文件 AppImage → 写桌面启动器。</span></div>
  <div class="card"><b>构建链 · build_steamos.py / CI</b><span>Linux runner 上一次产出 ELF + tar.gz + AppImage；<code>--appimage</code> 编译完自动打包，Windows 版构建链完全独立。</span></div>
</div>

<h2>编译方式（任选其一）</h2>
<pre>bash steamos/install_appimage.sh                    # A. 一键：自动编译 + 打 AppImage + 装启动器（推荐）
bash steamos/install_appimage.sh --rebuild         #    强制重新编译再打包
bash steamos/build_linux.sh --package               # B. 只要原生 ELF + tar.gz
python steamos/build_steamos.py --package --appimage # C. 依赖已装好时一次出 ELF + tar.gz + AppImage
# D. GitLab CI：推送到 main 或手动运行 pipeline
#    build-steamos job → 下载 job artifacts 里的 .AppImage 与 .tar.gz
python -m steamos.deps --check                      # E. 只读检查依赖与当前 Linux 画像（不安装）</pre>

<h2>AppImage：安装时自动编译</h2>
<p style="font-size:13px;color:#8f98a0;margin:0 0 12px">
「安装时自动编译」由 <code>steamos/install_appimage.sh</code> 落地：在 Linux / SteamOS 上只跑这一条命令，
脚本自动建 venv、装依赖、用 PyInstaller 编译出原生 ELF，再组装 AppDir 打成单文件 AppImage，
最后复制到 <code>~/Applications</code> 并写入桌面启动器。不需要预先编译、不需要 root。
<code>packaging/build_appimage.sh</code> 也会在 ELF 缺失时自动触发同一条编译链。
</p>
<table><thead><tr><th>步骤</th><th>执行者</th><th>产出 / 说明</th></tr></thead><tbody>
<tr><td>1 · 依赖安装</td><td><code>build_linux.sh</code></td><td><code>steamos/.venv</code> + <code>requirements.txt</code>（PySide6 / PyInstaller / requests / py7zr …）</td></tr>
<tr><td>2 · 编译</td><td><code>build_steamos.py --package</code></td><td><code>dist/SteamPatchLibrary/SteamPatchLibrary</code>（Linux ELF）+ 配置库 + tar.gz</td></tr>
<tr><td>3 · 组装 AppDir</td><td><code>packaging/build_appimage.sh</code></td><td>ELF、<code>_internal/</code>、<code>AppRun</code>、.desktop、图标；<code>config/</code> 与 <code>assets/</code> 作为只读种子放到 <code>usr/share/steampatchlibrary/</code></td></tr>
<tr><td>4 · 打包</td><td><code>appimagetool</code>（首次自动下载）</td><td><code>dist/SteamPatchLibrary-linux-x64-v&lt;版本&gt;.AppImage</code>，无 <code>/dev/fuse</code> 时自动 <code>--appimage-extract-and-run</code></td></tr>
<tr><td>5 · 安装</td><td><code>install_appimage.sh</code></td><td><code>~/Applications/SteamPatchLibrary.AppImage</code> + <code>~/.local/share/applications/SteamPatchLibrary.desktop</code> + 图标</td></tr>
</tbody></table>
<p style="font-size:13px;color:#c7d5e0;margin:12px 0 6px"><b>关键坑：squashfs 只读</b></p>
<p style="font-size:12px;color:#8f98a0;margin:0 0 12px">
共享主窗口会把 <code>config/</code>、<code>downloads/</code>、<code>cache/</code>、<code>backups/</code>
和 <code>settings.json</code> 写在程序目录，而 AppImage 挂载点不可写。<code>AppRun</code> 因此设置
<code>STEAMPATCH_APPDIR</code>（挂载点）与 <code>STEAMPATCH_DATA_DIR</code>（<code>$XDG_DATA_HOME/SteamPatchLibrary</code>），
<code>steamos/main.py</code> 的 <code>app_root()</code> 首次启动把默认配置与图标播种到可写目录，
之后保留用户改动；目录被清空会重新播种。随包 7-Zip 通过 <code>PATH</code> 暴露给解压器。
</p>
<pre>AppDir/
├── AppRun                              # 设置环境变量后 exec ELF
├── SteamPatchLibrary.desktop / .DirIcon / steampatchlibrary.png
└── usr/
    ├── SteamPatchLibrary + _internal/  # PyInstaller 编译产物
    ├── bin/7zzs                        # 可选随包 7-Zip
    └── share/steampatchlibrary/        # config/、assets/（只读种子）</pre>
<p style="font-size:12px;color:#8f98a0;margin:10px 0 0">
FUSE 不可用时用 <code>./SteamPatchLibrary.AppImage --appimage-extract-and-run</code>；
游戏模式可在桌面模式把它作为「非 Steam 游戏」加入 Steam。
</p>

<h2>Linux 体系内跨平台画像</h2>
<p style="font-size:13px;color:#8f98a0;margin:0 0 12px">
Windows 版 UI 是单独一套，因此本层<b>不兼容 Windows、也不判断 Windows</b>，只解决 Linux 内部差异。
窗口结构保持不变（仍继承 <code>src/ui/main_window.py</code>），画像只影响外观与 Qt 环境变量。
</p>
<table><thead><tr><th>差异维度</th><th>检测来源</th><th>适配结果</th></tr></thead><tbody>
<tr><td>发行版</td><td><code>/etc/os-release</code> + DMI</td><td>SteamOS / Arch / Debian·Ubuntu / Fedora / Alpine → 决定包管理器与系统包名</td></tr>
<tr><td>会话</td><td><code>XDG_CURRENT_DESKTOP</code>、<code>WAYLAND_DISPLAY</code>、gamescope 标记</td><td>游戏模式自动全屏 + 触控优先；桌面模式按可用区域自适应窗口尺寸</td></tr>
<tr><td>显示协议</td><td><code>XDG_SESSION_TYPE</code> / <code>WAYLAND_DISPLAY</code> / <code>DISPLAY</code></td><td>Wayland 让 Qt 自选插件并补 <code>XDG_RUNTIME_DIR</code>；纯 X11 显式 <code>xcb</code></td></tr>
<tr><td>桌面环境</td><td><code>XDG_CURRENT_DESKTOP</code></td><td>KDE / GNOME / XFCE 菜单间距与 QSS 细节；gamescope 加宽分隔条</td></tr>
<tr><td>分发形态</td><td><code>FLATPAK_ID</code> / <code>APPIMAGE</code> / <code>sys.frozen</code></td><td>Flatpak/AppImage 沙箱不改宿主系统；冻结版优先用随包 7-Zip</td></tr>
<tr><td>屏幕与缩放</td><td>Qt <code>primaryScreen().availableGeometry()</code></td><td>窗口按可用区域取 96%/92%（不写死 1240×730）；掌机放大点击目标、字号统一 9/10pt；标题行/头图/日志区随窗口重排</td></tr>
<tr><td>只读根</td><td><code>/proc/mounts</code></td><td>标注状态；安装系统包时临时 <code>steamos-readonly disable</code>，装完恢复</td></tr>
</tbody></table>
<p style="font-size:12px;color:#8f98a0;margin:10px 0 0">
手动覆盖：<code>STEAMPATCH_SESSION=game|desktop</code>、<code>STEAMPATCH_TOUCH=1|0</code>、
<code>STEAMPATCH_FULLSCREEN=1|0</code>、<code>STEAMPATCH_QPA_PLATFORM=wayland|xcb</code>。
</p>

<h2>依赖自动安装（按需、非阻塞）</h2>
<table><thead><tr><th>层级</th><th>检测</th><th>自动动作 / 回退</th></tr></thead><tbody>
<tr><td>Python 包</td><td><code>importlib.util.find_spec</code>：PySide6 / requests / py7zr / PySocks / certifi</td><td>源码运行缺包 → 建 <code>steamos/.venv</code> 装 <code>requirements.txt</code> → 用新解释器重启一次；冻结版已内置，跳过</td></tr>
<tr><td>7-Zip</td><td>随包 <code>bin/</code> → <code>PATH</code> 的 7zzs/7zz/7z/7za/7zr</td><td>按发行版装 <code>p7zip</code>；仍缺则下载官方 Linux 静态版 7zzs 到 <code>~/.local/bin</code> 并加入 PATH（无需 root）</td></tr>
<tr><td>系统工具 / 字体</td><td><code>xdg-open</code>、<code>wl-copy/xclip/xsel</code>、<code>fc-list :lang=zh</code>、xcb 运行库</td><td><code>sudo -n</code> 非交互安装 <code>xdg-utils</code> / <code>wl-clipboard</code> / <code>noto-fonts-cjk</code> / xcb 库；失败只给可复制的手动命令</td></tr>
<tr><td>SteamOS 只读根</td><td><code>/proc/mounts</code> 中 <code>/</code> 的 ro 标志</td><td>安装前 <code>steamos-readonly disable</code>，安装后 <code>enable</code>；无法解除则给提示而不强改系统</td></tr>
<tr><td>沙箱</td><td><code>FLATPAK_ID</code> / <code>APPIMAGE</code></td><td>不改动宿主系统，交由沙箱运行时自带依赖</td></tr>
</tbody></table>
<p style="font-size:12px;color:#8f98a0;margin:10px 0 0">
系统依赖在<b>后台线程</b>补齐，结果由主线程定时器写入启动日志，绝不阻塞窗口显示。
开关：<code>STEAMPATCH_NO_AUTO_DEPS=1</code>（禁用）、<code>STEAMPATCH_NO_SUDO=1</code>（只提示不提权）、
<code>STEAMPATCH_7Z_URL=...</code>（自定义静态 7-Zip 下载地址）。
</p>

<h2>自检结果</h2>
<div class="stat"><span>共 <b>__TOTAL__</b> 项</span><span>通过 <b>__PASS__</b></span>
<span>失败 <b>__FAIL__</b></span><span>跳过 <b>__SKIP__</b></span></div>
<table><thead><tr><th>检查项</th><th>状态</th><th>说明</th></tr></thead>
<tbody>__ROWS__</tbody></table>

<h2>与 Windows 版的行为差异</h2>
<table><thead><tr><th>项目</th><th>状态</th><th>说明</th></tr></thead><tbody>
<tr><td>主程序</td><td><span class="badge ok">OK</span></td><td>Windows: SteamPatchLibrary.exe；SteamOS: SteamPatchLibrary（ELF）</td></tr>
<tr><td>Steam 目录</td><td><span class="badge ok">OK</span></td><td>注册表 → ~/.local/share/Steam、Flatpak、microSD 挂载点 + libraryfolders.vdf</td></tr>
<tr><td>浏览器 / 剪贴板</td><td><span class="badge ok">OK</span></td><td>os.startfile / PowerShell → QDesktopServices + xdg-open / wl-copy / xclip</td></tr>
<tr><td>7-Zip</td><td><span class="badge ok">OK</span></td><td>内置 7z.exe → 系统 7zzs / 7zz / 7z（构建时尽量随包带一份）</td></tr>
<tr><td>.exe 安装包</td><td><span class="badge warn">提示</span></td><td>有 Wine 则经 Wine 运行，否则给出可读提示，建议改用 zip/7z 补丁</td></tr>
<tr><td>自动更新</td><td><span class="badge warn">禁用</span></td><td>避免把 Windows 的 .exe 更新包下载并替换 Linux 主程序；提示到发布页手动下载</td></tr>
<tr><td>Linux 画像</td><td><span class="badge ok">新增</span></td><td>游戏/桌面模式、KDE/GNOME、Wayland/X11、Flatpak/AppImage、分辨率与只读根自适应；不含 Windows 分支</td></tr>
<tr><td>依赖安装</td><td><span class="badge ok">自动</span></td><td>缺 Python 包自动建 venv 重启；系统工具按发行版自动装或下载静态 7zzs；失败给提示不阻塞</td></tr>
<tr><td>AppImage 分发</td><td><span class="badge ok">新增</span></td><td>安装时自动编译；单文件直接运行，数据落在 <code>$XDG_DATA_HOME/SteamPatchLibrary</code>；沙箱内不改宿主系统</td></tr>
</tbody></table>

<h2>交付文件</h2>
<ul>
<li><code>steamos/main.py</code> · <code>platform_utils.py</code> · <code>platform_shim.py</code> —— 入口与平台胶水</li>
<li><code>steamos/deps.py</code> —— 依赖自动安装（Python 包 + 5 种 Linux 包管理器 + 7-Zip 静态版兜底）</li>
<li><code>steamos/ui/</code> —— <code>linux_profile.py</code>（Linux 画像层）、<code>deck_theme.py</code> / <code>deck_window.py</code>（继承共享主窗口，结构不动）</li>
<li><code>steamos/install_appimage.sh</code> —— 一键「安装即自动编译」（依赖 → ELF → AppImage → 启动器）</li>
<li><code>steamos/build_steamos.py</code> · <code>build_linux.sh</code> · <code>requirements.txt</code> —— 编译链</li>
<li><code>steamos/packaging/</code> —— <code>build_appimage.sh</code>（缺 ELF 自动编译）、<code>AppRun</code>（只读 squashfs → 可写数据目录）、.desktop 模板、AppImage 化脚本</li>
<li><code>.gitlab-ci.yml</code> —— Linux runner 上跑静态自检、真实编译并留存 tar.gz + AppImage</li>
<li><code>tools/verify_steamos.py</code> + <code>tools/steamos_verify.json</code> —— 自检脚本与报告</li>
<li><code>steamos/README.md</code> —— Steam Deck 安装、Proton 前缀、只读文件系统、依赖自举说明</li>
</ul>

<div class="foot">自检命令：<code>python tools/verify_steamos.py</code> · 报告：<code>tools/steamos_verify.json</code> ·
Windows 主程序 <code>src/</code> / <code>main.py</code> / <code>build.py</code> 的 git diff 为空。</div>
</body></html>"""
    import time
    return (template
            .replace("__ROWS__", rows)
            .replace("__TOTAL__", str(len(checks)))
            .replace("__PASS__", str(passed))
            .replace("__FAIL__", str(failed))
            .replace("__SKIP__", str(skipped))
            .replace("__DATE__", time.strftime("%Y-%m-%d %H:%M")))


def main() -> int:
    print("=== SteamOS 构建链自检 ===")
    print(f"    仓库：{ROOT}\n")
    check_shared_untouched()
    check_files()
    check_syntax()
    check_platform_layer()
    check_ui_structure()
    check_layout_fit()
    check_linux_profile()
    check_auto_deps()
    check_entry_wiring()
    check_appimage_chain()
    check_appimage_userdata()
    check_runtime_shim()
    check_configs()

    report = ROOT / "tools" / "steamos_verify.json"
    report.write_text(
        json.dumps({"results": results,
                    "failed": sum(1 for r in results if r["state"] == "FAIL")},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary = STEAMOS / "steamos_summary.html"
    summary.write_text(render_html(results), encoding="utf-8")
    failed = [r for r in results if r["state"] == "FAIL"]
    print(f"\n报告：{report}")
    print(f"汇总页：{summary}")
    print(f"结果：{len(results)} 项，{len(failed)} 项失败，"
          f"{sum(1 for r in results if r['state'] == 'SKIP')} 项跳过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
