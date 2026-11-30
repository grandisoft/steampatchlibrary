#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取 Keylol f257 华语汉化版块全部列表页（公开，无需 cookie）。"""
import pathlib, time, urllib.request, sys
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
PAGES = ROOT / "keylol_pages"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
TOTAL = 168
COOKIE = ""
FORCE = False

def fetch(p):
    out = PAGES / f"f257_p{p}.html"
    if out.exists() and out.stat().st_size > 60000 and not FORCE:
        return p, "cached", out.stat().st_size
    url = f"https://keylol.com/f257-{p}"
    for a in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Cookie": COOKIE})
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            h = op.open(req, timeout=40).read()
            out.write_bytes(h)
            return p, "ok", len(h)
        except Exception as e:
            if a == 2:
                return p, "err", str(e)[:80]
            time.sleep(1.0 * (a + 1))

def main():
    global COOKIE, FORCE
    COOKIE = (ROOT / "keylol_cookie.txt").read_text(encoding="utf-8")
    FORCE = "--force" in sys.argv
    PAGES.mkdir(exist_ok=True)
    n = int(sys.argv[1]) if len(sys.argv) > 1 else TOTAL
    done = 0
    # --force：把所有 <60KB 的页号加入待抓列表（直接覆盖写入，不删除文件）
    targets = list(range(1, n + 1))
    if "--force" in sys.argv:
        targets = [p for p in targets
                   if not (PAGES / f"f257_p{p}.html").exists()
                   or (PAGES / f"f257_p{p}.html").stat().st_size < 60000]
        print("refetch targets", len(targets), flush=True)
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(fetch, p): p for p in targets}
        for f in as_completed(futs):
            p, st, v = f.result()
            done += 1
            if done % 20 == 0:
                print(f"{done}/{n} (p{p} {st} {v})", flush=True)
    ok = sum(1 for p in range(1, n+1) if (PAGES/f"f257_p{p}.html").exists())
    print("pages on disk", ok, "/", n)

if __name__ == "__main__":
    main()
