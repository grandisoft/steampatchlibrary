"""把 VNDB 上「带 Steam 外链的发行版」拉下来，建成 vn_id → Steam APPID 的映射。

moyu.moe 的条目只给 vndb_id / bangumi_id，没有 Steam 相关信息，
所以用 VNDB release 的 extlinks 反查 APPID —— 这是最可靠的一条映射链路。

用法：
    python tools/vndb_steam_map.py --proxy http://127.0.0.1:61080
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".workbuddy" / "_vndb_steam.json"
API = "https://api.vndb.org/kana/release"
_APPID = re.compile(r"store\.steampowered\.com/app/(\d+)")


def main() -> int:
    parser = argparse.ArgumentParser(description="建立 VNDB vn → Steam appid 映射")
    parser.add_argument("--proxy", default="http://127.0.0.1:61080")
    args = parser.parse_args()

    session = requests.Session()
    session.headers.update({"Content-Type": "application/json",
                            "User-Agent": "SteamPatchLibrary/vndb-map"})
    if args.proxy:
        session.proxies.update({"http": args.proxy, "https": args.proxy})
    else:
        session.trust_env = False

    mapping: dict[str, dict] = {}
    conflicts = 0
    page = 1
    total = 0
    retries = 0
    while True:
        body = {
            "filters": ["extlink", "=", "steam"],
            "fields": "id,title,vns{id},extlinks{url,name}",
            "results": 100,
            "page": page,
        }
        resp = session.post(API, data=json.dumps(body), timeout=(10, 60))
        if resp.status_code == 429:
            # VNDB 对「查询耗时」限流，等一会儿再打同一页
            retries += 1
            if retries > 8:
                print("连续被限流，先收工，已拉到的映射已保存", flush=True)
                break
            wait = 5 * retries
            print(f"第 {page} 页被限流，{wait}s 后重试（第 {retries} 次）", flush=True)
            time.sleep(wait)
            continue
        if resp.status_code != 200:
            raise SystemExit(f"VNDB 第 {page} 页失败：{resp.status_code} {resp.text[:200]}")
        retries = 0
        payload = resp.json()
        if page == 1:
            total = int(payload.get("count") or 0)
        for rel in payload.get("results") or []:
            url = ""
            for link in rel.get("extlinks") or []:
                if (link.get("name") or "").lower() == "steam":
                    url = link.get("url") or ""
                    break
            match = _APPID.search(url)
            if not match:
                continue
            appid = match.group(1)
            for vn in rel.get("vns") or []:
                vid = vn.get("id") or ""
                if not vid:
                    continue
                known = mapping.get(vid)
                if known and known["appid"] != appid:
                    conflicts += 1
                    continue
                mapping[vid] = {"appid": appid, "release": rel.get("title") or "",
                                "release_id": rel.get("id") or ""}
        print(f"第 {page} 页：累计 {len(mapping)} 个 VN 映射（共 {total} 个发行版待扫）", flush=True)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(mapping, ensure_ascii=False, indent=0), encoding="utf-8")
        if not payload.get("more"):
            break
        page += 1
        time.sleep(0.6)      # VNDB 严格限流，宁可慢点

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(mapping, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"完成：{len(mapping)} 个 VN → APPID，冲突跳过 {conflicts} 处 → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
