"""批量 HEAD 探测 NekoNyan 官方 R18 补丁下载直链。

注意：cdn.nekonyansoft.com 走 Cloudflare，HEAD 返回 200 + 正确 MIME，
但**没有 Content-Length**（分块传输），且不支持 Range（会回完整文件）。
因此这里只判定 http_code / content_type，不记录体积，也不做 GET 抽样。

产物：tools/nekonyan_links.json
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
RAW = TOOLS / "nekonyan_raw.json"
OUT = TOOLS / "nekonyan_links.json"

BINARY_TYPES = (
    "application/zip", "application/x-7z-compressed", "application/octet-stream",
    "application/vnd.rar", "application/x-rar-compressed", "application/rar",
    "application/x-compressed",   # 部分 CDN 节点对 .7z 返回这个 MIME
    "binary/octet-stream",
)


def collect() -> list[dict]:
    data = json.loads(RAW.read_text(encoding="utf-8"))
    items = []
    for p in data["patches"]:
        items.append({
            "role": "primary", "appid": p["appid"],
            "source_name": p["source_name"], "url": p["resolved_url"],
            "portal_url": p["download"] if p["is_portal"] else "",
        })
        for u in p.get("incremental_urls", []):
            items.append({
                "role": "incremental", "appid": p["appid"],
                "source_name": p["source_name"], "url": u, "portal_url": "",
            })
    return items


def probe(item: dict) -> dict:
    cmd = ["curl", "-sS", "-I", "-L", "--noproxy", "*",
           "--max-time", "60", "--connect-timeout", "15", "--path-as-is",
           item["url"], "-w", "__RESULT__=%{http_code}|%{content_type}"]
    text = ""
    for _attempt in range(2):
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        m = re.search(r"__RESULT__=(\d+)\|([^|\n]*)", text)
        if m and m.group(1) == "200":
            break
    m = re.search(r"__RESULT__=(\d+)\|([^|\n]*)", text)
    if m:
        code, ctype = m.group(1), m.group(2).strip()
    else:
        codes = [l for l in text.splitlines()
                 if re.match(r"HTTP/\d", l) and "connection established" not in l.lower()]
        code = codes[-1].split()[1] if codes else "000"
        ctype = ""
    is_binary = any(t in ctype.lower() for t in BINARY_TYPES)
    result = {**item, "http_code": code, "content_type": ctype,
              "ok": code == "200" and (is_binary or not ctype)}
    print(f"  [{code}] {ctype:<34} {item['url'].split('/')[-1]}", flush=True)
    return result


def main() -> None:
    failed_only = "--failed-only" in sys.argv
    prior: dict[str, dict] = {}
    if OUT.is_file():
        try:
            prior = {r["url"]: r for r in json.loads(
                OUT.read_text(encoding="utf-8")).get("results", [])}
        except Exception:
            prior = {}

    items = collect()
    if failed_only:
        items = [i for i in items if not prior.get(i["url"], {}).get("ok")]
    print(f"待探测直链：{len(items)} 条"
          f"{'（仅复测失败项）' if failed_only else ''}", flush=True)
    with ThreadPoolExecutor(max_workers=1 if failed_only else 3) as pool:
        fresh = list(pool.map(probe, items))

    merged = dict(prior)
    for r in fresh:
        old = merged.get(r["url"])
        if r["ok"]:
            merged[r["url"]] = r
        elif old and old.get("ok"):
            old["recheck_note"] = "本轮复测超时，沿用此前实测 200 的结果"
            merged[r["url"]] = old
        else:
            merged[r["url"]] = r
    results = [merged[i["url"]] for i in collect() if i["url"] in merged]
    ok = sum(1 for r in results if r["ok"])
    payload = {
        "total": len(results), "ok": ok,
        "failed": [r for r in results if not r["ok"]],
        "note": "cdn.nekonyansoft.com 为 Cloudflare 分块传输，HEAD 无 Content-Length；"
                "仅按 200 + 二进制 MIME 判定，不记录体积。",
        "results": results,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n合并结果：{ok}/{len(results)} 可用；已写出 {OUT.relative_to(ROOT)}", flush=True)
    for r in payload["failed"]:
        print(f"  仍失败 {r['http_code']} {r['url']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
