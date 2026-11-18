"""版本检查与自我更新。

检查（三源回退，任一可用即可）
  1. GitLab Releases API：拿到 tag、更新说明、安装包直链、体积与 sha256；
  2. 仓库里的 version.json（GitLab raw）：API 不可用时的兜底；
  3. 同一份 version.json 走 Repository Files API：换一条 URL 再试。

  仓库已从 GitHub 迁到 GitLab；jsDelivr 不支持 GitLab（/gl/ 返回 404），
  所以第三条源换成 GitLab 自家的文件 API。Release JSON 两种格式都认：
  GitLab 的 ``assets.links`` / ``description``，以及旧 GitHub 的 ``assets[]`` / ``body``，
  迁移期与历史数据都不会解析失败。

更新（Windows 单文件 exe）
  程序自己占着 exe，没法就地覆盖，所以下载到临时目录后交给一个 PowerShell 脚本：
  等当前进程退出 → 覆盖 exe（带重试，防杀软/索引服务临时占用）→ 启动新版本。
  脚本用 UTF-8 BOM 写盘，路径含中文也不会乱码。

  发布资产有两种：`SteamPatchLibrary.exe`（单文件，按约定不带平台与版本号）与
  `SteamPatchLibrary-windows-x64-vX.Y.Z.7z`（完整包 = 主程序 + 全部配置）。
  优先用完整包，下完就地解出主程序再走替换流程；包里只有主程序会被取出，
  配置一律交给启动时的仓库同步处理，绝不覆盖用户改过的文件。
  （7z 包名带平台与版本，包内与装好的程序本体始终叫 `SteamPatchLibrary.exe`。）

仅配置包（全平台通用）
  只改配置库、不动程序时，发布一个名字里带 ``_config`` 的 7z
  （``SteamPatchLibrary-config-v1.2.0_fix1.7z``），**不升版本号**：版本号取
  「当前完整版本 + ``_fixN``」。它不含程序本体，因此：

  * 平台无关 —— 不按平台名过滤，Windows / SteamOS 共用同一个包；
  * 只对**同一主版本**的客户端有意义 —— 给 1.1.9 的用户推 1.2.0_fix1 只会换配置、
    程序还是旧的，所以这类客户端要继续拿 1.2.0 完整包（Release 列表会往前找一条）；
  * 应用方式不同 —— 就地解出 ``config/`` 与 ``cache/headers/`` 覆盖到程序目录，
    **不替换 exe、不重启**，随后重载游戏库；旧文件备份到
    ``backups/config-update-<时间戳>/``；
  * 应用后会记下 ``cache/config_version.json``，下次比较版本时把「已应用的配置包
    版本」和程序版本取较新的那个，否则同一个 fix 会反复提示。

平台判定
  资产名里带平台标识（`windows` / `linux` / `win64` / `appimage` …）就按标识判定：
  别的平台一律跳过，标了本平台的优先于没标的；名字里没有平台标识的老资产
  （如裸 `SteamPatchLibrary.exe`）退回按扩展名挑选。这样 Release 上同时挂
  Windows 与 Linux 产物时，不会再靠资产在 JSON 里的先后顺序决胜负。

  **版本检测同样按平台**：只有「远端版本号更新」且「该版本有本平台可下载的
  安装包」两个条件同时成立，才算检测到新版本、才会弹升级提示。别的平台发了
  新版（哪怕版本号更高）只写一行日志，不打扰本平台用户。

安全检查
  - 体积必须与 Release 里声明的一致；
  - 有 sha256 就校验，不一致直接丢弃；
  - 落地前确认文件头：exe 是 MZ，7z 包是 `7z¼¯'\x1c`；解出来的 exe 再核一次 MZ。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from . import __version__
from .repo_sync import GL_API, PROJECT_ID, REPO, REPO_URL, make_session
from .version import PLATFORM_TAGS

#: GitLab 没有 /releases/latest，用「按发布时间倒序取若干条」达到同样效果。
#: 一次多取几条：最新一条可能只是仅配置包，旧版本客户端要往前找到上一个完整包。
_API_RELEASES = (f"{GL_API}/projects/{PROJECT_ID}/releases"
                 "?order_by=released_at&sort=desc&per_page=8")
#: 最多往下翻几条 Release（够「几个配置修订 + 一次完整包」用了）
_RELEASE_SCAN = 8
_RAW_VERSION = f"{REPO_URL}/-/raw/main/version.json"
_API_VERSION = (f"{GL_API}/projects/{PROJECT_ID}"
                "/repository/files/version.json/raw?ref=main")

PAGE_URL = f"{REPO_URL}/-/releases"
CHECK_TIMEOUT = (6, 15)
DOWNLOAD_TIMEOUT = (10, 90)
CHUNK = 128 * 1024

# 完整包（主程序 + 配置）用 7z，压缩率比单文件 exe 高；解包只取主程序
PACKAGE_SUFFIX = ".7z"
MAGIC_EXE = b"MZ"
MAGIC_7Z = b"7z\xbc\xaf\x27\x1c"

#: 仅配置包的标记：文件名里带 `_config`（也认 `-config`），
#: 约定名 `SteamPatchLibrary_config_v1.2.0_fix1.7z`
CONFIG_PACKAGE_MARK = "_config"
_CONFIG_PACKAGE_RE = re.compile(r"[-_]config(?:[-_.]|$)", re.I)
#: 仅配置包通道总开关。2026-11-18 用户决定回到「只发完整包」的旧机制：
#: 整条通道（识别 / 下载 / 就地应用 / `_fixN` 比较 / tools/config_release.py）的代码
#: 全部保留，把这里改成 True 就重新生效，别的地方一个字都不用动。
CONFIG_UPDATE_ENABLED = False

#: 仅配置包的修订号后缀：`1.2.0_fix3`（也认 `-fix3`）
_FIX_SUFFIX = re.compile(r"[-_]fix\s*(\d+)", re.I)
#: 仅配置包解出来的配置落在这两个目录（相对程序根）
CONFIG_SUBDIR = "config"
HEADER_SUBDIR = ("cache", "headers")
#: 记录「本机已应用到哪个配置包版本」，避免同一个 fix 反复提示
CONFIG_VERSION_MARKER = ("cache", "config_version.json")
#: 仅配置包的体积下限：只改几份配置的修订包可以只有几 KB，
#: 真正把关的是 7z 文件头 + SHA256，这里只挡住空包 / 错误页面
CONFIG_MIN_BYTES = 4 * 1024

ProgressFn = Callable[[int, int], None]
CancelFn = Callable[[], bool]
LogFn = Callable[[str], None]


class UpdateError(Exception):
    """无法完成更新（下载失败、校验不过、环境不支持等）。"""


@dataclass
class ReleaseInfo:
    version: str
    tag: str = ""
    title: str = ""
    notes: str = ""
    published_at: str = ""
    page_url: str = PAGE_URL
    asset_name: str = "SteamPatchLibrary.exe"
    asset_url: str = ""
    asset_size: int = 0
    asset_sha256: str = ""
    #: 挑中的资产是不是「仅配置包」：只覆盖配置库，不替换程序本体
    is_config_only: bool = False

    @property
    def has_asset(self) -> bool:
        return bool(self.asset_url)


@dataclass
class CheckResult:
    ok: bool = False
    info: ReleaseInfo | None = None
    source: str = ""
    message: str = ""
    #: 本次比较用的本机版本（程序版本与已应用配置包取较新），空则回落到 __version__
    local: str = ""

    @property
    def has_update(self) -> bool:
        return bool(self.ok and has_applicable_update(self.info, self.local or __version__))


# ------------------------------------------------------------------ 版本比较
def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.0' / '1.2' / '1.2.0-beta' / '1.2.0_fix2' -> (1, 2, 0)；无法解析返回空元组。"""
    raw = str(text or "").strip().lstrip("vV")
    if not raw:
        return ()
    raw = _FIX_SUFFIX.sub("", raw)      # 仅配置包的修订号不参与数字段解析
    core = re.split(r"[-+_]", raw, maxsplit=1)[0]
    parts = re.findall(r"\d+", core)
    return tuple(int(p) for p in parts[:4]) if parts else ()


def split_version(text: str) -> tuple[tuple[int, ...], int]:
    """拆成（主版本, fix 序号）：``1.2.0_fix3`` -> ``((1, 2, 0), 3)``。

    没有 ``_fixN`` 的版本 fix 记 0，所以 ``1.2.0`` < ``1.2.0_fix1``。
    """
    match = _FIX_SUFFIX.search(str(text or ""))
    return parse_version(text), int(match.group(1)) if match else 0


def _compare_base(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    """主版本元组比较（短的一侧补 0）：返回 -1 / 0 / 1。"""
    width = max(len(left), len(right))
    left += (0,) * (width - len(left))
    right += (0,) * (width - len(right))
    return (left > right) - (left < right)


def is_newer(remote: str, local: str = __version__) -> bool:
    """远端版本是否比本地新。主版本相同时比 ``_fixN`` 序号。"""
    remote_base, remote_fix = split_version(remote)
    local_base, local_fix = split_version(local)
    if not remote_base or not local_base:
        return False
    order = _compare_base(remote_base, local_base)
    if order:
        return order > 0
    return remote_fix > local_fix


def max_version(*versions: str) -> str:
    """取一组版本号里最新的那个；都解析不了返回第一个。"""
    best = ""
    for item in versions:
        text = str(item or "").strip()
        if not text or not split_version(text)[0]:
            continue
        if not best or is_newer(text, best):
            best = text
    return best or (str(versions[0]) if versions else "")


def update_kind(info: ReleaseInfo | None, local: str = __version__) -> str:
    """这条更新属于哪种：``full``（换程序）/ ``config``（只换配置）/ ``''``（不适用）。

    仅配置包不含程序本体，只对**同一主版本**的客户端有意义：给 1.1.9 的用户推
    ``1.2.0_fix1`` 只会换掉配置、程序还是旧的，必须让它继续去拿 1.2.0 完整包。
    ``CONFIG_UPDATE_ENABLED`` 为 False 时这类包直接判为「不适用」。
    """
    if info is None or not info.has_asset:
        return ""
    remote_base, remote_fix = split_version(info.version)
    local_base, local_fix = split_version(local)
    if not remote_base or not local_base:
        return ""
    order = _compare_base(remote_base, local_base)
    if info.is_config_only:
        if not CONFIG_UPDATE_ENABLED:
            return ""          # 通道停用：只认完整包，配置包一律不算更新
        # 只覆盖同主版本，且修订号必须比本机已应用的高
        if order != 0 or remote_fix <= local_fix:
            return ""
        return "config"
    if order > 0:
        return "full"
    if order == 0 and remote_fix > local_fix:
        # 完整包理论上不带 _fix；真带了就按「同版本更高修订」处理
        return "full"
    return ""


def has_applicable_update(info: ReleaseInfo | None, local: str = __version__) -> bool:
    """是否检测到「本平台可用」的新版本，这是弹升级提示的唯一判据。

    两个条件缺一不可：版本号比本地新，且该版本有本平台可下载的包。
    远端只发布了别的平台的包时，版本号再高也不算更新，不提示、不写跳过记录。
    仅配置包另加一条：主版本必须与本机一致（详见 ``update_kind``）。
    """
    return bool(update_kind(info, local))


# ------------------------------------------------------------------ 解析
#: 资产名里的平台标识 -> 平台短名。程序名（SteamPatchLibrary）本身不含这些词，
#: 所以直接在整串文件名里找子串就够了。注意别把裸 "win" 收进来：`darwin` 里也有。
PLATFORM_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("windows", ("windows", "win64", "win32", "win-x64", "win-x86")),
    ("linux", ("linux", "steamos", "appimage", "flatpak", "ubuntu", "fedora")),
)

PLATFORM_LABELS = {"windows": "Windows", "linux": "Linux / SteamOS"}


def detect_platform_in_name(name: str) -> str:
    """从资产名里认平台，返回 ``windows`` / ``linux``；认不出返回空串。"""
    low = str(name or "").lower()
    for key, words in PLATFORM_WORDS:
        if any(word in low for word in words):
            return key
    return ""


def current_platform() -> str:
    """当前运行平台，短名与 ``version.PLATFORM_TAGS`` 对齐。"""
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return sys.platform.split("-", 1)[0]


def platform_label(platform: str | None = None) -> str:
    """给界面文案用的平台名。"""
    key = (platform or current_platform()).lower()
    return PLATFORM_LABELS.get(key, key or "当前平台")


def is_package(name: str) -> bool:
    """资产名是不是完整包（7z）。"""
    return str(name or "").lower().endswith(PACKAGE_SUFFIX)


def is_config_package(name: str) -> bool:
    """资产名是不是「仅配置包」（带 `_config` 的 7z，全平台通用）。"""
    low = str(name or "").lower()
    return bool(_CONFIG_PACKAGE_RE.search(low)) and is_package(low)


def file_name_of(url: str) -> str:
    """从下载地址里取文件名（去掉查询串与锚点）。"""
    tail = str(url or "").rsplit("/", 1)[-1]
    return tail.split("?", 1)[0].split("#", 1)[0]


def _asset_rank(name: str, platform: str, include_config: bool = True) -> int:
    """资产优先级；返回 ``-1`` 表示不适用于当前平台，应当跳过。

    仅配置包不含程序本体、天然跨平台，所以**不按平台过滤**并且排在最前：
    Release 上出现它就说明这次发的是配置修订，该拿的就是它。
    其余文件名带平台标识时以标识为准（别的平台直接排除，标了本平台的再加分）；
    没带标识就沿用原来的扩展名规则：7z 优于 exe，名字里带程序名的再往前。

    ``include_config=False`` 用于「这一条 Release 同时挂了配置包与完整包」的兜底：
    配置包对当前客户端不适用时，还能从同一条里挑出完整包。
    """
    if is_config_package(name):
        # 仍然认得出来（好让日志说清「只是配置包、本次不提示」），
        # 适不适用由 ``update_kind`` 依 CONFIG_UPDATE_ENABLED 决定
        return 10 if include_config else -1
    tagged = detect_platform_in_name(name)
    if tagged and tagged != platform:
        return -1
    if is_package(name):
        rank = 2
    elif str(name or "").lower().endswith(".exe"):
        if platform != "windows":
            return -1      # 裸 exe 没写平台，但格式本身就只适用于 Windows
        rank = 1
    else:
        return -1
    if tagged:
        rank += 4          # 明确标注本平台的，压过没标平台的老资产
    if REPO.lower() in str(name or "").lower():
        rank += 2
    return rank


#: GitLab 的 Release asset link 不带体积与摘要；发布脚本会把它们写进说明里的
#: SPL_META 块，客户端据此维持「体积 + SHA256」两道校验，不因迁移而降级。
_META_BLOCK = re.compile(r"<!--\s*SPL_META\s*(.*?)-->", re.S | re.I)
_SHA_TEXT = re.compile(r"\bsha256:\s*([0-9a-fA-F]{64})\b")


def _description_meta(text: str) -> dict[str, str]:
    """从发布说明里取 ``key: value`` 形式的元数据（优先 SPL_META 块）。"""
    meta: dict[str, str] = {}
    block = _META_BLOCK.search(text or "")
    body = block.group(1) if block else (text or "")
    for line in body.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta.setdefault(key.strip().lower(), value.strip())
    return meta


def _release_candidates(payload: dict) -> list[dict]:
    """把 GitLab / GitHub 两种 Release JSON 归一成资产候选列表。"""
    notes = str(payload.get("description") or payload.get("body") or "")
    meta = _description_meta(notes)
    raw_size = str(meta.get("size") or "")
    meta_size = int(raw_size) if raw_size.isdigit() else 0
    meta_sha = str(meta.get("sha256") or "")
    if not meta_sha:
        found = _SHA_TEXT.search(notes)
        meta_sha = found.group(1) if found else ""
    meta_name = str(meta.get("package") or "")

    raw = payload.get("assets")
    out: list[dict] = []
    if isinstance(raw, dict):                 # GitLab: {"count", "sources", "links"}
        for link in raw.get("links") or []:
            if not isinstance(link, dict):
                continue
            name = str(link.get("name") or "")
            # SPL_META 只描述主包；挂了多个资产时别把主包的体积/摘要串给别的包
            use_meta = not meta_name or name == meta_name
            out.append({
                "name": name,
                "url": str(link.get("direct_asset_url") or link.get("url") or ""),
                "size": int(link.get("size") or (meta_size if use_meta else 0) or 0),
                "sha": str(link.get("sha256") or (meta_sha if use_meta else "")),
            })
        # sources 是 GitLab 自动生成的源码归档（tar.gz / zip），
        # _asset_rank 本来就会排除，不必混进来。
    elif isinstance(raw, list):               # 旧 GitHub: [{"name", ...}]
        for asset in raw:
            if not isinstance(asset, dict):
                continue
            digest = str(asset.get("digest") or "")
            sha = digest.split(":", 1)[1] if digest.lower().startswith("sha256:") else ""
            out.append({
                "name": str(asset.get("name") or ""),
                "url": str(asset.get("browser_download_url") or ""),
                "size": int(asset.get("size") or 0),
                "sha": sha or meta_sha,
            })
    return out


def parse_release(payload: dict, platform: str | None = None,
                  include_config: bool = True) -> ReleaseInfo | None:
    """解析 Release JSON（GitLab ``assets.links`` 与旧 GitHub ``assets[]`` 都认）。

    先按资产名里的平台标识筛掉别的平台，再挑完整包 `.7z`（主程序 + 配置，
    体积更小），没有才退回裸 `.exe`。``platform`` 缺省取当前运行平台；
    ``include_config=False`` 时忽略仅配置包，只挑能换程序的包。
    """
    if not isinstance(payload, dict):
        return None
    tag = str(payload.get("tag_name") or "").strip()
    version = tag.lstrip("vV") or str(payload.get("name") or "").strip()
    if not parse_version(version):
        return None

    target = (platform or current_platform()).lower()
    best: dict | None = None
    best_rank = -1
    for asset in _release_candidates(payload):
        rank = _asset_rank(asset["name"], target, include_config)
        if rank < 0:
            continue
        if rank > best_rank:
            best, best_rank = asset, rank
    if best is None:
        return None

    asset_name = str(best["name"] or "SteamPatchLibrary.exe")
    config_only = is_config_package(asset_name)
    if not config_only and _FIX_SUFFIX.search(version):
        # 同一条 Release 里挑到的是完整包：`_fixN` 属于那次的配置包修订，
        # 完整包本身还是基版本，别让版本号虚高（否则同版本用户会被反复提示下载）。
        version = ".".join(str(part) for part in parse_version(version))

    notes = str(payload.get("description") or payload.get("body") or "")
    return ReleaseInfo(
        version=version,
        tag=tag,
        title=str(payload.get("name") or tag),
        notes=notes,
        published_at=str(payload.get("released_at") or payload.get("published_at") or ""),
        page_url=str(payload.get("html_url") or (f"{PAGE_URL}/{tag}" if tag else PAGE_URL)),
        asset_name=asset_name,
        asset_url=str(best["url"] or ""),
        asset_size=int(best["size"] or 0),
        asset_sha256=str(best["sha"] or ""),
        is_config_only=config_only,
    )


def parse_version_file(payload: dict, platform: str | None = None) -> ReleaseInfo | None:
    """解析仓库根目录的 version.json（API 限流时的兜底来源）。

    `package` 字段是完整包（7z），有就用它；老客户端只认 `asset`（裸 exe），互不影响。

    包名（没写就取下载地址末段）里带平台标识且不是本平台时，保留版本信息但清空
    下载地址；`fetch_latest` 会据此判定「本平台没有新版本」，不弹升级提示。
    """
    if not isinstance(payload, dict):
        return None
    version = str(payload.get("version") or "").strip().lstrip("vV")
    if not parse_version(version):
        return None
    target = (platform or current_platform()).lower()
    tag = PLATFORM_TAGS.get(target, target)
    package = str(payload.get("package") or "")
    if package:
        asset_name = str(payload.get("package_name") or file_name_of(package)
                         or f"SteamPatchLibrary-{tag}-v{version}.7z")
        asset_url = package
        asset_size = int(payload.get("package_size") or 0)
        asset_sha256 = str(payload.get("package_sha256") or "")
    else:
        asset_url = str(payload.get("asset") or "")
        asset_name = str(payload.get("asset_name") or file_name_of(asset_url)
                         or "SteamPatchLibrary.exe")
        asset_size = int(payload.get("size") or 0)
        asset_sha256 = str(payload.get("sha256") or "")
    tagged = detect_platform_in_name(asset_name) or detect_platform_in_name(asset_url)
    config_only = is_config_package(asset_name) or is_config_package(file_name_of(asset_url))
    if config_only:
        tagged = ""         # 仅配置包全平台通用，别按平台标识把地址清掉
    if tagged:
        if tagged != target:
            asset_url = ""
    elif asset_name.lower().endswith(".exe") and target != "windows":
        asset_url = ""      # 裸 exe 没写平台，但只有 Windows 装得上
    return ReleaseInfo(
        version=version,
        tag=str(payload.get("tag") or f"v{version}"),
        title=str(payload.get("title") or f"v{version}"),
        notes=str(payload.get("notes") or ""),
        published_at=str(payload.get("date") or ""),
        page_url=str(payload.get("release") or PAGE_URL),
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        asset_sha256=asset_sha256,
        is_config_only=config_only,
    )


# ------------------------------------------------------------------ 检查
def not_applicable_reason(info: ReleaseInfo, platform: str, local: str) -> str:
    """这条发布为什么用不上——只用来拼日志，别当错误。"""
    if not info.has_asset:
        tagged = (detect_platform_in_name(info.asset_name)
                  or detect_platform_in_name(info.asset_url))
        if tagged and tagged != platform:
            return "没有适用于本平台的包"
        return "暂未提供可下载的包"
    if info.is_config_only:
        if not CONFIG_UPDATE_ENABLED:
            return "只发布了仅配置包（配置更新通道已停用，只认完整包）"
        remote_base = split_version(info.version)[0]
        local_base = split_version(local)[0]
        if _compare_base(remote_base, local_base) != 0:
            return ("只发布了仅配置包（只换配置、不换程序），"
                    f"本机 v{local} 需要完整包")
        return "仅配置包的修订号不比本机新"
    return "版本号不比本机新"


def fetch_latest(proxies: dict | None = None, log: LogFn | None = None,
                 local: str | None = None) -> CheckResult:
    """查最新版本：GitLab API → 仓库 version.json → 文件 API，全部失败才算失败。

    只把「本机能用」的版本当成检测结果返回：版本号比本机新，且（完整包）有本平台
    的包 / （仅配置包）主版本与本机一致。

    Release 列表按发布时间倒序**逐条往下找**，不只取最新一条：最新一条可能只发了
    仅配置包，落在旧主版本上的客户端得继续往前找到上一个完整包，否则会被卡住。

    ``local`` 是本机用来比较的版本号（程序版本与已应用配置包版本取较大的那个）。
    全部来源都没有可用结果时返回 ``ok=True, info=None`` 并说明原因：这不算检查
    失败，也绝不能变成一条「有新版本」的提示。
    """
    say = log or (lambda _m: None)
    session = make_session(proxies)
    problems: list[str] = []
    platform = current_platform()
    platform_name = platform_label(platform)
    local = str(local or __version__)
    skipped: list[tuple[str, str]] = []    # [(来源, 用不上的原因)]
    no_release = False          # API 明确表示仓库还没有任何 Release
    no_download = 0             # 有版本信息、但没给可下载地址的来源数

    def accept(info: ReleaseInfo | None, source: str) -> bool:
        """本机能用才算有效结果；用不上的只记一行原因。"""
        nonlocal no_download
        if info is None:
            no_download += 1
            problems.append(f"{source}：没有适用于 {platform_name} 的安装包")
            return False
        if update_kind(info, local):
            return True
        if not info.has_asset:
            no_download += 1
        skipped.append((source, f"v{info.version} {not_applicable_reason(info, platform, local)}"))
        return False

    try:
        try:
            resp = session.get(_API_RELEASES, timeout=CHECK_TIMEOUT)
            if resp.status_code == 404:
                # 仓库没有 Release 不等于「没得更新」：version.json 可能已经指向新包，
                # 必须继续走完兜底源，不能在这里提前收工。
                no_release = True
                problems.append("GitLab API：仓库尚未发布任何版本")
            elif resp.status_code in (403, 429):
                problems.append(f"GitLab API 限流（HTTP {resp.status_code}）")
            else:
                resp.raise_for_status()
                data = resp.json()
                # GitLab 返回按发布时间倒序的数组；也兼容单个对象的旧格式
                payloads = data if isinstance(data, list) else (
                    [data] if isinstance(data, dict) else [])
                payloads = [p for p in payloads if isinstance(p, dict)]
                if not payloads:
                    no_release = True
                    problems.append("GitLab API：仓库尚未发布任何版本")
                for payload in payloads[:_RELEASE_SCAN]:
                    info = parse_release(payload, platform=platform)
                    if accept(info, "GitLab API"):
                        return CheckResult(ok=True, info=info, source="GitLab API", local=local)
                    if info is not None and info.is_config_only:
                        # 同一条 Release 里若还挂了本平台的完整包（少见但可行），
                        # 配置包对这台机器不适用时就该拿那个完整包，别往下跳过整条
                        fallback = parse_release(payload, platform=platform,
                                                 include_config=False)
                        if fallback is not None and accept(fallback, "GitLab API（完整包）"):
                            return CheckResult(ok=True, info=fallback,
                                               source="GitLab API", local=local)
        except requests.RequestException as exc:
            problems.append(f"GitLab API：{type(exc).__name__}")
        except ValueError:
            problems.append("GitLab API 返回的不是 JSON")

        for url, label in ((_RAW_VERSION, "version.json"),
                           (_API_VERSION, "Repository Files API")):
            try:
                resp = session.get(url, timeout=CHECK_TIMEOUT)
                if resp.status_code != 200:
                    problems.append(f"{label}：HTTP {resp.status_code}")
                    continue
                payload = resp.json()
                info = parse_version_file(payload, platform=platform)
                if accept(info, label):
                    return CheckResult(ok=True, info=info, source=label, local=local)
                # 仅配置包指向最新，但老客户端要的是完整包：version.json 里的
                # `full` 块记录上一次完整包，这里再试一次（老客户端没有该字段）。
                full = payload.get("full") if isinstance(payload, dict) else None
                if isinstance(full, dict):
                    full_info = parse_version_file(full, platform=platform)
                    if accept(full_info, f"{label}（完整包）"):
                        return CheckResult(ok=True, info=full_info, source=label, local=local)
            except (requests.RequestException, ValueError) as exc:
                problems.append(f"{label}：{type(exc).__name__}")
    finally:
        session.close()

    if skipped:
        # 远端确实发了新版，只是本机用不上（别的平台 / 仅配置包跨主版本）：
        # 不提示升级，也不报「检查失败」。
        source, reason = skipped[0]
        message = f"远端最新 {reason}，暂不提示升级。"
        say("[更新] " + message + "（" + "；".join(problems) + "）")
        return CheckResult(ok=True, info=None, source=source, message=message, local=local)
    if no_release or no_download:
        # 三源都明确说「没有可下载的本平台包」：这是正常的空结果，不是检查失败。
        message = ("仓库尚未发布任何版本。" if no_release
                   else "远端版本暂未提供可下载的安装包，暂不提示升级。")
        say("[更新] " + message + "（" + "；".join(problems) + "）")
        return CheckResult(ok=True, info=None, source="GitLab", message=message, local=local)
    say("[更新] " + "；".join(problems))
    return CheckResult(ok=False, message="；".join(problems) or "检查更新失败")


# ------------------------------------------------------------------ 下载
def make_update_dir() -> Path:
    """临时工作目录：安装包 + 替换脚本都放这里，更新完整体删除。"""
    path = Path(tempfile.gettempdir()) / f"SteamPatchLibrary-update-{int(time.time())}"
    path.mkdir(parents=True, exist_ok=True)
    return path


# 这些是 GitHub 专用加速镜像（部分网络下 release-assets.githubusercontent.com 会被重置）。
# 迁到 GitLab 后资产直链是 gitlab.com，套上去只会 404；仅当地址仍指向 GitHub
# （历史 Release、备用源）时才追加。换源拿到的仍是同一个文件，照样过体积与 sha256 校验。
MIRRORS: tuple[tuple[str, str], ...] = (
    ("gh-proxy", "https://gh-proxy.com/"),
    ("ghproxy", "https://ghproxy.net/"),
    ("ghfast", "https://ghfast.top/"),
)


def candidate_urls(info: ReleaseInfo) -> list[tuple[str, str]]:
    """[(来源名, 下载地址)]，官方优先；GitHub 链接再追加加速镜像。"""
    if not info.asset_url:
        return []
    out = [("官方", info.asset_url)]
    if "github.com" in info.asset_url.lower():
        for name, prefix in MIRRORS:
            out.append((name, prefix + info.asset_url))
    return out


def _fetch_into(
    url: str,
    part: Path,
    info: ReleaseInfo,
    proxies: dict | None,
    progress: ProgressFn | None,
    cancel: CancelFn | None,
) -> int:
    """从单个地址把内容写进 part（有半截文件就续传），返回文件当前大小。"""
    start = part.stat().st_size if part.exists() else 0
    if info.asset_size and start >= info.asset_size:
        return start
    headers = {"Range": f"bytes={start}-"} if start else None
    session = make_session(proxies)
    session.headers.pop("Accept", None)  # 这里要二进制，别带 application/json
    try:
        with session.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT,
                         allow_redirects=True, headers=headers) as resp:
            if resp.status_code not in (200, 206):
                raise UpdateError(f"HTTP {resp.status_code}")
            if start and resp.status_code == 200:
                start = 0        # 服务器不认 Range，只能从头重写
            total = int(resp.headers.get("Content-Length") or 0) + start
            if not total and info.asset_size:
                total = info.asset_size
            got = start
            with open(part, "ab" if start else "wb") as fh:
                for chunk in resp.iter_content(CHUNK):
                    if cancel and cancel():
                        raise UpdateError("已取消下载")
                    if not chunk:
                        continue
                    fh.write(chunk)
                    got += len(chunk)
                    if progress:
                        progress(got, total)
            return got
    except requests.RequestException as exc:
        raise UpdateError(f"{type(exc).__name__}: {exc}") from exc
    finally:
        session.close()


def download_asset(
    info: ReleaseInfo,
    target: Path,
    proxies: dict | None = None,
    progress: ProgressFn | None = None,
    cancel: CancelFn | None = None,
    log: LogFn | None = None,
) -> Path:
    """下载安装包到 target：多源回退 + 断点续传，校验通过才落到最终文件名。"""
    if not info.has_asset:
        raise UpdateError("该版本没有可下载的安装包")
    say = log or (lambda _m: None)
    target = Path(target)
    # 完整包别用 .exe 结尾存，否则解出来要覆盖自己
    package = is_package(info.asset_name) or is_package(target.name)
    if package and not is_package(target.name):
        target = target.with_name(target.stem + PACKAGE_SUFFIX)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    part.unlink(missing_ok=True)   # 令牌签名的重定向跨源不通用，先清干净

    problems: list[str] = []
    for label, url in candidate_urls(info):
        try:
            say(f"[更新] 从 {label} 下载 …")
            got = _fetch_into(url, part, info, proxies, progress, cancel)
            if info.asset_size and got < info.asset_size:
                raise UpdateError(f"只拿到 {got}/{info.asset_size} 字节")
            break
        except UpdateError as exc:
            if cancel and cancel():
                part.unlink(missing_ok=True)
                raise
            problems.append(f"{label}：{exc}")
            say(f"[更新] {label} 失败（{exc}），换下一个源 …")
    else:
        part.unlink(missing_ok=True)
        reason = "；".join(problems) or "没有可用下载地址"
        raise UpdateError(f"所有下载源都失败：{reason}")

    size = part.stat().st_size if part.exists() else 0
    if info.asset_size and size != info.asset_size:
        part.unlink(missing_ok=True)
        raise UpdateError(f"安装包体积不符：下载 {size} 字节，应为 {info.asset_size} 字节")
    # 仅配置包只有几千份 JSON，压缩后比完整包小一个量级，门槛得单独给
    config_only = info.is_config_only or is_config_package(info.asset_name) \
        or is_config_package(target.name)
    min_bytes = CONFIG_MIN_BYTES if config_only else 1024 * 1024
    if size < min_bytes:
        part.unlink(missing_ok=True)
        raise UpdateError("安装包体积异常（可能是错误页面），已丢弃")
    digest = hashlib.sha256()
    with open(part, "rb") as fh:
        head = fh.read(8)
        digest.update(head)
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    actual = digest.hexdigest()
    if info.asset_sha256 and actual.lower() != info.asset_sha256.lower():
        part.unlink(missing_ok=True)
        raise UpdateError("安装包校验失败（SHA256 不一致），已丢弃")
    package = is_package(info.asset_name) or is_package(target.name)
    if not head.startswith(MAGIC_7Z if package else MAGIC_EXE):
        part.unlink(missing_ok=True)
        raise UpdateError("下载到的文件格式不对（既不是 exe 也不是 7z 包），已丢弃")
    part.replace(target)
    say(f"[更新] {'配置包' if config_only else '安装包'}已就绪"
        f"（{size / 1048576:.1f} MB）")
    if config_only:
        return target        # 仅配置包原样返回，由 apply_config_package 解包落盘
    if package:
        return extract_package_exe(target, log=say)
    return target


def extract_package_exe(package: Path, log: LogFn | None = None) -> Path:
    """从完整包（7z）里解出主程序，返回 exe 路径，并删掉包装文件。

    只取主程序：配置由启动时的仓库同步按「只补缺、不覆盖」补齐，
    这里要是整包铺开，反而会盖掉用户自己改过的配置。
    """
    say = log or (lambda _m: None)
    package = Path(package)
    try:
        import py7zr
    except ImportError as exc:      # 打包漏了 py7zr 时给个能读懂的原因
        raise UpdateError("当前程序缺少 7z 解包组件，请到发布页手动下载") from exc

    say("[更新] 正在从完整包中解出主程序 …")
    out_dir = package.parent / f"unpack-{int(time.time())}"
    try:
        with py7zr.SevenZipFile(package, mode="r") as archive:
            wanted = [n for n in archive.getnames()
                      if n.replace("\\", "/").rstrip("/").split("/")[-1].lower()
                      == "steampatchlibrary.exe"]
            if not wanted:
                raise UpdateError("完整包里没有 SteamPatchLibrary.exe")
            archive.extract(path=str(out_dir), targets=[wanted[0]])
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001 —— py7zr 的异常类型随版本变，一律兜住
        raise UpdateError(f"解压完整包失败：{exc}") from exc

    produced = out_dir / Path(wanted[0].replace("\\", "/"))
    if not produced.exists():
        raise UpdateError("完整包解压后没找到主程序")
    if produced.stat().st_size < 1024 * 1024:
        raise UpdateError("完整包里的主程序体积异常")
    with open(produced, "rb") as fh:
        if fh.read(2) != MAGIC_EXE:
            raise UpdateError("完整包里的主程序不是有效的 exe")
    final = package.parent / "SteamPatchLibrary.exe"
    if final.exists():
        final.unlink()
    shutil.move(str(produced), str(final))
    shutil.rmtree(out_dir, ignore_errors=True)
    package.unlink(missing_ok=True)      # 包体几十 MB，留着没意义
    say(f"[更新] 已解出主程序（{final.stat().st_size / 1048576:.1f} MB）")
    return final


# ------------------------------------------------------------------ 仅配置包
def config_version_path(root: Path) -> Path:
    return Path(root).joinpath(*CONFIG_VERSION_MARKER)


def read_config_version(root: Path | str | None) -> str:
    """读「本机已应用到哪个仅配置包版本」；没应用过返回空串。"""
    if root is None:
        return ""
    try:
        data = json.loads(config_version_path(Path(root)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("version") or "").strip() if isinstance(data, dict) else ""


def mark_config_version(root: Path | str, version: str) -> None:
    """记下已应用的仅配置包版本；写失败只影响「会不会重复提示」，不阻断更新。"""
    if not version:
        return
    path = config_version_path(Path(root))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"version": version, "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                       ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def can_apply_config_only() -> tuple[bool, str]:
    """仅配置包能否就地应用：只写配置目录，任何已打包形态（含 Linux）都可以。"""
    if not is_frozen():
        return False, "当前是源码运行，无法就地应用配置包。"
    return True, ""


def _config_members(names: list[str]) -> dict[str, str]:
    """从包内路径挑出要落盘的条目：``{归档内路径: 相对程序根的路径}``。

    只认两种：``…/config/*.json`` 与 ``…/cache/headers/*.jpg``，前面套多少层目录
    都行（包里通常是 ``SteamPatchLibrary/config/...``）。目录项与其它文件一律忽略，
    免得包里夹带的东西被铺到程序目录里。
    """
    out: dict[str, str] = {}
    for raw in names:
        path = str(raw or "").replace("\\", "/").strip("/")
        parts = [p for p in path.split("/") if p]
        if len(parts) < 2:
            continue
        upper = [p.lower() for p in parts[:-1]]
        name = parts[-1]
        low = name.lower()
        if "config" in upper and low.endswith(".json"):
            out[raw] = f"{CONFIG_SUBDIR}/{name}"
        elif "headers" in upper and low.endswith((".jpg", ".jpeg", ".png")):
            out[raw] = "/".join((*HEADER_SUBDIR, name))
    return out


def _unique_dir(base: Path) -> Path:
    """同一秒里连续应用两次时，别把两次的备份混进同一个目录。"""
    if not base.exists():
        return base
    for index in range(2, 100):
        candidate = base.with_name(f"{base.name}-{index}")
        if not candidate.exists():
            return candidate
    return base.with_name(f"{base.name}-{int(time.time() * 1000)}")


def apply_config_package(package: Path, root: Path | str, version: str = "",
                         log: LogFn | None = None) -> dict:
    """把仅配置包解开、覆盖进程序目录，返回统计字典。

    与自我更新的区别：**不替换程序、不需要重启**。配置是运行时读取的文件，覆盖后
    由调用方重载游戏库即可。覆盖前把同名旧文件备份到
    ``backups/config-update-<时间戳>/``；包里没有的文件（用户自制 / 导入的配置）
    一律不动 —— 只做增量覆盖，从不删除。
    """
    say = log or (lambda _m: None)
    package, root = Path(package), Path(root)
    try:
        import py7zr
    except ImportError as exc:      # 打包漏了 py7zr 时给个能读懂的原因
        raise UpdateError("当前程序缺少 7z 解包组件，请到发布页手动下载") from exc

    say("[更新] 正在解开配置包 …")
    out_dir = package.parent / f"config-unpack-{int(time.time())}"
    try:
        with py7zr.SevenZipFile(package, mode="r") as archive:
            wanted = _config_members(archive.getnames())
            if not wanted:
                raise UpdateError("配置包里没有 config 下的配置文件，已丢弃")
            archive.extract(path=str(out_dir), targets=list(wanted))
    except UpdateError:
        raise
    except Exception as exc:  # noqa: BLE001 —— py7zr 的异常类型随版本变，一律兜住
        shutil.rmtree(out_dir, ignore_errors=True)
        raise UpdateError(f"解压配置包失败：{exc}") from exc

    backup_root = _unique_dir(root / "backups" / time.strftime("config-update-%Y%m%d-%H%M%S"))
    stats: dict = {"added": 0, "updated": 0, "backed_up": 0, "errors": [], "files": 0}
    try:
        for raw, rel in wanted.items():
            source = out_dir / Path(str(raw).replace("\\", "/"))
            if not source.exists():
                stats["errors"].append(f"{rel}: 解压后没找到")
                continue
            target = root / Path(rel)
            existed = target.exists()
            try:
                if existed:
                    backup = backup_root / Path(rel)
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                    stats["backed_up"] += 1
                target.parent.mkdir(parents=True, exist_ok=True)
                # 先写临时文件再改名：主窗口正读着一半的 JSON 会解析失败
                tmp = target.with_name(f".{target.name}.cfg.tmp")
                shutil.copy2(source, tmp)
                os.replace(tmp, target)
            except OSError as exc:
                stats["errors"].append(f"{rel}: {exc}")
                continue
            stats["updated" if existed else "added"] += 1
        stats["files"] = stats["added"] + stats["updated"]
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)

    if not stats["files"]:
        raise UpdateError("配置包里的文件没能落到配置目录，已放弃本次更新")
    if version:
        mark_config_version(root, version)
    package.unlink(missing_ok=True)      # 包体几 MB，留着没意义
    say(f"[更新] 配置已更新：新增 {stats['added']} 份、覆盖 {stats['updated']} 份")
    if stats["errors"]:
        say(f"[更新] 有 {len(stats['errors'])} 个文件没写成功：{stats['errors'][0]}")
    return stats


# ------------------------------------------------------------------ 自我更新
def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def current_exe() -> Path | None:
    if not is_frozen():
        return None
    try:
        return Path(sys.executable).resolve()
    except OSError:
        return None


def can_self_update() -> tuple[bool, str]:
    """只有「打包后的单文件 exe」能自我更新；源码运行 / 目录形态只给发布页。"""
    if not is_frozen():
        return False, "当前是源码运行，无法自我更新。"
    exe = current_exe()
    if exe is None or exe.suffix.lower() != ".exe":
        return False, "找不到当前运行的程序文件。"
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        try:
            Path(meipass).resolve().relative_to(exe.parent)
            return False, "当前是目录形态（--onedir），请到发布页手动替换整个文件夹。"
        except ValueError:
            pass  # 单文件：解包目录在 %TEMP%，不在 exe 同级
    return True, ""


def write_marker(root: Path, version: str) -> None:
    """更新前留个记号，新版启动时打一行日志，让用户知道确实更新成功了。"""
    path = Path(root) / "cache" / "update_applied.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"version": version, "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                       ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def consume_marker(root: Path) -> dict | None:
    path = Path(root) / "cache" / "update_applied.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    path.unlink(missing_ok=True)
    return data if isinstance(data, dict) else {}


def build_update_script(target: Path, source: Path, pid: int, workdir: Path) -> str:
    """生成替换脚本（PowerShell）。路径全部用单引号字面量，避免 $ / 空格被解释。"""

    def lit(p: Path) -> str:
        return "'" + str(p).replace("'", "''") + "'"

    log = workdir / "update.log"
    return f"""$ErrorActionPreference = 'SilentlyContinue'
$waitPid = {pid}
$target  = {lit(target)}
$source  = {lit(source)}
$log     = {lit(log)}

function Write-Log($text) {{
    "$(Get-Date -Format 'HH:mm:ss') $text" | Out-File -LiteralPath $log -Encoding utf8 -Append
}}

Write-Log "等待进程 $waitPid 退出"
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $deadline) {{
    if (-not (Get-Process -Id $waitPid -ErrorAction SilentlyContinue)) {{ break }}
    Start-Sleep -Milliseconds 400
}}
Start-Sleep -Milliseconds 600

$ok = $false
for ($i = 0; $i -lt 80; $i++) {{
    try {{
        Copy-Item -LiteralPath $source -Destination $target -Force -ErrorAction Stop
        $ok = $true
        break
    }} catch {{
        Start-Sleep -Milliseconds 500
    }}
}}

$size = 0
if ($ok) {{ $size = (Get-Item -LiteralPath $target -ErrorAction SilentlyContinue).Length }}
Write-Log "覆盖结果 ok=$ok size=$size"

if ($ok -and $size -gt 1048576) {{
    Start-Sleep -Milliseconds 300
    Start-Process -FilePath $target -WorkingDirectory (Split-Path -LiteralPath $target)
    Write-Log "已启动新版本"
}}

Start-Sleep -Milliseconds 900
Remove-Item -LiteralPath $source -Force
Remove-Item -LiteralPath $PSCommandPath -Force
# 失败时留着 $log 方便排查；成功就一并清掉，再试着删掉自己所在的临时目录
if ($ok) {{ Remove-Item -LiteralPath $log -Force }}
Remove-Item -LiteralPath (Split-Path -LiteralPath $PSCommandPath) -Force
"""


def launch_update_script(script: Path) -> None:
    """用隐藏窗口的 PowerShell 跑替换脚本，脚本会等本进程退出后再动手。"""
    # CREATE_NO_WINDOW 足够挡住控制台窗口；再叠加 DETACHED_PROCESS 两者语义冲突。
    # CREATE_BREAKAWAY_FROM_JOB 是为了脱离父进程所在的 Job：某些壳/启动器把程序放进
    # kill-on-close 的 Job 里，父进程一退子进程会被连带干掉，替换脚本就跑不完。
    # 有些 Job 不允许 breakaway，CreateProcess 会失败，此时退回普通方式。
    base = getattr(subprocess, "CREATE_NO_WINDOW", 0) | \
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-File", str(script)]
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, close_fds=True, cwd=str(script.parent))
    try:
        subprocess.Popen(args, creationflags=base | breakaway, **kwargs)
    except OSError:
        subprocess.Popen(args, creationflags=base, **kwargs)


def apply_update(new_exe: Path, root: Path, version: str, exe: Path | None = None) -> Path:
    """把下载好的 exe 移到临时目录、写好脚本并拉起，返回脚本路径。

    调用方随后应立即退出程序（脚本在等这个进程结束）。
    """
    ok, reason = can_self_update()
    if not ok:
        raise UpdateError(reason)
    target = exe or current_exe()
    if target is None:
        raise UpdateError("找不到当前运行的程序文件")
    source = Path(new_exe)
    if not source.exists():
        raise UpdateError("安装包不见了，请重新下载")
    if source.stat().st_size < 1024 * 1024:
        raise UpdateError("安装包体积异常，请重新下载")

    workdir = source.parent if source.parent.name.startswith("SteamPatchLibrary-update-") \
        else make_update_dir()
    if source.parent != workdir:
        moved = workdir / target.name
        shutil.move(str(source), str(moved))
        source = moved

    script = workdir / "apply_update.ps1"
    script.write_text(build_update_script(target, source, os.getpid(), workdir),
                      encoding="utf-8-sig")
    write_marker(root, version)
    launch_update_script(script)
    return script
