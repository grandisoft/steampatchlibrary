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

#: GitLab 没有 /releases/latest，用「按发布时间倒序取一条」达到同样效果
_API_RELEASES = (f"{GL_API}/projects/{PROJECT_ID}/releases"
                 "?order_by=released_at&sort=desc&per_page=1")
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

    @property
    def has_asset(self) -> bool:
        return bool(self.asset_url)


@dataclass
class CheckResult:
    ok: bool = False
    info: ReleaseInfo | None = None
    source: str = ""
    message: str = ""

    @property
    def has_update(self) -> bool:
        return bool(self.ok and has_applicable_update(self.info))


# ------------------------------------------------------------------ 版本比较
def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.0' / '1.2' / '1.2.0-beta' -> (1, 2, 0)；无法解析返回空元组。"""
    raw = str(text or "").strip().lstrip("vV")
    if not raw:
        return ()
    core = re.split(r"[-+_]", raw, maxsplit=1)[0]
    parts = re.findall(r"\d+", core)
    return tuple(int(p) for p in parts[:4]) if parts else ()


def is_newer(remote: str, local: str = __version__) -> bool:
    """远端版本是否比本地新。任一侧解析不出来就当作「不是更新」。"""
    newer, current = parse_version(remote), parse_version(local)
    if not newer or not current:
        return False
    width = max(len(newer), len(current))
    newer += (0,) * (width - len(newer))
    current += (0,) * (width - len(current))
    return newer > current


def has_applicable_update(info: ReleaseInfo | None, local: str = __version__) -> bool:
    """是否检测到「本平台」的新版本，这是弹升级提示的唯一判据。

    两个条件缺一不可：版本号比本地新，且该版本有本平台可下载的安装包。
    远端只发布了别的平台的包时，版本号再高也不算更新，不提示、不写跳过记录。
    """
    return bool(info and info.has_asset and is_newer(info.version, local))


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


def file_name_of(url: str) -> str:
    """从下载地址里取文件名（去掉查询串与锚点）。"""
    tail = str(url or "").rsplit("/", 1)[-1]
    return tail.split("?", 1)[0].split("#", 1)[0]


def _asset_rank(name: str, platform: str) -> int:
    """资产优先级；返回 ``-1`` 表示不适用于当前平台，应当跳过。

    文件名带平台标识时以标识为准（别的平台直接排除，标了本平台的再加分）；
    没带标识就沿用原来的扩展名规则：7z 优于 exe，名字里带程序名的再往前。
    """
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


def parse_release(payload: dict, platform: str | None = None) -> ReleaseInfo | None:
    """解析 Release JSON（GitLab ``assets.links`` 与旧 GitHub ``assets[]`` 都认）。

    先按资产名里的平台标识筛掉别的平台，再挑完整包 `.7z`（主程序 + 配置，
    体积更小），没有才退回裸 `.exe`。``platform`` 缺省取当前运行平台。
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
        rank = _asset_rank(asset["name"], target)
        if rank < 0:
            continue
        if rank > best_rank:
            best, best_rank = asset, rank
    if best is None:
        return None

    notes = str(payload.get("description") or payload.get("body") or "")
    return ReleaseInfo(
        version=version,
        tag=tag,
        title=str(payload.get("name") or tag),
        notes=notes,
        published_at=str(payload.get("released_at") or payload.get("published_at") or ""),
        page_url=str(payload.get("html_url") or (f"{PAGE_URL}/{tag}" if tag else PAGE_URL)),
        asset_name=str(best["name"] or "SteamPatchLibrary.exe"),
        asset_url=str(best["url"] or ""),
        asset_size=int(best["size"] or 0),
        asset_sha256=str(best["sha"] or ""),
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
    )


# ------------------------------------------------------------------ 检查
def fetch_latest(proxies: dict | None = None, log: LogFn | None = None) -> CheckResult:
    """查最新版本：GitLab API → 仓库 version.json → 文件 API，全部失败才算失败。

    只把「带本平台可下载安装包」的版本当成检测结果返回。若所有来源都只发布了
    别的平台的包，返回 ``ok=True, info=None`` 并说明原因：这不算检查失败，也
    绝不能变成一条「有新版本」的提示。
    """
    say = log or (lambda _m: None)
    session = make_session(proxies)
    problems: list[str] = []
    platform = current_platform()
    platform_name = platform_label(platform)
    other_platform: list[tuple[str, str]] = []     # [(来源, 远端版本号)]
    no_release = False          # API 明确表示仓库还没有任何 Release
    no_download = 0             # 有版本信息、但没给可下载地址的来源数

    def accept(info: ReleaseInfo | None, source: str) -> bool:
        """本平台有包才算有效结果；别平台的版本只记下来用于日志。"""
        nonlocal no_download
        if info is None:
            problems.append(f"{source}：没有适用于 {platform_name} 的安装包")
            return False
        if not info.has_asset:
            tagged = (detect_platform_in_name(info.asset_name)
                      or detect_platform_in_name(info.asset_url))
            if tagged and tagged != platform:
                other_platform.append((source, info.version))
                problems.append(
                    f"{source}：v{info.version} 没有适用于 {platform_name} 的安装包")
            else:
                no_download += 1
                problems.append(f"{source}：v{info.version} 暂未提供可下载的安装包")
            return False
        return True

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
                payload = data[0] if isinstance(data, list) and data else (
                    data if isinstance(data, dict) else {})
                if not payload:
                    no_release = True
                    problems.append("GitLab API：仓库尚未发布任何版本")
                else:
                    info = parse_release(payload, platform=platform)
                    if accept(info, "GitLab API"):
                        return CheckResult(ok=True, info=info, source="GitLab API")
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
                info = parse_version_file(resp.json(), platform=platform)
                if accept(info, label):
                    return CheckResult(ok=True, info=info, source=label)
            except (requests.RequestException, ValueError) as exc:
                problems.append(f"{label}：{type(exc).__name__}")
    finally:
        session.close()

    if other_platform:
        # 远端确实有更高版本，但没给本平台发安装包：不提示升级，也不报「检查失败」。
        source, version = other_platform[0]
        message = (f"远端 v{version} 没有发布适用于 {platform_name} 的安装包，"
                   "暂不提示升级。")
        say("[更新] " + message + "（" + "；".join(problems) + "）")
        return CheckResult(ok=True, info=None, source=source, message=message)
    if no_release or no_download:
        # 三源都明确说「没有可下载的本平台包」：这是正常的空结果，不是检查失败。
        message = ("仓库尚未发布任何版本。" if no_release
                   else "远端版本暂未提供可下载的安装包，暂不提示升级。")
        say("[更新] " + message + "（" + "；".join(problems) + "）")
        return CheckResult(ok=True, info=None, source="GitLab", message=message)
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
    if size < 1024 * 1024:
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
    say(f"[更新] 安装包已就绪（{size / 1048576:.1f} MB）")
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
