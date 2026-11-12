#!/usr/bin/env python3
"""解析游侠汉化补丁对应的「资源地址」页，找出可直接下载的补丁包直链。

游侠详情页 https://patch.ali213.net/showpatch/<id>.html 的「点击查找资源地址」
是 JS 动态 iframe，实际内容来自第三方镜像：
    https://patch.ventacorius.com:4433/down/<id>.html
该页给出多条下载方式（迅雷网盘 / 夸克网盘 / BT / eD2K / 极速下载），
其中只有形如 https://patch1.ventacorius.com/<年>/<文件>.rar 的
HTTP 直链能被本程序自动下载。没有这类直链的条目按项目收录规则剔除
（网盘需登录 / 需专用客户端）。

用法：
    python tools/ali213_resolve.py --limit 20            # 试跑
    python tools/ali213_resolve.py                       # 全量
    python tools/ali213_resolve.py --start 1000 --end 2000
输出 build_cache/ali213/links.json（只含有直链的条目），页面缓存在
build_cache/ali213_res/（断点续传，重复跑不重复请求）。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "build_cache" / "ali213"
RAW = DATA / "raw.json"
OUT = DATA / "links.json"
CACHE = ROOT / "build_cache" / "ali213_res"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
RES = "https://patch.ventacorius.com:4433/down/{}.html"

DIRECT = re.compile(
    r'''["'](https?://patch\d*\.ventacorius\.com/\d{4}/[^"'\s<>]+\.(?:rar|zip|7z))["']''',
    re.I,
)
DOWN_NAME = re.compile(r'var\s+downname\s*=\s*"([^"]*)"')
ED2K = re.compile(r'ed2k://\|file\|([^|]+)\|(\d+)\|([0-9a-fA-F]{32})\|/')
_lock = threading.Lock()


def fetch(pid: str) -> str:
    dest = CACHE / f"{pid}.html"
    if dest.exists() and dest.stat().st_size > 3000:
        return dest.read_text(encoding="utf-8", errors="replace")
    url = RES.format(pid)
    for attempt in range(3):
        r = subprocess.run(
            ["curl", "-sS", "-L", "--max-time", "25", "-A", UA, url],
            capture_output=True, timeout=30,
        )
        if r.returncode == 0 and len(r.stdout) > 3000:
            text = r.stdout.decode("utf-8", "replace")
            dest.write_text(text, encoding="utf-8")
            return text
        time.sleep(0.5 * (attempt + 1))
    return ""


def parse(pid: str, html: str) -> dict | None:
    links = sorted(set(DIRECT.findall(html)))
    if not links:
        return None
    name = DOWN_NAME.search(html)
    ed = ED2K.search(html)
    return {
        "url": links[0],
        "alt_urls": links[1:],
        "res_name": name.group(1) if name else "",
        "ed2k_name": ed.group(1) if ed else "",
        "ed2k_size": int(ed.group(2)) if ed else 0,
        "ed2k_md5": ed.group(3).lower() if ed else "",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 条")
    ap.add_argument("--start", type=int, default=0, help="起始序号")
    ap.add_argument("--end", type=int, default=0, help="结束序号（不含）")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    CACHE.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    items = json.loads(RAW.read_text(encoding="utf-8"))["items"]
    end = args.end or (args.start + args.limit if args.limit else len(items))
    end = min(end, len(items))
    batch = items[args.start:end]
    print(f"待解析 {len(batch)} 条（{args.start}..{end}），并发 {args.workers}", flush=True)

    found: list[dict] = []
    done = 0

    def work(item: dict) -> dict | None:
        html = fetch(item["id"])
        return parse(item["id"], html) if html else None

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(work, it): it for it in batch}
        for fut in concurrent.futures.as_completed(futures):
            it = futures[fut]
            try:
                info = fut.result()
            except Exception as exc:  # noqa
                print(f"  ! {it['id']} {exc}", flush=True)
                info = None
            if info:
                found.append({**it, **info})
            with _lock:
                done += 1
                if done % 100 == 0:
                    print(f"  已处理 {done}/{len(batch)}，有直链 {len(found)}", flush=True)

    # 合并已有区间的结果（断点续跑时保留其它区间）
    merged = {x["id"]: x for x in found}
    if OUT.exists() and (args.start > 0 or end < len(items)):
        try:
            for x in json.loads(OUT.read_text(encoding="utf-8")).get("items", []):
                merged.setdefault(x["id"], x)
        except (OSError, ValueError):
            pass
    rows = sorted(merged.values(), key=lambda x: (x["date"], x["id"]), reverse=True)
    OUT.write_text(json.dumps({
        "source": "https://patch.ali213.net/hanhua/",
        "resolved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scanned": done,
        "count": len(rows),
        "items": rows,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n有直链 {len(rows)} 条，已写 {OUT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
