"""运行时平台胶水：把共享 ``src/`` 里 6 个 Windows 专属实现换成 Linux 版。

设计原则（用户要求）：**主要代码共享，Windows 版源码原封不动**。
本模块只在 SteamOS 版进程内做函数级替换，不写回磁盘、不影响仓库根的主程序。
共享的下载器、安装引擎、配置解析、备份回滚、头图、网盘识别、更新检查、
本地添加向导与全部业务模型都继续用 ``src/`` 的原件。

替换清单（都是「不改就跑不起来 / 会误操作」的点）：

===========================  ====================================================
共享模块                      为什么要换
===========================  ====================================================
steam.find_steam_path         原版只查注册表 + C:\\Program Files，Linux 上永远返回 None
steam.parse_library_folders   追加 microSD 库，并跳过 root 挂载导致的 EACCES 路径
sevenzip.find_7zip            原 PATH 列表只认 7za/7z，补上官方 Linux 版 7zzs/7zz
netdisk.open_resource_page    原版用 os.startfile()，Linux 上没有这个 API
netdisk.copy_to_clipboard     原版 PowerShell / clip.exe 回退，换成 wl-copy / xclip
installer.launch_installer    .exe 在 Linux 上需要 Wine；ELF 补可执行位；shlex posix
updater.can_self_update       禁止把 Windows 的 .exe 更新包下载并替换 Linux 主程序
===========================  ====================================================

UI 差异（字体 / 窗口尺寸 / 触控 / 游戏模式）不在这里，见 ``steamos/ui/``。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from steamos import platform_utils as pu

LogFn = __import__("typing").Callable[[str], None]

_APPLIED: dict[str, str] = {}


def _find_steam_path(override: str = "") -> Path | None:
    # 设置里手动指定的目录优先；绿色版 / 非标准位置靠它兜底。
    if override and str(override).strip():
        manual = Path(str(override).strip()).expanduser()
        if pu.looks_like_steam_root(manual):
            return manual
    for path in pu.steam_client_candidates():
        if pu.looks_like_steam_root(path):
            return path
    return None


def _find_7zip() -> Path | None:
    # 打包版优先用 bin/ 里随程序带的 Linux 静态版。
    # 注意：onedir 的 sys._MEIPASS 是「<程序目录>/_internal」，而 build_steamos.py
    # 把 7-Zip 放在 exe 同级的 bin/，所以两个位置都得查——只查 _MEIPASS 会让
    # tar.gz / 目录版永远找不到随包的 7-Zip。
    bases: list[Path] = []
    if getattr(sys, "frozen", False):
        try:
            bases.append(Path(sys.executable).resolve().parent / "bin")
        except OSError:
            pass
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            bases.append(Path(meipass) / "bin")
    for base in bases:
        for name in pu.sevenzip_names():
            candidate = base / name
            if candidate.is_file():
                return candidate
    # 源码运行：仓库根 assets/bin 里是 Windows exe，Linux 上直接走 PATH
    for name in pu.sevenzip_names():
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _open_resource_page(url: str, log: LogFn) -> bool:
    from src import netdisk
    _kind, key = netdisk.classify_url(url)
    provider = netdisk.PROVIDERS.get(key or "", {}) if key else {}
    name = provider.get("name", "下载源")
    log(f"正在用默认浏览器打开{name}资源页面 …")
    ok = pu.open_url(url)
    if ok:
        log("✓ 已打开资源页面，请按页面提示登录并下载补丁包")
    else:
        log("[提醒] 打开资源页面失败，请手动把链接复制到浏览器")
    return ok


def _launch_installer(patch, game_dir: Path, executable: Path, log: LogFn) -> str:
    import shlex
    from src.installer import InstallError

    executable = Path(executable)
    if not executable.exists():
        raise InstallError(f"安装包不存在：{executable}")
    args = shlex.split(patch.run_args, posix=True) if patch.run_args else []

    if executable.suffix.lower() in (".exe", ".msi"):
        wine = shutil.which("wine") or shutil.which("wine64")
        if not wine:
            raise InstallError(
                "SteamOS 上不能直接运行 Windows 安装包（.exe / .msi）。\n"
                "请在桌面模式用 Wine / Proton 手动运行该文件，或改用 zip / 7z "
                "格式的补丁包（archive 类型可直接自动安装）。"
            )
        cmd = [wine, str(executable), *args]
        log(f"通过 Wine 启动安装程序：{executable.name} {patch.run_args}".strip())
    else:
        pu.make_executable(executable)
        cmd = [str(executable), *args]
        log(f"启动安装程序：{executable.name} {patch.run_args}".strip())

    try:
        subprocess.Popen(
            cmd,
            cwd=str(game_dir if game_dir.exists() else executable.parent),
            shell=False,
            start_new_session=True,
        )
    except OSError as exc:
        raise InstallError(f"无法启动安装程序：{exc}") from exc
    return f"已启动 {executable.name}，请在安装向导中把目标目录设为：{game_dir}"


STEAMOS_PIPELINES_URL = (
    "https://gitlab.com/wknet1988/steampatchlibrary/-/pipelines"
)


def _can_self_update() -> tuple[bool, str]:
    """Linux 端不做自动替换：产物是 AppImage / tar.gz，替换方式与 Windows 的 ps1 不同。

    版本检查照旧可用，但 ``updater`` 只在「检测到本平台的新版本」时才提示升级；
    Linux 构建目前只发在 GitLab CI 的 job artifacts 里，Release / version.json
    里都是 Windows 包，所以 SteamOS 端不会被一个装不上的新版本反复打扰。
    万一将来 Linux 包也进了 Release，提示里直接给出流水线地址，
    省得用户去 Release 页找不到东西。
    """
    return False, (
        "SteamOS / Linux 版不支持自动替换主程序。"
        "请到仓库 GitLab CI 的流水线产物里下载最新的 Linux 包，解压覆盖即可"
        f"：{STEAMOS_PIPELINES_URL}"
    )


def apply() -> dict[str, str]:
    """在导入 UI 之前调用一次；返回「替换点 -> 说明」，便于启动日志与自检。"""
    if _APPLIED:
        return dict(_APPLIED)

    from src import installer, netdisk, sevenzip, steam, updater

    # Steam 目录探测
    def _accessible_library(path: Path) -> bool:
        """库目录可列、且 steamapps/ 可列；locate_game() 会去读里面的 appmanifest。"""
        if not pu.can_list_dir(path):
            return False
        apps = path / "steamapps"
        return not pu.safe_is_dir(apps) or pu.can_list_dir(apps)

    def _parse_library_folders(steam_path: Path) -> list[Path]:
        """VDF 里的库 + microSD 挂载点，逐个过滤掉当前用户访问不了的目录。

        不能调用原版 src/steam.py 的实现：它用 path.exists()，而 CI 用的
        Python 3.11 不忽略 EACCES。Steam Deck 上 /run/media/root/SteamLibrary
        这类 root 挂载的库会让它在窗口显示前抛 PermissionError。共享 src/
        一字不改，Linux 侧自己解析 VDF 并跳过不可访问的库。
        """
        libs: list[Path] = []
        vdf = steam_path / "steamapps" / "libraryfolders.vdf"
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = ""
        for match in steam._PATH_RE.finditer(text):
            path = Path(steam._unescape_vdf(match.group(1)))
            if path in libs:
                continue
            if not pu.safe_exists(path):
                # 已卸载的库与「root 挂载导致 os.stat 抛 EACCES」在 3.11 下
                # 都只表现为取不到，外置挂载点留一行线索方便用户排查。
                if str(path).startswith(("/run/media/", "/media/", "/mnt/")):
                    pu.note_skipped_library(path, "路径不存在或当前用户无权访问")
                continue
            if not _accessible_library(path):
                pu.note_skipped_library(path, "VDF 登记的游戏库不可访问")
                continue
            libs.append(path)
        for path in pu.extra_library_candidates():
            if path in libs or not _accessible_library(path):
                continue
            if pu.looks_like_steam_root(path):
                libs.append(path)
        if pu.safe_exists(steam_path) and steam_path not in libs:
            libs.insert(0, steam_path)
        return libs

    steam.find_steam_path = _find_steam_path
    steam.parse_library_folders = _parse_library_folders

    # 7-Zip
    sevenzip._CACHED = None       # 清掉共享模块里可能已缓存的「找不到」
    sevenzip.find_7zip = _find_7zip

    # 网盘：剪贴板 + 打开浏览器
    netdisk.copy_to_clipboard = pu.copy_to_clipboard
    netdisk.open_resource_page = _open_resource_page

    # 安装器
    installer.launch_installer = _launch_installer
    try:
        from src.ui import main_window
        main_window.launch_installer = _launch_installer   # from-import 已绑定的那份
    except ImportError:  # pragma: no cover - UI 稍后才导入时由入口再补
        pass

    # 更新器
    updater.can_self_update = _can_self_update

    _APPLIED.update({
        "steam.find_steam_path": "Linux/SteamOS 客户端目录",
        "steam.parse_library_folders": "追加 microSD 游戏库",
        "sevenzip.find_7zip": "7zzs / 7zz / 7z / 7za",
        "netdisk.copy_to_clipboard": "Qt + wl-copy/xclip",
        "netdisk.open_resource_page": "QDesktopServices + xdg-open",
        "installer.launch_installer": "Wine / ELF + posix shlex",
        "updater.can_self_update": "禁用（避免下载 Windows exe）",
    })
    return dict(_APPLIED)


def ensure_ui_binding() -> None:
    """入口在导入主窗口后调用，确保 from-import 绑定的安装器函数也被替换。"""
    try:
        from src.ui import main_window
        main_window.launch_installer = _launch_installer
    except ImportError:  # pragma: no cover
        pass
