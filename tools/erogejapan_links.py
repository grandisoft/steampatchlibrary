"""批量探测 Eroge Japan 官网 R18 补丁 ZIP 直链（HEAD）。

只探测 erogejapan.com/r18patch/ 下的真实 ZIP 直链；
MEGA / MediaFire / 百度网盘 / 腾讯微云 是分享页，不做 HTTP 下载，跳过。
产物：tools/erogejapan_links.json
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
RAW = TOOLS / "erogejapan_raw.json"
OUT = TOOLS / "erogejapan_links.json"

# 语言分组 -> 补丁名后缀
LANG_LABEL = {
    "English": "EN",
    "日本語": "JP",
    "简体中文": "SC",
    "繁體中文": "TC",
    "PC": "PC",
    "Mac": "MAC",
}


def collect() -> list[dict]:
    data = json.loads(RAW.read_text(encoding="utf-8"))
    out = []
    for g in data["games"]:
        for group, mirrors in g["files"].items():
            for m in mirrors:
                u = m["url"]
                if "erogejapan.com/r18patch/" not in u:
                    continue
                out.append({
                    "slug": g["slug"],
                    "appid": g["appid"],
                    "group": group,
                    "lang": LANG_LABEL.get(group, ""),
                    "version": g["version"] or g["card_version"],
                    "url": u,
                })
    return out


def probe(item: dict) -> dict:
    url = item["url"]
    cmd = [
        "curl", "-sS", "-I", "-L", "--noproxy", "*",
        "--max-time", "60", "--connect-timeout", "15",
        "--path-as-is", url,
        "-w", "__RESULT__=%{http_code}|%{content_type}|%{size_download}",
    ]
    for attempt in range(2):
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        m = re.search(r"__RESULT__=(\d+)\|([^|\n]*)\|(\d+)", text)
        if m:
            code, ctype, size = m.group(1), m.group(2), m.group(3)
        else:
            # 从状态行兜底（忽略代理的 Connection Established）
            codes = [l for l in text.splitlines()
                     if re.match(r"HTTP/\d", l) and "connection established" not in l.lower()]
            code = codes[-1].split()[1] if codes else "000"
            ctype, size = "", "0"
        lengths = re.findall(r"(?im)^content-length:\s*(\d+)", text.replace("\r", ""))
        length = int(lengths[-1]) if lengths else 0
        if code == "200":
            break
    result = {**item, "http_code": code, "content_type": ctype,
              "size_download": size, "content_length": length,
              "ok": code == "200"}
    print(f"  [{code}] {ctype:<28} {urlparse(url).path.split('/')[-1]}", flush=True)
    return result


def main() -> None:
    # --failed-only：只复测上一轮因网络瞬时超时失败的条目，并与历史结果合并。
    # erogejapan.com 对 HEAD 偶发超时，属网络波动而非链接失效，不能因此丢掉已验证结果。
    failed_only = "--failed-only" in sys.argv
    prior: dict[str, dict] = {}
    if OUT.is_file():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
            prior = {r["url"]: r for r in old.get("results", [])}
        except Exception:
            prior = {}

    items = collect()
    if failed_only:
        items = [i for i in items if not prior.get(i["url"], {}).get("ok")]
    print(f"待探测官网 ZIP 直链：{len(items)} 条"
          f"{'（仅复测失败项）' if failed_only else ''}", flush=True)

    with ThreadPoolExecutor(max_workers=1 if failed_only else 3) as pool:
        fresh = list(pool.map(probe, items))

    merged = dict(prior)
    for r in fresh:
        old = merged.get(r["url"])
        if r["ok"]:
            if old and old.get("content_length") and not r.get("content_length"):
                r["content_length"] = old["content_length"]
            merged[r["url"]] = r
        elif old and old.get("ok"):
            # 本轮超时，但此前已实测 200：保留已验证结果，记录一次复测波动
            old["recheck_note"] = "本轮复测超时，沿用此前实测 200 的结果"
            merged[r["url"]] = old
        else:
            merged[r["url"]] = r

    # 保证顺序与 collect() 一致
    results = [merged[i["url"]] for i in collect() if i["url"] in merged]
    ok = sum(1 for r in results if r["ok"])
    payload = {
        "total": len(results),
        "ok": ok,
        "failed": [r for r in results if not r["ok"]],
        "results": results,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n合并结果：{ok}/{len(results)} 返回 200；已写出 {OUT.relative_to(ROOT)}", flush=True)
    for r in payload["failed"]:
        print(f"  仍失败 {r['http_code']} {r['url']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
