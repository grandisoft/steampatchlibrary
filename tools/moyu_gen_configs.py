"""把 moyu.moe（鲲 Galgame 补丁库）的汉化补丁并进 `config/`。

流程：
  1. 读列表页缓存（`--from-pages` 指定的目录，或 `_moyu_games.json`）；
     卡片能直接给出 id / 标题 / 徽标，页面载荷里的 24 个 `vNNNN` 与卡片同序，
     于是可以**先**用 VNDB 映射把「不可能是 Steam 版」的条目筛掉，省掉绝大部分接口调用；
  2. 只挑带「汉化」徽标的条目，再打 `/api/v1/patch/<id>` 与 `/api/v1/patch/<id>/resource` 拿权威数据
     （以接口返回的 vndb_id 为准，卡片顺序只当预筛）；
  3. `vndb_id` → `_vndb_steam.json` → Steam APPID，换不到的直接丢弃
     （非 Steam / 认不准都不收，这是本库的收录规则）；
  4. 只保留 `type` 含 `manual`、`language` 含简体中文的资源，按 APPID 合并进配置。

用法：
    python tools/moyu_gen_configs.py --from-pages .workbuddy/tmp/moyu --dry-run
    python tools/moyu_gen_configs.py --from-pages .workbuddy/tmp/moyu
    python tools/moyu_gen_configs.py --include-ai        # 连「AI 翻译」一起收
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
GAMES = ROOT / ".workbuddy" / "_moyu_games.json"
VNMAP = ROOT / ".workbuddy" / "_vndb_steam.json"
CACHE = ROOT / ".workbuddy" / "_moyu_resources.json"
CONFIG = ROOT / "config"
API = "https://www.moyu.moe/api/v1"
PAGE = "https://www.moyu.moe/galgame/"
HEADER = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"

NETDISK_HOSTS = ("pan.baidu.com", "yun.baidu.com", "pan.quark.cn", "aliyundrive.com",
                 "cloud.189.cn", "mega.nz", "drive.google.com", "kdocs.cn")
_INSTALLER = (".exe", ".msi")
_VNDB = re.compile(r'"(v[0-9]{2,7})"')


def make_session(proxy: str | None) -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0 SteamPatchLibrary/moyu-import",
                            "Accept": "application/json"})
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    else:
        session.trust_env = False
    return session


def get_json(session: requests.Session, path: str, tries: int = 4):
    for _ in range(tries):
        try:
            resp = session.get(API + path, timeout=45)
            if resp.status_code == 200:
                return (resp.json() or {}).get("data")
            if resp.status_code == 404:
                return None
        except (requests.RequestException, ValueError):
            pass
        time.sleep(2.0)
    return None


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def games_from_pages(folder: Path) -> list[dict]:
    """从已存的列表页里抽卡片 id / 标题 / 徽标，并按同序补上 vndb_id。"""
    sys.path.insert(0, str(ROOT / "tools"))
    from moyu_scrape import parse_cards  # noqa: PLC0415

    out: dict[int, dict] = {}
    files = sorted(folder.glob("*.html"), key=lambda p: int(p.stem) if p.stem.isdigit() else 0)
    for path in files:
        html = path.read_text(encoding="utf-8", errors="ignore")
        cards = parse_cards(html)
        if not cards:
            continue
        vndbs, seen = [], set()
        for v in _VNDB.findall(html):
            if v not in seen:
                seen.add(v)
                vndbs.append(v)
        for index, card in enumerate(cards):
            card["vndb"] = vndbs[index] if index < len(vndbs) else ""
            out.setdefault(card["id"], card)
    return sorted(out.values(), key=lambda g: g["id"])


def split_links(raw: str) -> list[str]:
    parts = re.split(r"[,\s]+", raw or "")
    return [p.strip() for p in parts if p.strip().startswith("http")]


def pick_url(resource: dict) -> tuple[str, list[str], str]:
    links = split_links(resource.get("content") or "")
    direct = [u for u in links if "moyu.moe" in u]
    netdisk = [u for u in links if any(h in u for h in NETDISK_HOSTS)]
    if direct:
        return direct[0], direct[1:] + netdisk, "direct"
    if netdisk:
        return netdisk[0], netdisk[1:], "netdisk"
    return "", [], ""


def patch_type_of(url: str) -> str:
    return "installer" if url.lower().split("?")[0].endswith(_INSTALLER) else "archive"


def build_patch(resource: dict, title: str, gid: int) -> dict | None:
    url, alts, kind = pick_url(resource)
    name = (resource.get("name") or "").strip() or f"{title} 汉化补丁"
    if not url:
        url, kind, alts = f"{PAGE}{gid}", "page", []
    code = (resource.get("code") or "").strip()
    note = re.sub(r"\s+", " ", (resource.get("note") or "").strip())
    note = note.replace("\\_", "_").replace("**", "").strip()[:260]
    stamp = (resource.get("update_time") or "")[:10].replace("-", "")

    steam_hint = "steam" in f"{name} {note}".lower()
    bits = [f"来源 moyu.moe（鲲 Galgame 补丁库）页面 {PAGE}{gid} 的资源「{name}」。"]
    if not steam_hint:
        bits.append("注意：资源没写明适用于 Steam 版，可能只对应日文原版，安装前请先核对版本。")
    if kind == "direct":
        bits.append("直链由 moyu 的存储站点提供，程序可直接下载。")
    elif kind == "netdisk":
        bits.append("网盘分发、无直链：请先「复制链接并打开网盘」在浏览器或客户端下载对应压缩包，"
                    "再点本卡片的「选择文件并安装」选中它。")
        if code:
            bits.append(f"提取码：{code}")
    else:
        bits.append("该资源没有暴露直链，需打开资源页按站点说明下载，再用「选择文件并安装」导入。")
    if note:
        bits.append("原作者说明：" + note)

    return {
        "id": f"moyu-{resource.get('id')}",
        "name": name,
        "type": patch_type_of(url),
        "category": "language",
        "url": url,
        "altUrls": alts,
        "localFile": "",
        "version": stamp,
        "description": "".join(bits),
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "verified": False,
        "enabled": True,
        "_steam_hint": steam_hint,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="moyu 汉化补丁 → config/")
    parser.add_argument("--proxy", default="http://127.0.0.1:61080")
    parser.add_argument("--from-pages", default="", help="已抓好的列表页目录")
    parser.add_argument("--api-dir", default="", help="已抓好的接口 JSON 目录（{id}.detail.json / {id}.res.json）")
    parser.add_argument("--include-ai", action="store_true", help="连 AI 翻译补丁一起收")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 条（调试用）")
    args = parser.parse_args()

    games = games_from_pages(Path(args.from_pages)) if args.from_pages else load_json(GAMES, [])
    if not games:
        raise SystemExit("没有条目：先跑 tools/moyu_scrape.py，或用 --from-pages 指向已抓好的页面")
    vnmap = load_json(VNMAP, {})
    if not vnmap:
        raise SystemExit(f"没有 {VNMAP}，先跑 tools/vndb_steam_map.py")

    wanted = {"汉化"} | ({"AI"} if args.include_ai else set())
    picked = [g for g in games if wanted & set(g.get("chips") or [])]
    # 先用卡片顺序上的 vndb 预筛：连 VNDB 都没收录 Steam 版的，就别浪费接口调用
    candidates = [g for g in picked if not g.get("vndb") or g["vndb"] in vnmap]
    if args.limit:
        candidates = candidates[: args.limit]
    print(f"卡片 {len(games)} 条 → 带汉化徽标 {len(picked)} 条 → 预筛后 {len(candidates)} 条待查接口")

    cache = load_json(CACHE, {})
    api_dir = Path(args.api_dir) if args.api_dir else None
    if api_dir:
        for path in api_dir.glob("*.detail.json"):
            gid = path.name.split(".")[0]
            try:
                detail = (json.loads(path.read_text(encoding="utf-8")) or {}).get("data") or {}
            except (OSError, ValueError):
                continue
            res_path = api_dir / f"{gid}.res.json"
            resources = []
            if res_path.exists():
                try:
                    resources = ((json.loads(res_path.read_text(encoding="utf-8")) or {})
                                 .get("data") or [])
                except (OSError, ValueError):
                    resources = []
            if detail:
                cache[gid] = {"detail": detail, "resources": resources}
        print(f"从 {api_dir} 读取了 {len(cache)} 条接口快照")
    session = make_session(args.proxy or None)

    def grab(game: dict) -> tuple[dict, dict]:
        key = str(game["id"])
        if key in cache:
            return game, cache[key]
        detail = get_json(session, f"/patch/{game['id']}") or {}
        resources = get_json(session, f"/patch/{game['id']}/resource") or []
        cache[key] = {"detail": detail, "resources": resources}
        return game, cache[key]

    todo = [g for g in candidates if str(g["id"]) not in cache]
    if todo:
        done = 0
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            for _ in pool.map(grab, todo):
                done += 1
                if done % 20 == 0:
                    print(f"  接口进度 {done}/{len(todo)}", flush=True)
                    CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")

    stats = {"无 vndb": 0, "非 Steam": 0, "无汉化资源": 0, "命中游戏": 0, "新增补丁": 0,
             "新建配置": 0, "合并进已有配置": 0, "重复跳过": 0}
    written: dict[str, dict] = {}
    order: list[str] = []

    for game in candidates:
        entry = cache.get(str(game["id"])) or {}
        detail = entry.get("detail") or {}
        resources = entry.get("resources") or []
        vndb = (detail.get("vndb_id") or game.get("vndb") or "").strip()
        if not vndb:
            stats["无 vndb"] += 1
            continue
        hit = vnmap.get(vndb)
        if not hit:
            stats["非 Steam"] += 1
            continue
        appid = str(hit["appid"])
        if not appid.isdigit():
            stats["非 Steam"] += 1
            continue

        names = detail.get("name") or {}
        title = names.get("zh-cn") or game.get("title") or names.get("ja-jp") or ""
        patches = []
        for resource in resources:
            if "manual" not in (resource.get("type") or []):
                continue
            if "zh-Hans" not in (resource.get("language") or []):
                continue
            if (resource.get("status") or 0) not in (0, None):
                continue
            patch = build_patch(resource, title, game["id"])
            if patch:
                patches.append(patch)
        patches.sort(key=lambda p: not p.get("_steam_hint"))
        for patch in patches:
            patch.pop("_steam_hint", None)
        if not patches:
            stats["无汉化资源"] += 1
            continue

        stats["命中游戏"] += 1
        path = CONFIG / f"{appid}.json"
        if appid in written:
            data = written[appid]
            stats["合并进已有配置"] += 1
        elif path.exists():
            data = load_json(path, {})
            stats["合并进已有配置"] += 1
        else:
            data = {
                "appid": appid,
                "name": title,
                "header": HEADER.format(appid=appid),
                "installDir": "",
                "notes": f"补丁来源 moyu.moe（鲲 Galgame 补丁库）{PAGE}{game['id']}；"
                         f"APPID 由 VNDB 发行版外链确认（{vndb} → {hit.get('release') or ''}）。",
                "r18": detail.get("content_limit") == "nsfw",
                "patches": [],
            }
            stats["新建配置"] += 1
        data.setdefault("patches", [])
        existing = {(p.get("url") or "").strip() for p in data["patches"]}
        for patch in patches:
            if patch["url"] in existing:
                stats["重复跳过"] += 1
                continue
            data["patches"].append(patch)
            existing.add(patch["url"])
            stats["新增补丁"] += 1
        if appid not in written:
            order.append(appid)
        written[appid] = data

    print("统计：", stats)
    print("涉及游戏：", ", ".join(order[:25]) + (" …" if len(order) > 25 else ""))
    if args.dry_run:
        print("--dry-run：未写盘")
        return 0
    for appid in order:
        (CONFIG / f"{appid}.json").write_text(
            json.dumps(written[appid], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {len(order)} 个配置文件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
