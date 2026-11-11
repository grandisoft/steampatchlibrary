"""本地添加条目：从本机补丁包生成 config/<APPID>.json，并自动刮削游戏资料。

流程（由「本地添加」向导驱动）：
    选择补丁 → 输入 APPID 或选择安装目录（自动反查 APPID）
    → 刮削 Steam 商店资料（中文名 / 头图 / 简介 / 成人标记）
    → 把补丁包归档到 downloads/<APPID>/
    → 生成（或追加到）config/<APPID>.json → 主界面重新扫描

本模块不含任何 Qt 依赖：网络与文件操作都是普通函数，测试里可以直接替换。
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from html import unescape
from pathlib import Path
from typing import Callable
from urllib.parse import quote

import requests

from . import steam
from .downloader import fetch_image

LogFn = Callable[[str], None]


class AddEntryCancelled(Exception):
    """用户在归档 / 写配置之前取消了本次向导。"""


STORE_API = "https://store.steampowered.com/api/appdetails"
SEARCH_API = "https://steamcommunity.com/actions/SearchApps/"
COMMUNITY_APP = "https://steamcommunity.com/app/{appid}/?l=schinese"
DEFAULT_HEADER = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124 Safari/537.36 SteamPatchLibrary/1.0"
)

ARCHIVE_EXTS = {".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz"}
INSTALLER_EXTS = {".exe", ".msi"}

# 文件名关键词 → 补丁分类 / 类型（自动刮削的一部分，用户仍可在向导里改）
LANGUAGE_HINTS = (
    "汉化", "中文", "简体", "繁体", "简中", "繁中", "chs", "cht", "zh_cn", "zh-cn",
    "zh-hans", "cn_patch", "cn-patch", "chinese", "language", "lang_pack", "langpack",
    "localization", "translation", "trans",
)
R18_HINTS = (
    "r18", "18+", "18禁", "成人", "成人向", "无码", "脱衣", "色情", "工口",
    "adult", "nsfw", "hentai", "eroge", "uncensored", "decensor", "unrated",
)

# 商店资料里只有这些信号才自动判定为成人游戏（避免把「部分裸露」的普通游戏误伤）
ADULT_HINTS = (
    "adult only", "adults only", "adult content", "hentai", "eroge", "porn",
    "成人向", "成人内容", "成人游戏", "18禁", "r18", "18+", "工口", "色情",
)


@dataclass
class GameMeta:
    """一次自动刮削的结果。"""

    appid: str = ""
    name: str = ""
    header_url: str = ""
    header_extra: str = ""         # 备用头图地址（只用于抓缓存，不写进配置）
    header_file: str = ""
    description: str = ""
    install_dir: str = ""
    r18: bool = False
    sources: list[str] = field(default_factory=list)

    @property
    def found_store_data(self) -> bool:
        return "Steam 商店资料" in " ".join(self.sources)

    @property
    def found_remote_data(self) -> bool:
        return any("Steam" in s for s in self.sources)


@dataclass
class DirMatch:
    """安装目录 → APPID 的反查结果。"""

    appid: str = ""
    name: str = ""
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.appid.isdigit()


@dataclass
class LocalPatchSpec:
    """待写入配置的一个本地补丁。"""

    source: Path
    name: str
    type: str = "archive"          # archive / installer
    category: str = "other"        # language / r18 / other
    id: str = ""
    local_file: str = ""           # 归档后填相对程序根目录的路径


@dataclass
class AddEntryRequest:
    root: Path
    appid: str = ""
    game_name: str = ""
    install_dir: str = ""
    r18: bool = False
    notes: str = ""
    patches: list[LocalPatchSpec] = field(default_factory=list)
    move_files: bool = True
    scrape: bool = True
    proxies: dict = field(default_factory=dict)
    steam_info: steam.SteamInfo | None = None


@dataclass
class AddEntryResult:
    ok: bool
    appid: str = ""
    config_path: Path | None = None
    appended: bool = False
    meta: GameMeta | None = None
    logs: list[str] = field(default_factory=list)
    patches: list[str] = field(default_factory=list)
    added_count: int = 0
    r18: bool = False
    hidden_in_all_age: bool = False   # 兼容旧名：新条目在一般向档隐藏（归 R18 侧）
    error: str = ""


# --------------------------------------------------------------------- 工具
def _log(log: LogFn | None, text: str, sink: list[str] | None = None) -> None:
    if sink is not None:
        sink.append(text)
    if log:
        log(text)


def _norm(value: str) -> str:
    value = (value or "").lower().replace("’", "'").replace("‘", "'")
    value = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", value)
    return " ".join(value.split())


def _plain(text: str, limit: int = 180) -> str:
    """商店简介是 HTML，转成单行纯文本备用。"""
    value = unescape(re.sub(r"<[^>]*>", " ", text or ""))
    value = " ".join(value.split())
    return value[:limit].rstrip(" ,.;:，。；：")


def slugify(value: str, fallback: str = "local-patch") -> str:
    slug = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "-", (value or "").lower()).strip("-")
    return (slug[:48].strip("-") or fallback)


def unique_ids(specs: list[LocalPatchSpec]) -> None:
    """避免多个补丁文件生成重复 id，也避免与已有配置撞名。"""
    used: set[str] = set()
    for index, spec in enumerate(specs, 1):
        base = slugify(spec.id or spec.name or spec.source.stem) or f"local-patch-{index}"
        candidate, n = base, 2
        while candidate in used:
            candidate = f"{base}-{n}"
            n += 1
        spec.id = candidate
        used.add(candidate)


# ----------------------------------------------------------- 补丁包属性猜测
def guess_patch_spec(source: Path) -> LocalPatchSpec:
    """按文件名猜测补丁名称 / 类型 / 分类（用户可在向导里覆盖）。"""
    source = Path(source)
    stem = source.stem
    suffix = source.suffix.lower()
    if suffix in (".tar", ".gz", ".tgz", ".bz2", ".xz") and stem.lower().endswith(".tar"):
        stem = Path(stem).stem
    low = f"{stem} {source.name}".lower()

    ptype = "installer" if suffix in INSTALLER_EXTS else "archive"
    if any(hint in low for hint in R18_HINTS):
        category = "r18"
    elif any(hint in low for hint in LANGUAGE_HINTS):
        category = "language"
    else:
        category = "other"

    # 下划线转空格，版本号里的点保留，避免出现难读的「v1 2」
    name = " ".join(stem.replace("_", " ").split()) or source.name
    return LocalPatchSpec(
        source=source,
        name=name,
        type=ptype,
        category=category,
        id=slugify(stem, fallback="local-patch"),
    )


# ------------------------------------------------------ 安装目录反查 APPID
def _read_acf(acf: Path) -> tuple[str, str]:
    """返回 (installdir, name)，读不了就返回空串。"""
    try:
        text = acf.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return "", ""
    folder = steam._INSTALLDIR_RE.search(text)
    name = steam._NAME_RE.search(text)
    return (
        steam._unescape_vdf(folder.group(1)) if folder else "",
        steam._unescape_vdf(name.group(1)) if name else "",
    )


def _steamapps_from_path(path: Path) -> tuple[str, Path | None]:
    """从所选目录推断 (游戏文件夹名, steamapps 目录)。"""
    for parent in (path, *path.parents):
        if parent.name.lower() == "common" and parent.parent.name.lower() == "steamapps":
            rel = path.relative_to(parent).parts
            folder = rel[0] if rel else ""
            return folder, parent.parent
    return path.name, None


def detect_appid_from_dir(path: str | Path, libraries: list[Path] | None = None) -> DirMatch:
    """扫描 Steam 游戏库的 appmanifest_<APPID>.acf，按 installdir 反查 APPID。

    用户可能选游戏根目录，也可能选了它里面的子目录；只要路径里含有
    steamapps/common/<游戏名> 就能定位。找不到时返回可解释的 reason，
    由调用方继续按目录名联网搜索或提示手动输入 APPID。
    """
    target = Path(path or "").expanduser()
    if not str(target) or not target.is_dir():
        return DirMatch(reason="安装目录不存在，请重新选择。")
    if target.name.lower() in ("steamapps", "common"):
        return DirMatch(reason="请选择具体的游戏目录（steamapps/common/<游戏名>），而不是库目录本身。")
    folder, own_apps = _steamapps_from_path(target)
    if not folder:
        return DirMatch(reason="请选择具体的游戏目录（steamapps/common/<游戏名>），而不是 common 本身。")

    apps_dirs: list[Path] = []
    for lib in (libraries or []):
        candidate = Path(lib) / "steamapps"
        if candidate not in apps_dirs:
            apps_dirs.append(candidate)
    if own_apps and own_apps not in apps_dirs:
        apps_dirs.insert(0, own_apps)

    for apps in apps_dirs:
        if not apps.is_dir():
            continue
        for acf in sorted(apps.glob("appmanifest_*.acf")):
            match = re.fullmatch(r"appmanifest_(\d+)\.acf", acf.name, re.IGNORECASE)
            if not match:
                continue
            install_dir, game_name = _read_acf(acf)
            if install_dir and install_dir.lower() == folder.lower():
                return DirMatch(
                    appid=match.group(1),
                    name=game_name,
                    reason=f"已从 {acf.name} 反查到 APPID {match.group(1)}",
                )
    return DirMatch(reason="该目录不在 Steam 游戏库清单里（未找到对应的 appmanifest）。")


def search_appid_by_name(name: str, proxies: dict | None = None) -> tuple[str, str] | None:
    """按游戏目录名在 Steam 搜索接口里查 APPID；只接受精确 / 高相似匹配。"""
    query = _norm(name)
    if not query:
        return None
    try:
        resp = requests.get(
            SEARCH_API + quote(name.strip()),
            timeout=(2.0, 3.0),
            headers={"User-Agent": USER_AGENT},
            proxies=proxies or {},
        )
        resp.raise_for_status()
        items = resp.json()
    except (requests.RequestException, OSError, ValueError, TypeError):
        return None
    if not isinstance(items, list):
        return None

    best: tuple[float, str, str] | None = None
    for item in items:
        if not isinstance(item, dict):
            continue
        appid = str(item.get("appid") or "")
        title = str(item.get("name") or "")
        if not appid.isdigit() or not title:
            continue
        candidate = _norm(title)
        score = 1.0 if candidate == query else SequenceMatcher(None, query, candidate).ratio()
        if query in candidate or candidate in query:
            score = max(score, 0.9 if abs(len(query) - len(candidate)) <= 6 else score)
        if best is None or score > best[0]:
            best = (score, appid, title)
    if best and best[0] >= 0.9:
        return best[1], best[2]
    return None


def resolve_appid(
    appid: str,
    install_dir: str,
    libraries: list[Path] | None = None,
    proxies: dict | None = None,
    log: LogFn | None = None,
    sink: list[str] | None = None,
) -> tuple[str, str]:
    """返回 (APPID, 来源说明)。先信任手填，其次 acf 反查，最后按目录名搜索。"""
    appid = (appid or "").strip()
    if appid:
        if not appid.isdigit():
            raise ValueError("APPID 必须是纯数字。")
        return appid, "手动输入"
    if not install_dir:
        raise ValueError("请填写 APPID，或选择游戏安装目录让程序自动反查。")

    match = detect_appid_from_dir(install_dir, libraries)
    if match.ok:
        _log(log, f"[反查] {match.reason}", sink)
        return match.appid, match.reason
    _log(log, f"[反查] {match.reason}", sink)

    folder = Path(install_dir).name
    _log(log, f"[刮削] 按目录名「{folder}」在 Steam 搜索 APPID …", sink)
    found = search_appid_by_name(folder, proxies)
    if found:
        _log(log, f"[刮削] 匹配到 APPID {found[0]}（{found[1]}）", sink)
        return found[0], f"按目录名搜索到 APPID {found[0]}"
    raise ValueError(
        f"无法从安装目录自动识别 APPID：{install_dir}\n\n"
        "请在向导里手动填写该游戏的 Steam APPID，或把游戏装到 Steam 游戏库后重试。"
    )


# --------------------------------------------------------------- Steam 刮削
def _looks_adult(data: dict) -> bool:
    try:
        if int(data.get("required_age", 0) or 0) >= 18:
            return True
    except (TypeError, ValueError):
        pass
    descriptors = data.get("content_descriptors") or {}
    notes = descriptors.get("notes", "") if isinstance(descriptors, dict) else ""
    genres = " ".join(
        str(g.get("description", "")) for g in (data.get("genres") or []) if isinstance(g, dict)
    )
    text = " ".join([
        str(data.get("name", "")), str(data.get("short_description", "")),
        str(notes), genres,
    ]).lower()
    return any(hint in text for hint in ADULT_HINTS)


def fetch_community_meta(appid: str, proxies: dict | None = None) -> GameMeta:
    """读 Steam 社区应用页，作为商店 API 不可达时的刮削回退。

    社区页在商店 API 被地域限制时通常仍可访问，能拿到游戏名、中文简介
    与 og:image 头图；头图地址只用来下载缓存，不写进配置（配置仍用官方 CDN）。
    """
    meta = GameMeta(appid=appid)
    try:
        resp = requests.get(
            COMMUNITY_APP.format(appid=appid),
            timeout=(2.0, 3.0),
            headers={"User-Agent": USER_AGENT},
            proxies=proxies or {},
        )
        resp.raise_for_status()
        html = resp.text or ""
    except (requests.RequestException, OSError, ValueError, TypeError, AttributeError):
        return meta
    if not html or "apphub_AppName" not in html and "<title>" not in html:
        return meta

    name_match = re.search(
        r'<div class="apphub_AppName[^"]*"[^>]*>(.*?)</div>', html, re.S | re.I
    )
    if not name_match:
        name_match = re.search(
            r"<title>\s*(?:Steam\s*(?:社区|Community)\s*::\s*)?(.*?)</title>",
            html, re.S | re.I,
        )
    name = _plain(name_match.group(1), 120) if name_match else ""
    # 成人 / 已下架游戏的社区页会返回「错误」占位页，不能当成游戏名
    if name.strip().lower() in ("", "错误", "error", "not found", "steam 社区 :: 错误"):
        return meta
    desc_match = re.search(
        r'<meta\s+property="og:description"\s+content="([^"]*)"', html, re.I
    )
    image_match = re.search(
        r'<meta\s+property="og:image"\s+content="([^"]*)"', html, re.I
    )
    description = _plain(unescape(desc_match.group(1))) if desc_match else ""
    meta.name = name
    meta.description = description
    meta.header_extra = unescape(image_match.group(1)) if image_match else ""
    meta.r18 = _looks_adult({"name": name, "short_description": description})
    if name or description:
        meta.sources.append("Steam 社区应用页")
    return meta


def fetch_store_meta(appid: str, proxies: dict | None = None) -> GameMeta:
    """读 Steam 商店 appdetails：简体中文优先，区域受限 / 失败时回退英文。

    部分成人游戏在 cc=cn 下会返回 success=false，不带 cc 的英文请求往往还能
    拿到名字与头图，所以这里最多尝试两轮；都失败再读 Steam 社区应用页，
    最后才由 scrape_game 用本机 appmanifest / 目录名兜底，绝不阻塞配置生成。
    """
    meta = GameMeta(appid=appid)
    attempts = (
        ({"appids": appid, "l": "schinese", "cc": "cn"}, (2.0, 7.0)),
        ({"appids": appid, "l": "english"}, (2.0, 5.0)),
    )
    data: dict | None = None
    for params, timeout in attempts:
        try:
            resp = requests.get(
                STORE_API,
                params=params,
                timeout=timeout,
                headers={"User-Agent": USER_AGENT},
                proxies=proxies or {},
            )
            resp.raise_for_status()
            payload = resp.json()
            entry = payload.get(str(appid)) if isinstance(payload, dict) else None
            candidate = entry.get("data") if isinstance(entry, dict) and entry.get("success") else None
            if isinstance(candidate, dict):
                data = candidate
                break
        except (requests.RequestException, OSError, ValueError, TypeError, AttributeError):
            continue
    if data is None:
        return fetch_community_meta(appid, proxies)

    meta.name = str(data.get("name") or "").strip()
    meta.header_url = str(data.get("header_image") or "").strip()
    meta.description = _plain(str(data.get("short_description") or ""))
    meta.r18 = _looks_adult(data)
    meta.sources.append("Steam 商店资料（简体中文）" if params.get("cc") else "Steam 商店资料（英文）")
    return meta


def scrape_game(
    appid: str,
    *,
    install_dir: str = "",
    steam_info: steam.SteamInfo | None = None,
    proxies: dict | None = None,
    cache_root: Path | None = None,
    download_header: bool = True,
    log: LogFn | None = None,
    sink: list[str] | None = None,
) -> GameMeta:
    """刮削一款游戏的资料，并把头图落到 cache/headers/<APPID>.jpg。

    名称优先级：商店中文名 → 社区页游戏名 → appmanifest 的 name
    → 安装目录名 → APPID 占位。联网失败时其余来源照常工作，
    绝不因为刮削不到资料而阻止生成配置。
    """
    _log(log, f"[刮削] 正在读取 APPID {appid} 的 Steam 资料 …", sink)
    meta = fetch_store_meta(appid, proxies)
    if meta.found_remote_data:
        _log(log, f"[刮削] 游戏名：{meta.name or '未返回'}"
                  f"（来源：{'、'.join(meta.sources)}）"
                  + ("；判定为成人内容" if meta.r18 else ""), sink)
    else:
        _log(log, "[刮削] 联网资料暂时不可用，改用本机游戏库信息兜底。", sink)
        _log(log, "[刮削] R18 / 锁区游戏的商店页常需年龄验证；如属 R18 内容，"
                  "请在向导里勾选「游戏本体为 R18 内容」。", sink)

    info = steam_info or steam.SteamInfo(None, [])
    located = steam.locate_game(appid, info, "")
    if not meta.name and located.manifest_name:
        meta.name = located.manifest_name
        meta.sources.append("appmanifest 游戏名")
    if not meta.name and install_dir:
        meta.name = Path(install_dir).name
        meta.sources.append("安装目录名")
    if not meta.name:
        meta.name = f"APPID {appid}"

    meta.install_dir = install_dir or (str(located.path) if located.found else "")
    if located.found and not install_dir:
        _log(log, f"[刮削] 已从 Steam 游戏库定位安装目录：{located.path}", sink)

    if download_header and cache_root is not None:
        dest = Path(cache_root) / "headers" / f"{appid}.jpg"
        candidates = (
            meta.header_url, meta.header_extra, DEFAULT_HEADER.format(appid=appid)
        )
        for url in candidates:
            if not url:
                continue
            if fetch_image(url, dest, proxies=proxies):
                meta.header_file = str(dest)
                _log(log, f"[刮削] 头图已缓存：{dest}", sink)
                break
        if not meta.header_file:
            _log(log, "[刮削] 头图暂时下载不到，界面会按来源链自动重试。", sink)
    return meta


# ----------------------------------------------------------- 补丁包归档
def archive_patches(
    specs: list[LocalPatchSpec],
    appid: str,
    root: Path,
    *,
    move_files: bool = True,
    log: LogFn | None = None,
    sink: list[str] | None = None,
) -> list[Path]:
    """把用户选的补丁包归档到 downloads/<APPID>/，并回填 localFile 相对路径。"""
    drop_dir = Path(root) / "downloads" / appid
    drop_dir.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    for spec in specs:
        src = Path(spec.source)
        if not src.is_file() or src.stat().st_size == 0:
            raise ValueError(f"补丁文件不存在或为空：{src}")
        dest = drop_dir / src.name
        if src.resolve() != dest.resolve() and dest.exists():
            n = 2
            while (drop_dir / f"{src.stem}_{n}{src.suffix}").exists():
                n += 1
            dest = drop_dir / f"{src.stem}_{n}{src.suffix}"
        if src.resolve() != dest.resolve():
            try:
                if move_files:
                    shutil.move(str(src), str(dest))
                    _log(log, f"[归档] 已移动 {src.name} → {dest}", sink)
                else:
                    shutil.copy2(str(src), str(dest))
                    _log(log, f"[归档] 已复制 {src.name} → {dest}（保留原文件）", sink)
            except OSError as exc:
                # 跨盘 / 权限问题：改为复制并保留源文件，别让用户丢包
                shutil.copy2(str(src), str(dest))
                _log(log, f"[归档] 移动失败（{exc}），已改为复制：{dest}", sink)
        else:
            _log(log, f"[归档] 补丁包已在归档目录：{dest}", sink)
        spec.local_file = f"downloads/{appid}/{dest.name}"
        out.append(dest)
    return out


# ------------------------------------------------------------- 配置生成
def build_patch_dict(spec: LocalPatchSpec) -> dict:
    return {
        "id": spec.id,
        "name": spec.name,
        "type": spec.type,
        "category": spec.category,
        "url": "",
        "localFile": spec.local_file,
        "version": "",
        "description": f"由「本地添加」向导生成，来源文件：{spec.source.name}；"
                       f"补丁包已归档到 {spec.local_file}。",
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "enabled": True,
    }


def build_config_dict(
    appid: str,
    meta: GameMeta,
    specs: list[LocalPatchSpec],
    *,
    notes: str = "",
    install_dir: str = "",
    r18: bool = False,
) -> dict:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    auto_note = f"由「本地添加」向导于 {stamp} 自动生成；补丁包来自本机文件。"
    if not notes:
        notes = auto_note + (f" {meta.description}" if meta.description else "")
    header = meta.header_url if meta.header_url.lower().startswith(("http://", "https://")) else ""
    return {
        "appid": appid,
        "name": meta.name or f"APPID {appid}",
        "header": header,
        "installDir": install_dir,
        "notes": notes,
        "r18": bool(r18),
        "patches": [build_patch_dict(spec) for spec in specs],
    }


def write_config(config_dir: Path, appid: str, data: dict, *, append: bool = True) -> tuple[Path, bool, int]:
    """写 config/<APPID>.json。已存在时保留原字段、把新补丁追加到 patches。

    返回 (配置路径, 是否追加, 实际新增补丁数)。
    """
    config_dir = Path(config_dir)
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / f"{appid}.json"
    appended = False
    added = len(data["patches"])
    if path.exists() and append:
        try:
            existing = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"已存在的配置无法解析：{path.name}（{exc}）。\n"
                "请先手动修复或改名，程序不会覆盖它。"
            ) from exc
        if not isinstance(existing, dict) or not isinstance(existing.get("patches"), list):
            raise ValueError(
                f"已存在的配置格式不符合预期（缺少 patches 数组）：{path.name}。\n"
                "请先手动修复或改名，程序不会覆盖它。"
            )
        appended = True
        merged = dict(existing)
        # r18 是用户对本体的定性，追加补丁时绝不改写
        for key in ("appid", "name", "header", "installDir", "notes"):
            if key == "appid":
                merged[key] = appid
            elif not merged.get(key):
                merged[key] = data.get(key, "")
        patches = list(existing["patches"])
        used_ids = {str(p.get("id")) for p in patches if isinstance(p, dict)}
        used_files = {
            str(p.get("localFile") or p.get("localPath") or "")
            for p in patches if isinstance(p, dict)
        }
        added = 0
        for patch in data["patches"]:
            if patch["localFile"] and patch["localFile"] in used_files:
                continue                       # 同一份本地包不重复登记
            candidate, n = patch["id"], 2
            while candidate in used_ids:
                candidate = f"{patch['id']}-{n}"
                n += 1
            patch = dict(patch, id=candidate)
            patches.append(patch)
            used_ids.add(candidate)
            used_files.add(patch["localFile"])
            added += 1
        merged["patches"] = patches
        data = merged
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path, appended, added


# ------------------------------------------------------------- 编排入口
def perform_add(
    request: AddEntryRequest,
    *,
    log: LogFn | None = None,
    sink: list[str] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> AddEntryResult:
    """完整执行一次「本地添加」：反查 APPID → 刮削 → 归档 → 写配置。"""
    def cancelled() -> bool:
        return bool(cancel_cb and cancel_cb())

    root = Path(request.root)
    if not request.patches:
        raise ValueError("请先选择至少一个补丁文件。")
    info = request.steam_info or steam.SteamInfo(None, [])
    appid, source = resolve_appid(
        request.appid, request.install_dir, info.libraries,
        request.proxies, log=log, sink=sink,
    )
    _log(log, f"[本地添加] APPID {appid}（{source}）", sink)
    if cancelled():
        raise AddEntryCancelled()

    if request.scrape:
        meta = scrape_game(
            appid,
            install_dir=request.install_dir,
            steam_info=info,
            proxies=request.proxies,
            cache_root=root / "cache",
            log=log,
            sink=sink,
        )
    else:
        meta = GameMeta(appid=appid, name=request.game_name, install_dir=request.install_dir)
        _log(log, "[本地添加] 已按向导设置跳过联网刮削。", sink)

    # 用户在向导里手填的名称优先；没填就用刮削结果
    if request.game_name.strip():
        meta.name = request.game_name.strip()
        meta.sources.append("向导手填")
    r18 = bool(request.r18 or meta.r18)
    if cancelled():
        raise AddEntryCancelled()

    unique_ids(request.patches)
    archive_patches(
        request.patches, appid, root,
        move_files=request.move_files, log=log, sink=sink,
    )
    data = build_config_dict(
        appid, meta, request.patches,
        notes=request.notes,
        install_dir=request.install_dir,
        r18=r18,
    )
    path, appended, added = write_config(root / "config", appid, data)
    _log(log, f"[本地添加] 配置已{'追加' if appended else '生成'}：{path}"
              f"（新增 {added} 个补丁）", sink)
    if appended and added == 0:
        _log(log, "[提醒] 这些补丁包已经登记在同一个 APPID 的配置里，未重复添加。", sink)
    if r18:
        _log(log, "[本地添加] 该条目标记为 R18 内容：一般向档隐藏，「全部」与「R18 Only」档可见。", sink)

    # 按「最终落盘的配置」判定档位：追加到已有 R18 游戏时，原配置的 r18
    # 或原有补丁分类同样生效，不能只看本次向导里提交的补丁。
    try:
        final = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        final = data
    if not isinstance(final, dict):
        final = data
    final_patches = [p for p in (final.get("patches") or []) if isinstance(p, dict)]
    belongs_r18_only = bool(
        final.get("r18") or final.get("adult") or final.get("nsfw")
    ) or (bool(final_patches) and all(
        str(p.get("category", "other")) == "r18" for p in final_patches
    ))

    return AddEntryResult(
        ok=True,
        appid=appid,
        config_path=path,
        appended=appended,
        meta=meta,
        logs=list(sink or []),
        patches=[p.local_file for p in request.patches],
        added_count=added,
        r18=r18,
        hidden_in_all_age=belongs_r18_only,
    )
