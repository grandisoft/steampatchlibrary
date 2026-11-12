#!/usr/bin/env python3
"""用「Steam CDN 头图存在性」替代被 403 封禁的 appdetails 复核，重建 matched.json。

背景：Steam 商店 API（storesearch/appdetails）经代理已被 Akamai 403 封禁，
原 confirm 阶段把大量「精确唯一名称匹配」的候选误判为空而丢弃。本脚本：
  - 取 match_cache 里所有「精确唯一名称匹配」(steam:*/existing:*) 的候选；
  - 用 cdn.cloudflare.steamstatic.com 的 header.jpg 直连探测（不经过被封代理）
    验证 APPID 真实存在（200 = 存在；其余 = 丢弃）；
  - 重建 matched.json（沿用原去重/合并逻辑），confirmed_name 优先取原确认名，
    否则取商店名/匹配名。
输出 build_cache/ali213/matched.json。
"""
from __future__ import annotations
import concurrent.futures, json, re, subprocess, threading, time, unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "build_cache" / "ali213"
LINKS = DATA / "links.json"
MATCH = DATA / "match_cache.json"
CONFIRM = DATA / "confirm_cache.json"
OUT = DATA / "matched.json"
CDN = "https://cdn.cloudflare.steamstatic.com/steam/apps/{}/header.jpg"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
_lock = threading.Lock()

BOOK = re.compile(r"《([^》]+)》")
BAD_WORDS = ("组合包", "捆绑包", "Bundle", "DLC", "原声带", "Soundtrack",
             "体验版", "Demo", "试玩", "季票", "Season Pass", "预购", "特典")

def norm(s: str) -> str:
    s = (s or "").replace("™", "").replace("®", "").replace("©", "")
    s = unicodedata.normalize("NFKC", s).lower()
    return "".join(ch for ch in s
                   if ch.isalnum() or "\u4e00" <= ch <= "\u9fff"
                   or "\u3040" <= ch <= "\u30ff")

def title_game(title: str) -> str:
    m = BOOK.search(title)
    if m:
        return m.group(1).strip()
    s = re.sub(r"[（(【\[].*?[)）】\]]", " ", title)
    s = re.sub(r"(简体|繁体|中文|简中|官方|游侠|LMAO|蒹葭|雪樱).*?(汉化|补丁|整合包|工具|版).*$", "", s)
    return s.strip(" ·-—_vV0123456789.")

def cdn_ok(appid: str) -> bool:
    """直连 Steam CDN 验证 APPID 对应商店页/头图存在（不经过被封代理）。"""
    for attempt in range(3):
        try:
            r = subprocess.run(
                ["curl", "-sS", "-L", "--max-time", "10", "-A", UA, "-o", "/dev/null",
                 "-w", "%{http_code}", CDN.format(appid)],
                capture_output=True, text=True, timeout=14)
        except subprocess.TimeoutExpired:
            time.sleep(0.4)
            continue
        if r.returncode == 0 and r.stdout.strip() == "200":
            return True
        time.sleep(0.3)
    return False

def main() -> int:
    links = json.loads(LINKS.read_text(encoding="utf-8"))["items"]
    mcache = json.loads(MATCH.read_text(encoding="utf-8"))
    ccache = json.loads(CONFIRM.read_text(encoding="utf-8")) if CONFIRM.exists() else {}

    # 去重（与原脚本一致：同一游戏只处理最新一条）
    seen_games: set[str] = set()
    deduped: list[dict] = []
    for it in links:
        key = norm(title_game(it["title"])) or it["id"]
        if key in seen_games:
            continue
        seen_games.add(key)
        deduped.append(it)
    print(f"链接 {len(links)} → 去重 {len(deduped)}", flush=True)

    # 候选 = 有 APPID 且来自精确唯一名称匹配 / 现有配置
    candidates = []
    for it in deduped:
        rec = mcache.get(it["id"])
        if not rec or not rec.get("appid"):
            continue
        mb = rec.get("matched_by", "")
        if not (mb.startswith("steam:") or mb.startswith("existing:")):
            continue
        candidates.append((it, rec))
    print(f"精确匹配候选 {len(candidates)}", flush=True)

    # CDN 直连验证 APPID 存在性
    appids = sorted({rec["appid"] for _, rec in candidates})
    ok: dict[str, bool] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        futs = {pool.submit(cdn_ok, a): a for a in appids}
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            a = futs[fut]
            ok[a] = fut.result()
            done += 1
            if done % 200 == 0:
                print(f"  CDN 验证 {done}/{len(appids)}", flush=True)
    valid = sum(1 for v in ok.values() if v)
    print(f"APPID 经 CDN 验证存在 {valid}/{len(appids)}", flush=True)

    items = []
    for it, rec in candidates:
        aid = rec["appid"]
        if not ok.get(aid):
            continue
        merged = dict(it)
        merged.update(rec)
        merged["confirmed_name"] = ccache.get(aid) or rec.get("store_name") or rec.get("game_name") or it["title"]
        items.append(merged)

    # 同一 APPID 只留最新一条
    seen, final = set(), []
    for m in items:
        if m["appid"] in seen:
            continue
        seen.add(m["appid"])
        final.append(m)

    OUT.write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "https://patch.ali213.net/hanhua/",
        "policy": ("精确唯一名称匹配(storesearch) + Steam CDN 头图存在性验证替代被 403 封禁的 "
                   "appdetails 复核；APPID 拿不准不加；同一游戏只留最新一条"),
        "candidates": len(deduped),
        "matched": len(final),
        "items": final,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n可入库 {len(final)} 条（候选 {len(candidates)}，CDN 验证存在 {valid}），已写 {OUT}", flush=True)
    for m in final[:15]:
        print(f"  + {m['appid']:<9} {str(m['confirmed_name'])[:32]:<34} {m['id']} {m['matched_by'][:30]}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
