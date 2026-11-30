#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对「可添加」的 Keylol 帖子抓正文，提取 Steam APPID 与游戏名。

- APPID 来源：帖内 store.steampowered.com/app/<id> / steam static header / steam:// 链接
- 游戏名：优先中文名（若有），否则从标题《》内或去掉「汉化补丁」等后缀
- 无 APPID：留空，后续由生成器用合成 ID
结果增量写入 tools/keylol_forum_detail.json
"""
import json, pathlib, re, html, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "keylol_forum_detail.json"
COOKIE = (ROOT / "keylol_cookie.txt").read_text(encoding="utf-8")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")

REPORT = json.loads((ROOT / "keylol_forum_report.json").read_text(encoding="utf-8"))
TASKS = [r for r in REPORT["rows"] if r["verdict"] == "可添加"]

APPID_RE = re.compile(r"steampowered\.com/app/(\d+)")
STEAM_STATIC = re.compile(r"steamstatic\.com/steam/apps/(\d+)")
STEAM_PROTO = re.compile(r"steam://(?:run|install)/(\d+)")


def clean_title(t):
    t = re.sub(r"^\s*【[^】]*】\s*", "", t)
    t = re.sub(r"^\s*\[[^\]]*\]\s*", "", t)
    # 书名号内优先
    m = re.search(r"《([^》]+)》", t)
    if m:
        inner = m.group(1)
        # 若书名号内既含英文又含中文，取整体（去掉纯中文译名保留英文主名的情况另说）
        return inner.strip()
    # 去掉常见后缀
    t = re.sub(r"\s*(AI)?(简体|繁体)?(中文|汉化|汉化补丁|补丁|简中|繁中|绿色版|完整版).*$", "", t)
    t = re.sub(r"\s*v?\d+(\.\d+)*.*$", "", t)
    return t.strip(" -—《》[]【】") or t.strip()


def probe(tid):
    url = f"https://keylol.com/t{tid}-1-1"
    for a in range(3):
        try:
            req = urllib.request.Request(url, headers={"Cookie": COOKIE, "User-Agent": UA})
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            h = op.open(req, timeout=35).read().decode("utf-8", "replace")
            break
        except Exception as e:
            if a == 2:
                return {"tid": tid, "appid": "", "error": str(e)[:100]}
            time.sleep(1.0 * (a + 1))
    ids = (APPID_RE.findall(h) + STEAM_STATIC.findall(h) + STEAM_PROTO.findall(h))
    # 去掉明显的非游戏 APPID（如 100 以下的），取出现最多的
    from collections import Counter
    ids = [x for x in ids if x.isdigit() and int(x) >= 10]
    appid = Counter(ids).most_common(1)[0][0] if ids else ""
    return {"tid": tid, "appid": appid, "appid_candidates": list(dict.fromkeys(ids))[:5]}


def main():
    results = {}
    if OUT.exists():
        results = {r["tid"]: r for r in json.loads(OUT.read_text(encoding="utf-8"))}
    todo = [t for t in TASKS if t["tid"] not in results or results[t["tid"]].get("error")]
    print(f"tasks={len(TASKS)} todo={len(todo)} already={len(results)}", flush=True)
    done = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(probe, t["tid"]): t for t in todo}
        for f in as_completed(futs):
            r = f.result(); results[r["tid"]] = r; done += 1
            if done % 100 == 0:
                OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  {done}/{len(todo)}", flush=True)
    # 合并标题、干净游戏名
    by_tid = {t["tid"]: t for t in TASKS}
    for tid, r in results.items():
        t = by_tid.get(tid, {})
        r["title"] = t.get("title", "")
        r["url"] = t.get("url", "")
        r["game_name"] = clean_title(t.get("title", ""))
    OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    print("with appid", sum(1 for r in results.values() if r.get("appid")),
          "without", sum(1 for r in results.values() if not r.get("appid")))


if __name__ == "__main__":
    main()
