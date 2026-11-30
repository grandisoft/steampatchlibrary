#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""幂等回滚：撤销 keylol_gen_configs.py 的写入，恢复生成前基线。可安全重复运行。"""
import json, pathlib

ROOT = pathlib.Path(__file__).resolve().parent
CFG = ROOT.parent / "config"
DIST = ROOT.parent / "dist" / "config"
g = json.loads((ROOT / "keylol_gen_report.json").read_text(encoding="utf-8"))
BASE = json.loads((ROOT / "keylol_baseline.json").read_text(encoding="utf-8"))

# 1) 删除本次新建的配置（含 dist）
n_del = 0
for x in g["created"]:
    for d in (CFG, DIST):
        f = d / (x["appid"] + ".json")
        if f.exists():
            f.unlink()
            n_del += 1
print("deleted created files:", n_del, flush=True)

# 2) 追加的配置：裁剪回基线补丁数（幂等：已相等的跳过）
n_cut = 0
for x in g["appended"]:
    appid = x["appid"]
    base_n = BASE[appid]["patches"]
    for d in (CFG, DIST):
        f = d / (appid + ".json")
        if not f.exists():
            continue
        c = json.loads(f.read_text(encoding="utf-8"))
        if len(c.get("patches", [])) == base_n:
            continue
        c["patches"] = c["patches"][:base_n]
        f.write_text(json.dumps(c, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        n_cut += 1
print("trimmed appended files:", n_cut, flush=True)

# 3) 校验：所有基线配置的补丁数一致
bad = []
for appid, v in BASE.items():
    f = CFG / (appid + ".json")
    if not f.exists():
        bad.append((appid, "missing"))
        continue
    n = len(json.loads(f.read_text(encoding="utf-8")).get("patches", []))
    if n != v["patches"]:
        bad.append((appid, v["patches"], n))
print("baseline mismatch:", len(bad), bad[:10], flush=True)
print("config total:", len(list(CFG.glob("*.json"))), flush=True)
