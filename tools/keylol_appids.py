#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 Keylol 汇总帖里的 Steam APPID 是否有效，取中文名。结果 -> keylol_appids.json"""
import json, pathlib, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "keylol_appids.json"
UA = "Mozilla/5.0"

entries = json.loads((ROOT / "keylol_raw.json").read_text(encoding="utf-8"))["entries_data"]
appids = sorted({e["appid"] for e in entries if e["appid"]}, key=int)


def probe(appid):
    url = f"https://store.steampowered.com/api/appdetails?appids={appid}&l=schinese"
    for a in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            d = json.loads(op.open(req, timeout=25).read().decode("utf-8", "replace"))
            e = d.get(appid, {})
            ok = bool(e.get("success"))
            data = e.get("data", {}) or {}
            return {"appid": appid, "valid": ok, "zh": data.get("name", ""),
                    "type": data.get("type", "")}
        except Exception as ex:
            if a == 2:
                return {"appid": appid, "valid": False, "zh": "", "error": str(ex)[:80]}
            time.sleep(1.0 * (a + 1))


def main():
    results = {}
    if OUT.exists():
        results = {r["appid"]: r for r in json.loads(OUT.read_text(encoding="utf-8"))}
    todo = [a for a in appids if a not in results]
    print(f"total={len(appids)} todo={len(todo)} already={len(results)}", flush=True)
    done = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(probe, a): a for a in todo}
        for f in as_completed(futs):
            r = f.result(); results[r["appid"]] = r; done += 1
            if done % 60 == 0:
                OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  {done}/{len(todo)}", flush=True)
    OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    print("valid", sum(r.get("valid") for r in results.values()),
          "invalid", sum(not r.get("valid") for r in results.values()))


if __name__ == "__main__":
    main()
