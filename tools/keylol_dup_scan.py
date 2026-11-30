#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描本批 Keylol 条目与同配置内既有条目的疑似重复。"""
import difflib
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent
CFG = ROOT.parent / "config"
ADDED = set(json.loads((ROOT / "keylol_forum_added_tids.json").read_text(encoding="utf-8")))
GEN = json.loads((ROOT / "keylol_forum_gen_report.json").read_text(encoding="utf-8"))

PUNCT = re.compile(r"[\s\-_—–·:：,，.。!！?？()（）\[\]【】《》<>\"'“”‘’/\\|]+")
NOISE = re.compile(r"(汉化补丁|汉化包|汉化|中文补丁|简体中文|繁体中文|语言包|补丁|mod|MOD)")


def norm(s):
    s = str(s or "").lower()
    s = PUNCT.sub("", s)
    s = NOISE.sub("", s)
    return s


def host(u):
    m = re.match(r"https?://([^/?#]+)", str(u or ""), re.I)
    return m.group(1).lower() if m else ""


rows = []
for f in CFG.glob("[0-9]*.json"):
    c = json.loads(f.read_text(encoding="utf-8"))
    patches = c.get("patches", [])
    for i, p in enumerate(patches):
        m = re.match(r"^keylol-(\d+)$", str(p.get("id", "")))
        if not m or m.group(1) not in ADDED:
            continue
        for j, q in enumerate(patches):
            if i == j:
                continue
            if re.match(r"^keylol-", str(q.get("id", ""))):
                continue
            a, b = norm(p.get("name")), norm(q.get("name"))
            if not a or not b:
                continue
            ratio = difflib.SequenceMatcher(None, a, b).ratio()
            if a == b or ratio >= 0.72:
                rows.append({
                    "appid": f.stem,
                    "game": c.get("name", ""),
                    "keylol_id": p.get("id"),
                    "keylol_name": p.get("name"),
                    "keylol_url": p.get("url"),
                    "other_id": q.get("id"),
                    "other_name": q.get("name"),
                    "other_url": q.get("url"),
                    "other_host": host(q.get("url")),
                    "ratio": round(ratio, 3),
                    "exact": a == b,
                })

rows.sort(key=lambda x: (-x["ratio"], x["appid"]))
print("candidates", len(rows), "appids", len({x["appid"] for x in rows}))
for x in rows[:80]:
    print(f"{x['appid']:>8} {x['ratio']:.2f} {'EXACT' if x['exact'] else '     '} "
          f"{x['keylol_id']} {x['keylol_name'][:38]} || {x['other_id']} {x['other_name'][:38]} [{x['other_host']}]")

(ROOT / "keylol_dup_scan.json").write_text(
    json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
