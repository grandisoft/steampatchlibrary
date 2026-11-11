"""从 shiravune.com 抓「游戏标题 → Steam APPID」映射（一次性脚本，用完即删）。

官网每个游戏详情页都带 <title>Xxx | Shiravune</title> 与 Steam 商店链接，
比商店搜索接口可靠（当前 Steam 接口时断时续）。
"""
from __future__ import annotations

import html
import io
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".workbuddy" / "_sv_map.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def get(url: str, tries: int = 3) -> str:
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001
            time.sleep(1 + i)
    return ""


def main() -> int:
    home = ROOT / "sv_home.html"
    src = io.open(home, encoding="utf-8", errors="ignore").read() if home.exists() else get("https://shiravune.com/")
    ids = sorted(set(re.findall(r"shiravune\.com/archives/(\d+)", src)))
    print(f"游戏页 {len(ids)} 个", flush=True)

    def one(aid: str):
        page = get(f"https://shiravune.com/archives/{aid}")
        if not page:
            return None
        m = re.search(r"<title>(.*?)\s*\|\s*Shiravune</title>", page, re.S)
        title = html.unescape(m.group(1)).strip() if m else ""
        apps = re.findall(r"store\.steampowered\.com/app/(\d+)", page)
        return {"title": title, "appids": sorted(set(apps)), "url": f"https://shiravune.com/archives/{aid}"}

    out = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for res in pool.map(one, ids):
            if res and res["title"]:
                out[res["title"]] = res
    io.open(OUT, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False, indent=1))
    multi = {k: v for k, v in out.items() if len(v["appids"]) != 1}
    print(f"抓到 {len(out)} 条，其中 AppID 非唯一 {len(multi)} 条", flush=True)
    for k, v in list(multi.items())[:10]:
        print("  ", k, v["appids"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
