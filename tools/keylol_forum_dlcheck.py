#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""验证 Keylol 资源帖里的下载链接可达性，并把城通旧域名规范化为新域名。

- 城通 545c.com / 474b.com 短链 -> 尝试解析为 ctfile.com；无法解析的标记待人工。
- 对每个下载链接发 HEAD/GET，记录 HTTP 状态与最终 URL；网盘页只能确认「页面可达」，
  文件是否仍存在需人工确认（这与项目现有 Keylol 条目的手动下载口径一致）。
结果 -> tools/keylol_forum_dlcheck.json
"""
import json, pathlib, re, urllib.request, urllib.error, time
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "keylol_forum_dlcheck.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")

# 城通历史短域名 -> 正牌域名（保留路径；新域名统一为 ctfile.com）
OLD_CTFILE = re.compile(r"(https?://)(?:[a-z0-9-]+\.)?(?:545c|474b)\.com", re.I)


def normalize_ctfile(url):
    """把城通历史短域名改写为 ctfile.com 新域名，无法安全改写的原样返回并标记。"""
    if re.search(r"545c\.com|474b\.com", url, re.I):
        return re.sub(r"(https?://)(?:[a-z0-9-]+\.)?(?:545c|474b)\.com",
                      r"\1url93.ctfile.com", url, flags=re.I), True
    return url, False


def probe(url):
    url, normalized = normalize_ctfile(url)
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        r = op.open(req, timeout=20)
        return {"url": url, "normalized": normalized, "http": r.status,
                "final": r.geturl(), "ok": True}
    except urllib.error.HTTPError as e:
        # 405：服务器不支持 HEAD，改 GET
        if e.code in (403, 405, 501):
            try:
                req2 = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-255"})
                r = op.open(req2, timeout=20)
                return {"url": url, "normalized": normalized, "http": r.status,
                        "final": r.geturl(), "ok": True, "via": "GET"}
            except Exception as ex:
                return {"url": url, "normalized": normalized, "http": e.code,
                        "ok": False, "err": str(ex)[:100]}
        return {"url": url, "normalized": normalized, "http": e.code, "ok": False}
    except Exception as e:
        return {"url": url, "normalized": normalized, "http": 0,
                "ok": False, "err": str(e)[:100]}


def main():
    links = json.loads((ROOT / "keylol_forum_links.json").read_text(encoding="utf-8"))
    urls = []
    for x in links:
        for u in x.get("downloads", []):
            urls.append(u)
    urls = list(dict.fromkeys(urls))
    print("unique download urls", len(urls), flush=True)
    results = {}
    if OUT.exists():
        results = {r["url"]: r for r in json.loads(OUT.read_text(encoding="utf-8"))}
    todo = [u for u in urls if u not in results]
    print("todo", len(todo), flush=True)
    done = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(probe, u): u for u in todo}
        for f in as_completed(futs):
            r = f.result(); results[r["url"]] = r; done += 1
            if done % 40 == 0:
                OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  {done}/{len(todo)}", flush=True)
    OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    vals = list(results.values())
    print("OK", sum(1 for r in vals if r.get("ok")),
          "FAILED", sum(1 for r in vals if not r.get("ok")),
          "normalized", sum(1 for r in vals if r.get("normalized")))


if __name__ == "__main__":
    main()
