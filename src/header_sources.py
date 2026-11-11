"""游戏头图来源链：本地 → Steam → SteamDB → 其他第三方。

按此顺序逐个尝试，任一来源成功即写入 cache/headers/<APPID>.jpg 并停止。
分级只影响尝试顺序，不改变缓存格式；用户可在 config/headers/ 放自备头图，
或在配置里用 header 指定本地文件 / 任意 URL。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .downloader import resolve_local_path

LEVEL_LOCAL = "本地"
LEVEL_STEAM = "Steam"
LEVEL_STEAMDB = "SteamDB"
LEVEL_THIRD = "其他第三方"

# SteamDB 的 Assets 页使用 fastly 资源域名，单列一档作为官方 CDN 之外的回退。
STEAMDB_HOSTS = (
    "shared.fastly.steamstatic.com",
    "steamdb.info",
    "cdn.steamdb.info",
)
# Steam 官方 CDN / 商店域名。
STEAM_HOSTS = (
    "cdn.cloudflare.steamstatic.com",
    "shared.akamai.steamstatic.com",
    "cdn.akamai.steamstatic.com",
    "steamcdn-a.akamaihd.net",
    "store.steampowered.com",
    "steamcommunity.com",
)

LOCAL_EXTS = (".jpg", ".jpeg", ".png", ".webp")
_LEVEL_ORDER = {LEVEL_STEAM: 1, LEVEL_STEAMDB: 2, LEVEL_THIRD: 3}


@dataclass(frozen=True)
class HeaderCandidate:
    """一个头图候选来源：url 与 path 二选一。"""

    level: str
    url: str = ""
    path: Path | None = None


def is_local_ref(value: str) -> bool:
    """配置里的 header 是否指向本地文件（而非 http/https URL）。"""
    v = (value or "").strip().lower()
    return bool(v) and not v.startswith(("http://", "https://"))


def classify_url(url: str) -> str:
    """按域名把来源归入 Steam / SteamDB / 其他第三方。"""
    try:
        host = (urlparse(url).netloc or "").lower().split(":")[0]
    except ValueError:
        host = ""
    if not host:
        return LEVEL_THIRD
    if any(host == h or host.endswith("." + h) for h in STEAMDB_HOSTS):
        return LEVEL_STEAMDB
    if (any(host == h or host.endswith("." + h) for h in STEAM_HOSTS)
            or host.endswith(".steamstatic.com")):
        return LEVEL_STEAM
    return LEVEL_THIRD


def local_candidates(
    appid: str, custom: str, *, cache_root: Path, config_root: Path, root: Path
) -> list[HeaderCandidate]:
    """本地头图：缓存优先，其次用户自放的 config/headers/，配置显式指定的排最前。"""
    out: list[HeaderCandidate] = []
    for base in (cache_root / "headers", config_root / "headers"):
        for ext in LOCAL_EXTS:
            path = base / f"{appid}{ext}"
            if path.is_file() and path.stat().st_size > 0:
                out.append(HeaderCandidate(LEVEL_LOCAL, path=path))

    if is_local_ref(custom):
        explicit = resolve_local_path(custom, root)
        if explicit and explicit.stat().st_size > 0 and all(c.path != explicit for c in out):
            out.insert(0, HeaderCandidate(LEVEL_LOCAL, path=explicit))
    return out


def remote_candidates(appid: str, custom: str = "", lang: str = "schinese") -> list[HeaderCandidate]:
    """远程头图，按 Steam → SteamDB → 其他第三方 排列（同级内保序、去重）。"""
    out: list[HeaderCandidate] = []
    seen: set[str] = set()

    def add(level: str, url: str) -> None:
        u = (url or "").strip()
        if u and u not in seen and u.lower().startswith(("http://", "https://")):
            seen.add(u)
            out.append(HeaderCandidate(level, url=u))

    # 配置里显式写的 URL：按域名归到对应级别，排在该级最前
    if custom and not is_local_ref(custom):
        add(classify_url(custom), custom)

    # 1) Steam 官方 CDN：默认头图 + 本地化头图
    add(LEVEL_STEAM, f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg")
    add(LEVEL_STEAM,
        f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{appid}/header_{lang}.jpg")
    add(LEVEL_STEAM,
        f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{appid}/header.jpg")

    # 2) SteamDB Assets 页使用的资源域名
    add(LEVEL_STEAMDB,
        f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/header_{lang}.jpg")
    add(LEVEL_STEAMDB,
        f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/header.jpg")

    # 3) 其他第三方 / 公共镜像
    add(LEVEL_THIRD, f"https://cdn.akamai.steamstatic.com/steam/apps/{appid}/header.jpg")
    add(LEVEL_THIRD, f"https://steamcdn-a.akamaihd.net/steam/apps/{appid}/header.jpg")

    out.sort(key=lambda c: _LEVEL_ORDER.get(c.level, 9))
    return out


def header_plan(
    appid: str,
    custom: str = "",
    *,
    cache_root: Path,
    config_root: Path,
    root: Path,
    lang: str = "schinese",
) -> list[HeaderCandidate]:
    """完整候选链：本地 → Steam → SteamDB → 其他第三方。"""
    local = local_candidates(appid, custom, cache_root=cache_root, config_root=config_root, root=root)
    remote = remote_candidates(appid, "" if is_local_ref(custom) else custom, lang=lang)
    return local + remote
