#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量校验 Keylol 汇总帖里 943 个帖子：是否存活、是否含下载链接。

用法：
  python tools/keylol_links.py            # 全量校验（低并发）
  python tools/keylol_links.py --limit N  # 只校验前 N 个（调试）
结果写入 tools/keylol_forum_links.json（增量保存）。
"""
import sys, re, json, pathlib, time, html, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
TIDS = json.loads((ROOT / "keylol_forum_tids.json").read_text(encoding="utf-8"))
OUT = ROOT / "keylol_forum_links.json"
COOKIE = (ROOT / "keylol_cookie.txt").read_text(encoding="utf-8")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")

NETDISK = re.compile(r"pan\.baidu\.com|yun\.baidu\.com|aliyundrive|pan\.quark\.cn|"
                     r"cloud\.189\.cn|ctfile\.com|\.rar\b|\.7z\b|\.zip\b|"
                     r"attachment\.php\?aid=|kdocs\.cn|drive\.google\.com|"
                     r"mega\.nz|onedrive|1drv\.ms|"
                     r"codebay\.in|ali213|patch\.ali213|gamersky|"
                     r"kuai\.xunlei\.com|verycd\.com|115\.com|lanzou|"
                     r"pan\.xunlei\.com|dl\.nedmay\.com|mediafire|"
                     r"uploaded\.net|catbox\.moe|workupload|pixeldrain", re.I)
DEAD = re.compile(r"该主题不存在|帖子不存在|指定的主题不存在|主题已被删除|"
                  r"您访问的页面不存在|抱歉，本帖要求阅读权限|"
                  r"抱歉，您没有权限|该帖已被屏蔽|内容已被删除", re.I)
# 只有在标题里明确表示「完整游戏本体」才算完整包；「汉化绿色包」「全内核中文化」
# 「全成就」等都是补丁/便携汉化包，不是完整游戏本体。
FULLGAME = re.compile(r"(完整游戏|游戏完整版|完整版游戏|免安装完整|"
                      r"学习版|硬盘版|游戏本体|未加密版|破解版)", re.I)


def probe(tid, retries=2):
    url = f"https://keylol.com/t{tid}-1-1"
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"Cookie": COOKIE, "User-Agent": UA})
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            h = op.open(req, timeout=35).read().decode("utf-8", "replace")
            break
        except Exception as e:
            if attempt == retries:
                return {"tid": tid, "status": "error", "error": str(e)[:120]}
            time.sleep(1.2 * (attempt + 1))
    m = re.search(r"<title>(.*?)</title>", h, re.S | re.I)
    title = html.unescape(m.group(1)).strip() if m else ""
    title = re.sub(r"\s*-\s*华语汉化.*$", "", title)
    title = re.sub(r"\s+-\s+其乐 Keylol.*$", "", title)
    dead_m = DEAD.search(h)
    has_post = 'id="postmessage_' in h
    # 只在前几个楼层里找下载链接
    bodies = re.findall(r'id="postmessage_\d+"(.*?)(?=id="postmessage_\d+"|\Z)', h, re.S)
    dl = []
    for b in bodies[:4]:
        for u in re.findall(r'(?:href|value)=["\'](https?://[^"\']+)', b):
            u = html.unescape(u)
            if NETDISK.search(u):
                dl.append(u)
        for u in re.findall(r"(?:href|value)=[\"'](attachment\.php\?aid=\d+)", b):
            dl.append(u)
    dl = list(dict.fromkeys(dl))
    status = "dead" if dead_m else ("alive" if has_post else "unknown")
    return {"tid": tid, "status": status,
            "dead_reason": dead_m.group(0) if dead_m else "",
            "title": title[:160], "posts": len(bodies),
            "download_count": len(dl), "downloads": dl[:10],
            "fullgame_hint": bool(FULLGAME.search(title)),
            "url": url}


def main():
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])
    tids = TIDS[:limit] if limit else TIDS
    results = {}
    if OUT.exists():
        try:
            results = {r["tid"]: r for r in json.loads(OUT.read_text(encoding="utf-8"))}
        except Exception:
            results = {}
    todo = [t for t in tids if t not in results or results[t].get("status") == "error"]
    if "--recheck-nodl" in sys.argv:
        todo = [t for t in tids if t in results and results[t].get("download_count", 0) == 0]
        print(f"RECHECK-NODL todo={len(todo)}", flush=True)
    print(f"total={len(TIDS)} todo={len(todo)} already={len(results)}", flush=True)
    done = 0
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(probe, t): t for t in todo}
        for fut in as_completed(futs):
            r = fut.result()
            results[r["tid"]] = r
            done += 1
            if done % 25 == 0:
                OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  {done}/{len(todo)}", flush=True)
    OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    vals = list(results.values())
    from collections import Counter
    print("STATUS", Counter(r.get("status") for r in vals))
    print("with download", sum(1 for r in vals if r.get("download_count", 0) > 0))
    print("fullgame hint", sum(1 for r in vals if r.get("fullgame_hint")))


if __name__ == "__main__":
    main()
