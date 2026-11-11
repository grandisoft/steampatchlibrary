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
import shutil
import sys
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


def _seed_user_data(root: Path, bundle: Path) -> None:
    """AppImage 首次启动：把只读 squashfs 里的默认配置 / 图标播种到可写目录。

    共享主窗口会把 config/、downloads/、cache/、backups/ 和 settings.json
    全部写在 root 下，而 AppImage 挂载点是只读的，不能直接拿来当 root。
    """
    seed = bundle / "usr" / "share" / "steampatchlibrary"
    for name in ("config", "assets"):
        source, target = seed / name, root / name
        if not source.is_dir():
            continue
        # 已有内容就保留（用户可能改过配置）；目录被清空时才重新播种
        if target.is_dir() and any(target.iterdir()):
            continue
        try:
            if target.is_dir():
                shutil.rmtree(target)
            shutil.copytree(source, target)
        except OSError:
            pass
    for name in ("cache", "downloads", "backups"):
        try:
            (root / name).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


def app_root() -> Path:
    """源码运行：仓库根；普通冻结版：ELF 同级目录；AppImage：可写用户数据目录。

    AppRun 会设置 STEAMPATCH_APPDIR（squashfs 挂载点）与
    STEAMPATCH_DATA_DIR（$XDG_DATA_HOME/SteamPatchLibrary），后者可写。
    """
    data_dir = os.environ.get("STEAMPATCH_DATA_DIR", "").strip()
    if data_dir:
        root = Path(data_dir).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        appdir = os.environ.get("STEAMPATCH_APPDIR", "").strip()
        if appdir:
            _seed_user_data(root, Path(appdir))
        return root
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return ROOT


def main() -> int:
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

    from steamos.platform_utils import apply_app_font, platform_label  # noqa: E402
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
