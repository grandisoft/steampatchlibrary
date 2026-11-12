#!/usr/bin/env python3
"""为「有直链的游侠汉化补丁」确认真实 Steam APPID。

流程：
  1. 抓游侠详情页，取 sKeyword（中/英名）、gamecard_pc 里的官方英文名、
     补丁说明里是否提到 Steam；
  2. 先用归一化游戏名与现有 config/ 里的游戏名比对（零请求，直接命中已有 APPID）；
  3. 否则按「英文名(english) → 中文名(schinese) → 其余关键词」顺序
     请求 Steam storesearch，只接受唯一精确匹配（归一化后完全相等），
     并排除组合包 / DLC / 原声带 / 体验版等非本体条目；
  4. 再以 appdetails 确认 type=game（锁区作品追加 cc=us&l=english 兜底）。

按项目收录规则：APPID 拿不准一律不加；同一个游戏只保留最新一条补丁。
输出 build_cache/ali213/matched.json（不入库的中间数据）。
用法：
    python tools/ali213_match.py --limit 20
    python tools/ali213_match.py
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "build_cache" / "ali213"
LINKS = DATA / "links.json"
OUT = DATA / "matched.json"
MATCH_CACHE = DATA / "match_cache.json"
CONFIRM_CACHE = DATA / "confirm_cache.json"
CACHE = ROOT / "build_cache" / "ali213_detail"
CONFIG = ROOT / "config"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
PROXY = ["--proxy", "http://127.0.0.1:61080"]
DETAIL = "https://patch.ali213.net/showpatch/{}.html"

SKEYWORD = re.compile(r"sKeyword\s*=\s*'([^']*)'")
GLOBAL_NAME = re.compile(r"global_name\s*=\s*[`\"]([^`\"]*)")
GAMECARD = re.compile(
    r'<div class="tit"[^>]*>.*?<a[^>]*>([^<]+)</a><span>([^<]*)</span>', re.S)
BOOK = re.compile(r"《([^》]+)》")
BAD_WORDS = ("组合包", "捆绑包", "Bundle", "DLC", "原声带", "Soundtrack",
             "体验版", "Demo", "试玩", "季票", "Season Pass", "预购", "特典")


def norm(s: str) -> str:
    # 必须先去掉 ™/®/© 再 NFKC：否则 ™ 会被展开成字母 "tm"，
    # 让「South Park: The Stick of Truth」匹配不上带 ™ 的商店名。
    s = (s or "").replace("™", "").replace("®", "").replace("©", "")
    s = unicodedata.normalize("NFKC", s).lower()
    return "".join(ch for ch in s
                   if ch.isalnum() or "\u4e00" <= ch <= "\u9fff"
                   or "\u3040" <= ch <= "\u30ff")


def title_game(title: str) -> str:
    """从补丁标题粗提游戏名，用于同游戏多版本补丁去重。"""
    m = BOOK.search(title)
    if m:
        return m.group(1).strip()
    s = re.sub(r"[（(【\[].*?[)）】\]]", " ", title)
    s = re.sub(r"(简体|繁体|中文|简中|官方|游侠|LMAO|蒹葭|雪樱).*?(汉化|补丁|整合包|工具|版).*$",
               "", s)
    return s.strip(" ·-—_vV0123456789.")


_SEARCH_CACHE: dict[tuple[str, str], list[dict]] = {}
_SEARCH_LOCK = threading.Lock()


def fetch(url: str, timeout: int = 18, use_proxy: bool = True) -> bytes:
    """Steam API 必须走 61080；游侠详情页走环境默认代理更快。

    超时/失败一律返回 b""（调用方按空结果处理），绝不抛异常——否则单条
    卡住的 Steam 查询会让整个线程池 map 中断、前面已匹配的进度丢失。
    """
    cmd = ["curl", "-sS", "-L", "--max-time", str(timeout), "-A", UA]
    if use_proxy:
        cmd += PROXY
    for attempt in range(3):
        try:
            r = subprocess.run(cmd + [url], capture_output=True, timeout=timeout + 5)
        except subprocess.TimeoutExpired:
            time.sleep(0.5 * (attempt + 1))
            continue
        if r.returncode == 0 and len(r.stdout) > 40:
            return r.stdout
        time.sleep(0.3 * (attempt + 1))
    return b""


def detail(pid: str) -> dict:
    dest = CACHE / f"{pid}.html"
    if dest.exists() and dest.stat().st_size > 5000:
        html = dest.read_text(encoding="utf-8", errors="replace")
    else:
        html = fetch(DETAIL.format(pid), use_proxy=False).decode("utf-8", "replace")
        if len(html) > 5000:
            dest.write_text(html, encoding="utf-8")
    sk = SKEYWORD.search(html)
    gc = GAMECARD.search(html)
    return {
        "keywords": [x.strip() for x in (sk.group(1).split(",") if sk else []) if x.strip()],
        "card_cn": gc.group(1).strip() if gc else "",
        "card_en": gc.group(2).strip() if gc else "",
        "mentions_steam": bool(re.search(r"steam", html, re.I)),
        "html_len": len(html),
    }


def load_existing() -> dict[str, str]:
    """归一化游戏名 -> 已有 APPID（只用名称完全相等，避免误配）。"""
    out: dict[str, str] = {}
    for p in sorted(CONFIG.glob("*.json")):
        if p.stem.startswith("_"):
            continue
        # 9 开头 9 位是项目内部占位 ID（未确认真实 Steam APPID），不能挂新补丁。
        if len(p.stem) == 9 and p.stem.startswith("9"):
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name = norm(str(d.get("name", "")))
        if name and len(name) >= 2:
            out.setdefault(name, p.stem)
    return out


def search(term: str, lang: str) -> list[dict]:
    if not term:
        return []
    key = (term, lang)
    with _SEARCH_LOCK:
        if key in _SEARCH_CACHE:
            return _SEARCH_CACHE[key]
    url = ("https://store.steampowered.com/api/storesearch/?term="
           + quote(term) + f"&l={lang}&cc={'us' if lang == 'english' else 'cn'}")
    raw = fetch(url)
    try:
        items = json.loads(raw.decode("utf-8", "replace")).get("items", [])
    except (ValueError, AttributeError):
        items = []
    # 空结果不缓存：可能是网络抖动，下次允许重试。
    if items:
        with _SEARCH_LOCK:
            _SEARCH_CACHE[key] = items
    return items


def exact_hit(term: str, lang: str) -> list[tuple[str, str]]:
    target = norm(term)
    if not target:
        return []
    hits = []
    for it in search(term, lang):
        if it.get("type") != "app":
            continue
        name = str(it.get("name", ""))
        if any(w.lower() in name.lower() for w in BAD_WORDS):
            continue
        if norm(name) == target:
            hits.append((str(it.get("id")), name))
    return list(dict.fromkeys(hits))


def confirm_game(appid: str) -> str:
    """appdetails 确认是游戏本体；返回商店中文名（取不到返回空串）。"""
    for lang_cc in (("schinese", "cn"), ("english", "us")):
        url = ("https://store.steampowered.com/api/appdetails?appids=" + appid
               + f"&l={lang_cc[0]}&cc={lang_cc[1]}")
        raw = fetch(url, timeout=20)
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
            data = (obj.get(appid) or {}).get("data") or {}
        except (ValueError, AttributeError):
            continue
        if data.get("type") == "game":
            return str(data.get("name", ""))
        if data:
            return ""  # 查到了但不是游戏本体（DLC/软件/音乐）
    return ""


def game_names(item: dict, det: dict) -> list[str]:
    names: list[str] = []
    # 官方英文名最准（Steam 英文索引最全），放在最前。
    if det.get("card_en"):
        names.append(det["card_en"])
    m = BOOK.search(item["title"])
    if m:
        names.append(m.group(1).strip())
    if det.get("card_cn"):
        names.append(det["card_cn"])
    for k in det.get("keywords", []):
        names.append(k)
    seen, out = set(), []
    for n in names:
        n = n.strip()
        key = norm(n)
        if key and key not in seen:
            seen.add(key)
            out.append(n)
    return out[:6]


def match_one(item: dict, existing: dict[str, str]) -> dict:
    det = detail(item["id"])
    names = game_names(item, det)
    result = {"appid": "", "matched_by": "", "store_name": "",
              "game_name": names[0] if names else item["title"],
              "card_en": det["card_en"], "keywords": det["keywords"],
              "mentions_steam": det["mentions_steam"], "queries": 0}

    # 1) 现有配置库直接命中
    for n in names:
        if norm(n) in existing:
            result.update(appid=existing[norm(n)], matched_by="existing:" + n)
            return result

    # 2) Steam 搜索：英文名优先，再中文名，再其余关键词
    terms: list[tuple[str, str]] = []
    for n in names:
        is_en = not re.search(r"[\u4e00-\u9fff]", n)
        terms.append((n, "english" if is_en else "schinese"))
    # 英文查询排前面
    terms.sort(key=lambda x: x[1] != "english")
    for term, lang in terms[:3]:
        result["queries"] += 1
        hits = exact_hit(term, lang)
        if len(hits) == 1:
            appid, sname = hits[0]
            result.update(appid=appid, matched_by=f"steam:{lang}:{term}",
                          store_name=sname, game_name=sname)
            return result
        if len(hits) > 1:
            # 多个同名条目（不同地区版本）→ APPID 拿不准，不加
            result["matched_by"] = f"ambiguous:{term}:{len(hits)}"
            return result
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--no-confirm", action="store_true", help="跳过 appdetails 复核（试跑用）")
    ap.add_argument("--retry-misses", action="store_true",
                    help="清掉缓存里未命中的结果重新匹配（修正匹配规则后补跑用）")
    args = ap.parse_args()

    CACHE.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    items = json.loads(LINKS.read_text(encoding="utf-8"))["items"]
    # 同一游戏的多版本/多次更新汉化补丁只查最新一条，避免重复请求与重复入库。
    before = len(items)
    seen_games: set[str] = set()
    deduped: list[dict] = []
    for it in items:  # links.json 已按 更新时间 + id 倒序
        key = norm(title_game(it["title"])) or it["id"]
        if key in seen_games:
            continue
        seen_games.add(key)
        deduped.append(it)
    items = deduped
    if args.limit:
        items = items[:args.limit]
    existing = load_existing()
    mcache: dict[str, dict] = {}
    if MATCH_CACHE.exists():
        try:
            mcache = json.loads(MATCH_CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            mcache = {}
    if args.retry_misses:
        dropped = 0
        for key, value in list(mcache.items()):
            if not value.get("appid"):
                mcache.pop(key, None)
                dropped += 1
        print(f"补跑模式：清掉 {dropped} 条未命中缓存，重新匹配", flush=True)
    print(f"列表 {before} 条 → 按游戏去重 {len(items)} 条（本次处理），"
          f"已有缓存 {len(mcache)} 条，现有配置名 {len(existing)} 个，并发 {args.workers}",
          flush=True)

    def work(it: dict) -> dict:
        hit = mcache.get(it["id"])
        return hit if hit is not None else match_one(it, existing)

    results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, (it, r) in enumerate(zip(items, pool.map(work, items)), 1):
            mcache[it["id"]] = r
            results.append(r)
            if i % 200 == 0:
                MATCH_CACHE.write_text(json.dumps(mcache, ensure_ascii=False), encoding="utf-8")
                print(f"  已匹配 {i}/{len(items)}，命中 APPID "
                      f"{sum(1 for x in results if x['appid'])}", flush=True)
    MATCH_CACHE.write_text(json.dumps(mcache, ensure_ascii=False), encoding="utf-8")

    matched: list[dict] = []
    for it, r in zip(items, results):
        if not r["appid"]:
            continue
        merged = {**it, **r}
        matched.append(merged)

    # appdetails 复核（只对每个候选 APPID 做一次）
    if not args.no_confirm:
        appids = sorted({m["appid"] for m in matched})
        ccache: dict[str, str] = {}
        if CONFIRM_CACHE.exists():
            try:
                ccache = json.loads(CONFIRM_CACHE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                ccache = {}
        todo = [a for a in appids if a not in ccache]
        print(f"复核 {len(appids)} 个 APPID（待查 {len(todo)}）…", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            for j, (appid, name) in enumerate(zip(todo, pool.map(confirm_game, todo)), 1):
                ccache[appid] = name
                if j % 200 == 0:
                    CONFIRM_CACHE.write_text(json.dumps(ccache, ensure_ascii=False),
                                            encoding="utf-8")
                    print(f"  已复核 {j}/{len(todo)}", flush=True)
        CONFIRM_CACHE.write_text(json.dumps(ccache, ensure_ascii=False), encoding="utf-8")
        matched = [m for m in matched if ccache.get(m["appid"])]
        for m in matched:
            m["confirmed_name"] = ccache.get(m["appid"], "")

    # 同一 APPID 只保留最新一条（date+id 倒序，links.json 已排好序）
    seen, final = set(), []
    for m in matched:
        if m["appid"] in seen:
            continue
        seen.add(m["appid"])
        final.append(m)

    OUT.write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "https://patch.ali213.net/hanhua/",
        "policy": "唯一精确名称匹配 + appdetails 确认游戏本体；APPID 拿不准不加；同一游戏只留最新一条",
        "candidates": len(items),
        "matched": len(final),
        "items": final,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n可入库 {len(final)} 条（候选 {len(items)}），已写 {OUT}", flush=True)
    for m in final[:20]:
        print(f"  + {m['appid']:<9} {m['game_name'][:28]:<30} {m['id']} {m['matched_by'][:40]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
