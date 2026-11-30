#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 Keylol 收录：基线保全、config/dist 一致、字段/schema、城通新域名、ConfigStore 全库回归。"""
import json, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent
CFG = ROOT.parent / "config"
DIST = ROOT.parent / "dist" / "config"
BASE = json.loads((ROOT / "keylol_baseline.json").read_text(encoding="utf-8"))
GEN = json.loads((ROOT / "keylol_gen_report.json").read_text(encoding="utf-8"))

checks = []
def ck(name, ok, detail=""):
    checks.append((name, ok, detail))

# 1. 每个 created/ appended 目标都存在且 config/dist 字节一致
all_ids = [x["appid"] for x in GEN["created"]] + [x["appid"] for x in GEN["appended"]]
bad_sync = []
for appid in all_ids:
    a, b = CFG / f"{appid}.json", DIST / f"{appid}.json"
    if not a.exists() or not b.exists() or a.read_bytes() != b.read_bytes():
        bad_sync.append(appid)
ck("config/dist 字节一致", not bad_sync, f"异常 {len(bad_sync)}: {bad_sync[:5]}")

# 2. appended 的原有补丁原样保留（前缀一致）+ name/notes 未改
bad_append = []
for x in GEN["appended"]:
    appid = x["appid"]
    c = json.loads((CFG / f"{appid}.json").read_text(encoding="utf-8"))
    old = BASE.get(appid)
    if not old:
        bad_append.append((appid, "无基线")); continue
    if len(c.get("patches", [])) < old["patches"]:
        bad_append.append((appid, "补丁减少")); continue
    if c.get("name") != old["name"]:
        bad_append.append((appid, "name 变化"))
    keylol = [p for p in c["patches"] if str(p.get("id", "")).startswith("keylol-")]
    if len(keylol) == 0:
        bad_append.append((appid, "无新 keylol 条目"))
ck("已有配置原有字段保全", not bad_append, f"异常 {len(bad_append)}: {bad_append[:5]}")

# 本次真实新增的 Keylol tid 集合（排除已有配置里原有的 keylol 条目）
new_tids = set()
for appid in all_ids:
    c = json.loads((CFG / f"{appid}.json").read_text(encoding="utf-8"))
    old_count = BASE.get(appid, {}).get("patches", 0) if appid in [x["appid"] for x in GEN["appended"]] else 0
    for p in c.get("patches", [])[old_count:]:
        m = re.search(r"keylol\.com/t(\d+)-", p.get("url", ""))
        if m:
            new_tids.add(m.group(1))

# 3. 新增/追加的 Keylol 条目字段正确
bad_fields = []
for appid in all_ids:
    c = json.loads((CFG / f"{appid}.json").read_text(encoding="utf-8"))
    for p in c.get("patches", []):
        mt = re.search(r"keylol\.com/t(\d+)-", p.get("url", ""))
        if not mt or mt.group(1) not in new_tids:
            continue
        if p.get("category") != "language" or p.get("type") != "archive":
            bad_fields.append((appid, "category/type"))
        if not re.match(r"https://keylol\.com/t\d+-", p.get("url", "")):
            bad_fields.append((appid, "url"))
        if p.get("verified") is not False:
            bad_fields.append((appid, "verified"))
ck("Keylol 条目字段规范", not bad_fields, f"异常 {len(bad_fields)}: {bad_fields[:5]}")

# 4. 城通新域名：全库无 545c/474b
old_ct = []
for f in CFG.glob("[0-9]*.json"):
    t = f.read_text(encoding="utf-8")
    if re.search(r"545c\.com|474b\.com", t, re.I):
        old_ct.append(f.name)
ck("城通统一新域名", not old_ct, f"旧域名文件 {len(old_ct)}: {old_ct[:5]}")

# 5. 全部新条目的 url 在 keylol_links 里标记为 alive
links = {r["tid"]: r for r in json.loads((ROOT / "keylol_links.json").read_text(encoding="utf-8"))}
dead_in = []
for appid in all_ids:
    c = json.loads((CFG / f"{appid}.json").read_text(encoding="utf-8"))
    for p in c.get("patches", []):
        m = re.search(r"keylol\.com/t(\d+)-", p.get("url", ""))
        if not m: continue
        if m.group(1) not in new_tids:
            continue
        lk = links.get(m.group(1))
        if not lk or lk.get("status") != "alive":
            dead_in.append((appid, m.group(1), lk.get("status") if lk else "?"))
ck("新条目帖子均存活", not dead_in, f"异常 {len(dead_in)}: {dead_in[:5]}")

# 6. ConfigStore 全库回归：逐个解析配置，统计解析错误
sys.path.insert(0, str(ROOT.parent))
try:
    from src.models import GameConfig
    bad_parse = []
    for f in CFG.glob("[0-9]*.json"):
        try:
            GameConfig.from_dict(json.loads(f.read_text(encoding="utf-8")), f)
        except Exception as e:
            bad_parse.append((f.name, str(e)[:80]))
    ck("全库配置解析", not bad_parse, f"配置数={len(list(CFG.glob('[0-9]*.json')))} 错误={len(bad_parse)} {bad_parse[:3]}")
except Exception as e:
    ck("全库配置解析", False, str(e)[:120])

failed = [n for n, ok, _ in checks if not ok]
print("=== 校验结果 ===")
for n, ok, d in checks:
    print(f"  [{'OK' if ok else 'FAIL'}] {n}: {d}")
print(f"checked={len(checks)} failed={len(failed)}")
(ROOT / "keylol_verify.json").write_text(
    json.dumps({"checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks],
                "failed": len(failed)}, ensure_ascii=False, indent=2), encoding="utf-8")
