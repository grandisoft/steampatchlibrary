"""版本号读取。

唯一来源是仓库根目录的 ``version.env``（随程序一起打包），代码里不再写死版本号。
查找顺序：

1. ``sys._MEIPASS/version.env`` —— 打包后嵌入包内的那份（单文件 exe、onedir 的 ``_internal``）
2. ``可执行文件同级/version.env`` —— 目录版/绿色版手动放置时的覆盖
3. ``仓库根/version.env`` —— 源码直接运行

为了兼容手写，解析器接受这几种写法：``APP_VERSION=1.1.1``、``VERSION=1.1.1``、
``VERSION: 1.1.1``、单独一行 ``1.1.1``，以及 JSON ``{"version": "1.1.1"}``；``#`` 开头为注释。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

VERSION_FILE_NAME = "version.env"
#: 三处都读不到时的兜底值（界面上会明显看出异常，不会静默沿用旧版本号）
FALLBACK_VERSION = "0.0.0"

#: 程序名（进程名、包内可执行文件名、桌面启动器都用它，不带版本号）
APP_NAME = "SteamPatchLibrary"

#: 产物文件名里的平台段：`SteamPatchLibrary-<平台>-v<版本>.<后缀>`
PLATFORM_TAGS = {
    "windows": "windows-x64",
    "linux": "linux-x64",
}

_KEY = re.compile(r"^\s*(?:APP_VERSION|VERSION)\s*[=:]\s*(.+)$", re.IGNORECASE)
_VALID = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]*$")


def _clean(raw: str) -> str:
    """去掉引号、行尾注释与空白，返回合法版本号；不合法返回空串。"""
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    value = value.split("#", 1)[0].strip()
    if not _VALID.match(value):
        return ""
    # 允许写 v1.2.0，但对外统一成 1.2.0（界面会再拼一次 "v"）
    if value[:1] in ("v", "V") and _VALID.match(value[1:]):
        value = value[1:]
    return value


def parse_version_text(text: str) -> str | None:
    """从配置文件内容里取出版本号，取不到返回 ``None``。"""
    stripped = text.strip()
    if not stripped:
        return None
    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            for key in ("version", "APP_VERSION", "VERSION"):
                value = data.get(key)
                if isinstance(value, str) and _clean(value):
                    return _clean(value)
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _KEY.match(line)
        if match:
            value = _clean(match.group(1))
            if value:
                return value
            continue
        value = _clean(line)
        if value:
            return value
    return None


def version_file_candidates() -> list[Path]:
    """按优先级列出可能的配置文件路径（不保证存在）。"""
    paths: list[Path] = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        paths.append(Path(bundle) / VERSION_FILE_NAME)
    if getattr(sys, "frozen", False):
        try:
            paths.append(Path(sys.executable).resolve().parent / VERSION_FILE_NAME)
        except OSError:
            pass
    # 源码运行：src/version.py 的上两级就是仓库根
    paths.append(Path(__file__).resolve().parents[1] / VERSION_FILE_NAME)
    return paths


def read_version() -> str:
    """读取当前版本号；全部候选都读不到时返回 ``FALLBACK_VERSION``。"""
    for path in version_file_candidates():
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        value = parse_version_text(text)
        if value:
            return value
    return FALLBACK_VERSION


def artifact_stem(platform: str) -> str:
    """发布产物文件名主干：``SteamPatchLibrary-windows-x64-v1.1.2``。

    注意：Windows 主程序 exe **不用**这套名字，固定叫 ``SteamPatchLibrary.exe``；
    这里只给 7z 完整包、AppImage、tar.gz 等「发布包装物」用。
    ``platform`` 既可用短名（windows / linux），也可直接给 PLATFORM_TAGS 里的
    完整标签（windows-x64 / linux-x64）；给别的值就原样当标签用。
    """
    key = str(platform or "").strip().lower()
    tag = PLATFORM_TAGS.get(key, key or "unknown")
    return f"{APP_NAME}-{tag}-v{read_version()}"


def artifact_name(platform: str, suffix: str) -> str:
    """完整产物名，``suffix`` 带点：``.7z`` / ``.tar.gz`` / ``.AppImage``。"""
    tail = suffix if suffix.startswith(".") else f".{suffix}"
    return artifact_stem(platform) + tail
