#!/usr/bin/env python3
"""抓取游侠网「汉化补丁」栏目 https://patch.ali213.net/hanhua/ 的全部列表页。

列表页结构：每页 20 条 `<div class="c-list">`，含
  * `<a class="title" href="/showpatch/<id>.html">补丁标题</a>`
  * `<div class="info"><span>大小：..</span><span>更新时间：YYYY-MM-DD</span></div>`
分页 `/hanhua/index_N.html`（N=2..304），N 越界会 302 回首页。

输出 build_cache/ali213/raw.json（只含列表信息，不含下载直链，不入库）。
用法：
    python tools/ali213_scrape.py --limit 3      # 试跑
    python tools/ali213_scrape.py                # 全量 304 页
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "build_cache" / "ali213"
OUT = DATA / "raw.json"
CACHE = ROOT / "build_cache" / "ali213_pages"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
BASE = "https://patch.ali213.net"
FIRST = BASE + "/hanhua/"
PAGE = BASE + "/hanhua/index_{}.html"
LAST_PAGE = 304

C_LIST = re.compile(r'<div class="c-list"[^>]*>(.*?)(?=<div class="c-list"|<div class="fenye"|$)', re.S)
A_TAG = re.compile(r'<a\b([^>]*)>(.*?)</a>', re.S)
HREF = re.compile(r'href="/showpatch/(\d+)\.html"')
TITLE_ATTR = re.compile(r'title="([^"]*)"')
SIZE = re.compile(r'大小：\s*([^<]+)')
DATE = re.compile(r'更新时间：\s*(\d{4}-\d{2}-\d{2})')


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s)).strip()


def fetch(url: str, dest: Path) -> str:
    if dest.exists() and dest.stat().st_size > 5000:
        return dest.read_text(encoding="utf-8", errors="replace")
    for attempt in range(3):
        r = subprocess.run(
            ["curl", "-sS", "-L", "--max-time", "25", "-A", UA, url],
            capture_output=True, timeout=30,
        )
        if r.returncode == 0 and len(r.stdout) > 5000:
            text = r.stdout.decode("utf-8", "replace")
            dest.write_text(text, encoding="utf-8")
            return text
        time.sleep(1 + attempt)
    raise RuntimeError(f"抓取失败：{url}")


def parse(html: str, page: int) -> list[dict]:
    out = []
    for blk in C_LIST.findall(html):
        pid, title = "", ""
        # 早期页面的 <a class="title"></a> 是空文本，标题只写在 title 属性里。
        for attrs, inner in A_TAG.findall(blk):
            if 'class="title"' not in attrs:
                continue
            hm = HREF.search(attrs)
            if not hm:
                continue
            tm = TITLE_ATTR.search(attrs)
            pid = hm.group(1)
            title = clean(tm.group(1)) if tm else clean(inner)
            break
        if not pid or not title:
            continue
        sm, dm = SIZE.search(blk), DATE.search(blk)
        out.append({
            "id": pid,
            "title": title,
            "page": page,
            "url": f"{BASE}/showpatch/{pid}.html",
            "size_text": sm.group(1).strip() if sm else "",
            "date": dm.group(1) if dm else "",
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=LAST_PAGE, help="只抓前 N 页（试跑用）")
    args = ap.parse_args()

    CACHE.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    seen: dict[str, dict] = {}
    for n in range(1, min(args.limit, LAST_PAGE) + 1):
        url = FIRST if n == 1 else PAGE.format(n)
        html = fetch(url, CACHE / f"p{n:04d}.html")
        rows = parse(html, n)
        for r in rows:
            seen.setdefault(r["id"], r)
        print(f"第 {n:>3}/{LAST_PAGE} 页：{len(rows):>2} 条，累计 {len(seen)} 条", flush=True)
        if n < args.limit:
            time.sleep(0.12)

    items = sorted(seen.values(), key=lambda x: (x["date"], x["id"]), reverse=True)
    data = {
        "source": "https://patch.ali213.net/hanhua/",
        "scraped_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pages": min(args.limit, LAST_PAGE),
        "count": len(items),
        "items": items,
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n共 {len(items)} 条，已写 {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
