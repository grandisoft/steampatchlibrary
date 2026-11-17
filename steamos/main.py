"""SteamPatchLibrary · SteamOS / Linux 版入口。

与 Windows 版的区别只有几层，主要代码全部共享：

  * ``src/``（仓库根）              —— 业务代码，一字不改，Windows 版同样在用
  * ``steamos/deps.py``             —— 缺依赖时自动安装（Python 包 + Linux 系统工具）
  * ``steamos/ui/linux_profile.py`` —— Linux 体系内跨平台画像（不做 Windows 兼容）
  * ``steamos/platform_shim.py``    —— 运行时替换 7 个平台相关的系统交互函数
  * ``steamos/ui/deck_theme.py`` / ``deck_window.py`` —— 字体、尺寸、触控等 UI 差异

``SteamDeckWindow`` 继续继承共享主窗口 ``src/ui/main_window.py``（结构不动）。
打包后产出一个不带后缀的 ELF：``SteamPatchLibrary``。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 源码运行时要能 import 到仓库根的 src/；PyInstaller 打包后模块已在 bundle 里
ROOT = Path(__file__).resolve().parents[1]
if not getattr(sys, "frozen", False) and str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 这两个模块只用标准库，必须先于 PySide6 导入：
# deps 可能在缺 Python 包时建 venv 并用新解释器重启本进程；
# linux_profile 要在 QApplication 创建前设置好 Qt 平台插件环境变量。
from steamos import deps                                   # noqa: E402
from steamos.ui import linux_profile as lp                 # noqa: E402


# app_root() 若因权限问题换了目录，main() 会把这句话写进日志，免得用户找不到旧配置
ROOT_NOTE = ""

#: 本次启动从安装包同步了多少配置（窗口建好后写进日志）
SEED_NOTE = ""

# 共享主窗口构造时会在 root 下建这些目录；预检里一起建好，避免它中途抛 PermissionError
_DATA_SUBDIRS = ("config", "cache", "downloads", "backups")


def _bundle_version() -> str:
    """包内 ``version.env`` 的版本号；读不到返回空串（此时每次启动都核对配置）。"""
    try:
        from src.version import FALLBACK_VERSION, read_version

        version = read_version()
        return "" if not version or version == FALLBACK_VERSION else version
    except Exception:  # noqa: BLE001 - 版本号取不到不能挡启动
        return ""


def _seed_user_data(root: Path, bundle: Path, version: str = "") -> None:
    """AppImage 启动：把只读 squashfs 里的配置 / 图标**按版本**同步到可写目录。

    共享主窗口会把 config/、downloads/、cache/、backups/ 和 settings.json
    全部写在 root 下，而 AppImage 挂载点是只读的，不能直接拿来当 root。
    同步规则见 ``steamos/seed.py``：同版本跳过，版本变化就补齐 / 覆盖，
    不删用户自建配置；播种只是锦上添花，失败只记一行 stderr，绝不阻断启动。
    """
    global SEED_NOTE
    from steamos import seed

    try:
        stats = seed.sync_seed(root, bundle / "usr" / "share" / "steampatchlibrary",
                               version)
    except OSError as exc:
        print(f"[SteamPatchLibrary] 播种失败（不影响启动）：{exc}", file=sys.stderr)
    else:
        if stats["copied"] or stats["updated"] or stats["errors"]:
            note = (f"配置库已从安装包同步到 v{version or '当前版本'}："
                    f"新增 {stats['copied']} 款、更新 {stats['updated']} 款"
                    + (f"，{len(stats['errors'])} 个文件下次启动重试"
                       if stats["errors"] else ""))
            SEED_NOTE = note
    for name in _DATA_SUBDIRS:
        try:
            (root / name).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(f"[SteamPatchLibrary] 建 {name}/ 失败：{exc}", file=sys.stderr)


def _probe_dir(root: Path) -> str:
    """真实探针：能建、能写、能 stat。返回空串表示可用，否则给出原因。

    不能用 ``root.is_dir()`` 或 ``os.access()`` 代替：目录属 root 且 700 时，
    Python 3.11 的 Path.stat() 会抛 EACCES（pathlib.py:1013），而
    ``mkdir(exist_ok=True)`` 对已存在目录同样要 stat 一次。写一次文件 + stat
    一次，才能把「只读挂载 / 属主不对 / 缺执行位」一次性测出来。
    """
    try:
        root.mkdir(parents=True, exist_ok=True)
        for name in _DATA_SUBDIRS:
            (root / name).mkdir(parents=True, exist_ok=True)
        probe = root / ".spl_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.stat()
        probe.unlink()
    except OSError as exc:
        return f"{type(exc).__name__}: {exc}"
    return ""


def _candidate_roots() -> list[Path]:
    """数据目录候选，按优先级：AppRun 指定 → XDG → ~/.local/share → $HOME → /tmp。"""
    out: list[Path] = []

    def add(path: Path) -> None:
        try:
            item = Path(path).expanduser()
            if item not in out:
                out.append(item)
        except (OSError, RuntimeError):
            pass

    env = os.environ.get("STEAMPATCH_DATA_DIR", "").strip()
    if env:
        add(Path(env))
    home = Path.home()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        add(Path(xdg) / "SteamPatchLibrary")
    add(home / ".local" / "share" / "SteamPatchLibrary")
    add(home / "SteamPatchLibrary-data")
    uid = getattr(os, "getuid", lambda: "user")()
    add(Path(tempfile.gettempdir()) / f"steampatchlibrary-{uid}")
    return out


def app_root() -> Path:
    """源码运行：仓库根；普通冻结版：ELF 同级目录；AppImage：可写用户数据目录。

    AppRun 会设置 STEAMPATCH_APPDIR（squashfs 挂载点）与
    STEAMPATCH_DATA_DIR（$XDG_DATA_HOME/SteamPatchLibrary）。Deck 上这个目录
    可能因曾用 sudo 启动而属了 root，此时自动回退到其它可写位置，而不是让
    Path.stat() 抛 EACCES 把整个程序带崩。
    """
    global ROOT_NOTE
    ROOT_NOTE = ""
    data_dir = os.environ.get("STEAMPATCH_DATA_DIR", "").strip()
    if not data_dir:
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve().parent
        return ROOT

    problems: list[str] = []
    bundle_version = _bundle_version()
    for index, candidate in enumerate(_candidate_roots()):
        try:
            root = candidate.resolve()
        except OSError as exc:
            problems.append(f"{candidate}: {exc}")
            continue
        problem = _probe_dir(root)
        if problem:
            problems.append(f"{root}: {problem}")
            continue
        if index:
            ROOT_NOTE = (f"原数据目录不可用，已回退到 {root}；旧目录里的配置与"
                         "下载不会自动迁移，修好权限后可手动复制回来。")
            print(f"[SteamPatchLibrary] {ROOT_NOTE}", file=sys.stderr)
        appdir = os.environ.get("STEAMPATCH_APPDIR", "").strip()
        if appdir:
            _seed_user_data(root, Path(appdir), bundle_version)
        return root

    detail = "；".join(problems[:3]) or "所有候选目录都不可访问"
    raise PermissionError(
        f"找不到可读写的数据目录：{detail}。\n"
        "桌面模式终端执行：\n"
        "  sudo chown -R \"$(id -un):$(id -gn)\" ~/.local/share/SteamPatchLibrary\n"
        "  chmod -R u+rwX ~/.local/share/SteamPatchLibrary"
    )


def _fatal_permission(exc: PermissionError) -> None:
    """权限类崩溃给人话提示，别再让 PyInstaller 只丢一行 [PYI-xxx:ERROR]。"""
    message = (
        "SteamPatchLibrary 启动失败：数据目录没有读写权限。\n\n"
        f"{exc}\n\n"
        "SteamOS / Steam Deck 上最常见的原因是曾用 sudo 启动，导致数据目录属了 root。\n"
        "桌面模式终端执行：\n"
        "  sudo chown -R deck:deck ~/.local/share/SteamPatchLibrary\n"
        "  chmod -R u+rwX ~/.local/share/SteamPatchLibrary\n\n"
        "免 sudo 快速验证（换一个全新的数据目录，AppImage 适用）：\n"
        "  XDG_DATA_HOME=\"$HOME/spl-data\" ./SteamPatchLibrary-linux-x64-v1.1.5.AppImage\n"
    )
    print(message, file=sys.stderr)
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
        app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.critical(None, "SteamPatchLibrary · 权限错误", message)
        app.processEvents()
    except Exception:  # noqa: BLE001 - 游戏模式下可能没有可用显示，stderr 已经够了
        pass


def main() -> int:
    """入口兜底：任何漏网的 PermissionError 都显示可操作的修复指引。"""
    try:
        return _run()
    except PermissionError as exc:
        _fatal_permission(exc)
        return 1


def _run() -> int:
    # 1) 依赖自动安装：缺 Python 包时装好并重启一次；冻结版直接跳过
    deps_result = deps.ensure_python_dependencies()
    if deps_result.get("action") == "failed":
        raise SystemExit(
            "[依赖] 自动安装 Python 依赖失败："
            f"{deps_result.get('detail', '未知原因')}\n"
            "请在桌面模式手动执行：\n"
            "  python3 -m venv steamos/.venv\n"
            "  steamos/.venv/bin/pip install -r steamos/requirements.txt\n"
            "  steamos/.venv/bin/python steamos/main.py"
        )

    # 2) Linux 体系内的 Qt 预处理（Wayland / gamescope / X11、XDG_RUNTIME_DIR）
    lp.preconfigure_qt()

    try:
        from PySide6.QtCore import Qt, QTimer              # noqa: E402
        from PySide6.QtWidgets import QApplication        # noqa: E402
    except ImportError as exc:
        raise SystemExit(
            f"[依赖] 无法加载 PySide6：{exc}\n"
            "请执行 `python -m steamos.deps`（会自动安装），"
            "或在桌面模式手动安装 steamos/requirements.txt。"
        ) from exc

    from steamos.platform_utils import (  # noqa: E402
        apply_app_font, platform_label, skipped_libraries,
    )
    from steamos import platform_shim                    # noqa: E402
    from steamos.ui.deck_window import SteamDeckWindow    # noqa: E402
    # 显式引用共享主窗口，确保 PyInstaller 把整个 src/ui 收进 bundle
    from src.ui import main_window as _shared_main_window  # noqa: E402,F401

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("SteamPatchLibrary")
    app.setOrganizationName("SteamPatchLibrary")
    apply_app_font(app)

    # 3) 有了 QApplication 才能读真实屏幕尺寸，补全画像
    profile = lp.detect_linux_profile(app)

    replaced = platform_shim.apply()
    platform_shim.ensure_ui_binding()

    window = SteamDeckWindow(app_root(), profile)
    window.show()

    def log(message: str) -> None:
        try:
            window.log(message)
        except Exception:  # noqa: BLE001 - 日志控件尚未就绪时忽略
            pass

    log(f"[平台] {platform_label()} 版，共享 src/ 业务代码；"
        f"已适配 {len(replaced)} 处系统交互差异。")
    log(f"[画像] {lp.profile_summary(profile)}")
    if ROOT_NOTE:
        log(f"[警告] {ROOT_NOTE}")
    if SEED_NOTE:
        log(f"[配置] {SEED_NOTE}")
    for item in skipped_libraries():
        log(f"[Steam] 已跳过不可访问的游戏库：{item}")
    if skipped_libraries():
        log("[Steam] 多为 SD 卡以 root 身份挂载；桌面模式执行 "
            "sudo chown -R deck:deck <库目录> 后重启即可重新识别。")

    def report_geometry() -> None:
        """把真实窗口尺寸与布局适配结果写进日志，方便分辨率问题排查。"""
        applied = getattr(window, "_layout_applied", None) or {}
        log(f"[窗口] 实际 {window.width()}×{window.height()}｜侧栏 "
            f"{applied.get('sidebar_width', '-')}px｜标题行 "
            f"{applied.get('title_rows', '-')} 行｜头图 "
            f"{window.header_label.width()}×{window.header_label.height()}｜"
            f"日志区高 {window.log_view.height()}px")

    QTimer.singleShot(600, report_geometry)

    # 4) 系统依赖（7-Zip / 字体 / xdg-open / 剪贴板 / Qt xcb 库）后台自动补齐，
    #    不阻塞启动；结果通过主线程 QTimer 轮询后写日志，避免跨线程操作 Qt 控件。
    job = deps.start_background_bootstrap()

    def poll_deps() -> None:
        if job.done.is_set():
            log(f"[依赖] {deps.summarize(job.result)}")
        else:
            QTimer.singleShot(400, poll_deps)

    app._deps_poll = poll_deps  # 保住闭包引用，避免被 GC
    QTimer.singleShot(400, poll_deps)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
