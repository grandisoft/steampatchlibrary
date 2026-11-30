#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复核 f257 首页新帖写入结果。"""
import json, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent
PROJECT = ROOT.parent
CFG = PROJECT / "config"
DIST = PROJECT / "dist" / "config"
REPORT = json.loads((ROOT / "keylol_new_gen_report.json").read_text(encoding="utf-8"))
BASE = json.loads((ROOT / "keylol_new_baseline.json").read_text(encoding="utf-8"))
ROWS = {r["tid"]: r for r in json.loads((ROOT / "keylol_new_probe.json").read_text(encoding="utf-8"))}
APPIDS = set(BASE) | {x["appid"] for x in REPORT["created"]}

checks = []


def ck(name, ok, detail=""):
    checks.append({"name": name, "ok": bool(ok), "detail": detail})


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


# 1 config/dist 字节一致
bad = []
for a in sorted(APPIDS):
    f, d = CFG / f"{a}.json", DIST / f"{a}.json"
    if not f.exists() or not d.exists() or f.read_bytes() != d.read_bytes():
        bad.append(a)
ck("config/dist 字节一致", not bad, f"异常 {bad}")

# 2 已有配置基线保留
bad = []
for a, b in BASE.items():
    c = load(CFG / f"{a}.json")
    ids = [p.get("id") for p in c.get("patches", [])]
    if c.get("name") != b["name"] or c.get("installDir") != b["installDir"] or c.get("notes") != b["notes"]:
        bad.append((a, "meta"))
    if ids[:b["patch_count"]] != b["patch_ids"] or len(ids) != b["patch_count"] + 1:
        bad.append((a, "patches"))
ck("已有配置基线保留", not bad, f"异常 {bad}")

# 3 新条目字段规范
tids = {x["tid"] for x in REPORT["created"]} | {x["tid"] for x in REPORT["appended"]}
bad = []
found = []
for a in APPIDS:
    for p in load(CFG / f"{a}.json").get("patches", []):
        m = re.match(r"keylol-(\d+)$", str(p.get("id", "")))
        if not m or m.group(1) not in tids:
            continue
        found.append(m.group(1))
        for k, v in (("category", "language"), ("type", "archive"), ("verified", False),
                     ("enabled", True), ("stripRoot", True), ("backup", True), ("archiveFormat", "auto")):
            if p.get(k) != v:
                bad.append((m.group(1), k))
        if not p.get("name") or not p.get("url", "").startswith("https://keylol.com/t") or not p.get("description"):
            bad.append((m.group(1), "required"))
ck("新条目字段规范", not bad and len(found) == len(tids),
   f"tid {len(tids)} 命中 {len(found)} 异常 {bad[:6]}")

# 4 城通旧域名
bad = []
for a in APPIDS:
    s = (CFG / f"{a}.json").read_text(encoding="utf-8")
    if re.search(r"545c\.com|474b\.com", s, re.I):
        bad.append(a)
ck("城通旧域名为零", not bad, f"异常 {bad}")

# 5 新条目指向真实帖子且资源链接已写入说明
bad = []
for tid in sorted(tids):
    r = ROWS.get(tid, {})
    ok = False
    for a in APPIDS:
        for p in load(CFG / f"{a}.json").get("patches", []):
            if p.get("id") == f"keylol-{tid}":
                ok = (p.get("url") == r.get("url") and "帖内下载链接" in p.get("description", ""))
    if not ok:
        bad.append(tid)
ck("帖子与资源说明正确", not bad, f"异常 {bad}")

# 6 全库解析
sys.path.insert(0, str(PROJECT))
from src.models import GameConfig
bad = []
for f in CFG.glob("[0-9]*.json"):
    try:
        GameConfig.from_dict(load(f), f)
    except Exception as e:
        bad.append((f.name, str(e)[:80]))
        if len(bad) > 5:
            break
ck("全库配置可解析", not bad, f"异常 {bad[:5]}")

out = {"checks": checks, "failed": sum(1 for c in checks if not c["ok"]),
       "config_total": len(list(CFG.glob("[0-9]*.json"))),
       "new_patches": len(tids), "source_threads": REPORT["source_threads"]}
(ROOT / "keylol_new_verify.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
for c in checks:
    print(("PASS" if c["ok"] else "FAIL"), c["name"], c["detail"])
print("config_total", out["config_total"], "new_patches", out["new_patches"], "failed", out["failed"])
