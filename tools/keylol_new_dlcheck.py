#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 f257 首页新帖提取到的资源链接可达性。"""
import json, pathlib, re, urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
ROWS = json.loads((ROOT / "keylol_new_probe.json").read_text(encoding="utf-8"))
OUT = ROOT / "keylol_new_dlcheck.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
OLD_CTFILE = re.compile(r"(https?://)(?:[a-z0-9-]+\.)?(?:545c|474b)\.com", re.I)


def normalize(u):
    u = urllib.parse.unquote(u)
    if u.startswith("https://steamcommunity.com/linkfilter/?u="):
        u = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("u", [u])[0]
    if OLD_CTFILE.search(u):
        u = OLD_CTFILE.sub(r"\1url93.ctfile.com", u)
    return u


def probe(u):
    u = normalize(u)
    req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": UA})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        r = op.open(req, timeout=25)
        return {"url": u, "http": r.status, "ok": True, "final": r.geturl()}
    except urllib.error.HTTPError as e:
        if e.code in (403, 405, 501):
            try:
                req2 = urllib.request.Request(u, headers={"User-Agent": UA, "Range": "bytes=0-255"})
                r = op.open(req2, timeout=25)
                return {"url": u, "http": r.status, "ok": True, "via": "GET", "final": r.geturl()}
            except Exception as ex:
                return {"url": u, "http": e.code, "ok": False, "err": str(ex)[:100]}
        return {"url": u, "http": e.code, "ok": False}
    except Exception as e:
        return {"url": u, "http": 0, "ok": False, "err": str(e)[:100]}


def main():
    urls = []
    for r in ROWS:
        for u in r.get("downloads", []):
            n = normalize(u)
            if n not in urls:
                urls.append(n)
    print("urls", len(urls), flush=True)
    results = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(probe, u): u for u in urls}
        for f in as_completed(futs):
            r = f.result(); results[r["url"]] = r
    OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for u in urls:
        r = results[u]
        print(r.get("http"), "OK" if r["ok"] else "FAIL", u[:110], r.get("err", ""), flush=True)
    print("ok", sum(1 for r in results.values() if r["ok"]), "fail", sum(1 for r in results.values() if not r["ok"]))


if __name__ == "__main__":
    main()
