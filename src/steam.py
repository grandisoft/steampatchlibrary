"""Steam 客户端与游戏安装目录探测（Windows）。

优先读注册表，其次回退到常见安装路径；支持 libraryfolders.vdf 多游戏库，
再通过 appmanifest_<appid>.acf 精确找到游戏目录。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

try:
    import winreg  # type: ignore
except ImportError:  # pragma: no cover - 非 Windows 平台
    winreg = None  # type: ignore


_PATH_RE = re.compile(r'"path"\s*"((?:[^"\\]|\\.)*)"', re.IGNORECASE)
_INSTALLDIR_RE = re.compile(r'"installdir"\s*"((?:[^"\\]|\\.)*)"', re.IGNORECASE)
_NAME_RE = re.compile(r'"name"\s*"((?:[^"\\]|\\.)*)"', re.IGNORECASE)


def _unescape_vdf(value: str) -> str:
    """VDF 里路径写作 D:\\\\SteamLibrary，需要还原成 D:\\SteamLibrary。"""
    return value.replace(r"\\", "\\").replace(r"\"", '"').replace(r"\n", "\n")


@dataclass
class SteamInfo:
    steam_path: Path | None
    libraries: list[Path]
    message: str = ""

    @property
    def found(self) -> bool:
        return self.steam_path is not None and self.steam_path.exists()


def find_steam_path() -> Path | None:
    candidates: list[Path] = []
    if winreg is not None and os.name == "nt":
        for hive, key, values in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", ("SteamPath", "InstallPath")),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", ("InstallPath", "SteamPath")),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", ("InstallPath", "SteamPath")),
        ):
            try:
                with winreg.OpenKey(hive, key) as hkey:
                    for value_name in values:
                        try:
                            value, _ = winreg.QueryValueEx(hkey, value_name)
                            if value:
                                candidates.append(Path(str(value)))
                        except OSError:
                            continue
            except OSError:
                continue

    for env_name in ("STEAM_PATH", "ProgramFiles(x86)", "ProgramFiles"):
        value = os.environ.get(env_name)
        if value:
            candidates.append(Path(value) / "Steam" if "ProgramFiles" in env_name else Path(value))
    candidates.extend([
        Path(r"C:\Program Files (x86)\Steam"),
        Path(r"C:\Program Files\Steam"),
        Path(r"D:\Steam"),
    ])

    for path in candidates:
        if (path / "steam.exe").exists() or (path / "steamapps").exists():
            return path
    return None


def parse_library_folders(steam_path: Path) -> list[Path]:
    """返回所有游戏库根目录（含 Steam 本体所在库）。"""
    libs: list[Path] = []
    vdf = steam_path / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
            for match in _PATH_RE.finditer(text):
                path = Path(_unescape_vdf(match.group(1)))
                if path.exists() and path not in libs:
                    libs.append(path)
        except OSError:
            pass
    if steam_path.exists() and steam_path not in libs:
        libs.insert(0, steam_path)
    return libs


def discover() -> SteamInfo:
    steam_path = find_steam_path()
    if steam_path is None:
        return SteamInfo(None, [], "未检测到 Steam 客户端，可在配置里用 installDir 手动指定游戏目录")
    libs = parse_library_folders(steam_path)
    return SteamInfo(steam_path, libs, f"已发现 Steam：{steam_path}（{len(libs)} 个游戏库）")


@dataclass
class GamePathResult:
    path: Path | None
    reason: str = ""
    manifest_name: str = ""

    @property
    def found(self) -> bool:
        return self.path is not None and self.path.exists()


def locate_game(appid: str, info: SteamInfo, override: str = "") -> GamePathResult:
    """定位游戏根目录。override 支持绝对路径，优先于自动探测。"""
    if override:
        candidate = Path(override)
        if candidate.is_absolute() and candidate.exists():
            return GamePathResult(candidate, "配置中手动指定的目录")
        # 相对路径按每个库下的 steamapps/common/ 解析
        for lib in info.libraries:
            candidate = lib / "steamapps" / "common" / override
            if candidate.exists():
                return GamePathResult(candidate, "配置中手动指定的目录")
        return GamePathResult(None, f"手动指定的目录不存在：{override}")

    if not info.found:
        return GamePathResult(None, info.message)

    manifest = f"appmanifest_{appid}.acf"
    for lib in info.libraries:
        acf = lib / "steamapps" / manifest
        if not acf.exists():
            continue
        try:
            text = acf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        match = _INSTALLDIR_RE.search(text)
        name_match = _NAME_RE.search(text)
        if not match:
            continue
        install_dir = _unescape_vdf(match.group(1))
        game_dir = lib / "steamapps" / "common" / install_dir
        if game_dir.exists():
            return GamePathResult(
                game_dir,
                "已从游戏库自动定位",
                name_match.group(1) if name_match else "",
            )
    return GamePathResult(None, f"未在已安装列表中找到 APPID {appid}（游戏可能未安装）")
