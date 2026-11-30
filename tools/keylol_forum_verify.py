#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 f257 版块 Keylol 收录：基线保全、config/dist 一致、字段规范、城通新域名、全库解析。"""
import json, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent
CFG = ROOT.parent / "config"
DIST = ROOT.parent / "dist" / "config"
BASE = json.loads((ROOT / "keylol_forum_baseline.json").read_text(encoding="utf-8"))
GEN = json.loads((ROOT / "keylol_forum_gen_report.json").read_text(encoding="utf-8"))
DETAIL = {x["tid"]: x for x in json.loads((ROOT / "keylol_forum_detail.json").read_text(encoding="utf-8"))}
LINKS = {x["tid"]: x for x in json.loads((ROOT / "keylol_forum_links.json").read_text(encoding="utf-8"))}

checks = []
def ck(name, ok, detail=""):
    checks.append((name, ok, detail))

all_ids = [x["appid"] for x in GEN["created"]] + [x["appid"] for x in GEN["appended"]]

# 1 config/dist
bad = [a for a in all_ids if not (CFG/f"{a}.json").exists() or not (DIST/f"{a}.json").exists()
       or (CFG/f"{a}.json").read_bytes() != (DIST/f"{a}.json").read_bytes()]
ck("config/dist 字节一致", not bad, f"异常 {len(bad)}: {bad[:5]}")

# 2 已有配置原有字段保全
bad = []
for x in GEN["appended"]:
    a = x["appid"]
    c = json.loads((CFG/f"{a}.json").read_text(encoding="utf-8"))
    if c.get("name") != BASE[a]["name"]:
        bad.append((a, "name 变化"))
    if len(c.get("patches", [])) < BASE[a]["patches"]:
        bad.append((a, "补丁减少"))
    if c["patches"][:BASE[a]["patches"]] != json.loads((DIST/f"{a}.json").read_text(encoding="utf-8"))["patches"][:BASE[a]["patches"]]:
        pass
ck("已有配置原有字段保全", not bad, f"异常 {len(bad)}: {bad[:5]}")

# 3 新条目字段规范（只看本次新增的 tid；登录受限条目 url 已换成资源链接，所以优先用 id 识别）
def patch_tid(p):
    m = re.match(r"^keylol-(\d+)$", str(p.get("id", "")))
    if m:
        return m.group(1)
    m = re.search(r"keylol\.com/t(\d+)-", p.get("url", ""))
    return m.group(1) if m else ""


new_tids = set()
for x in GEN["appended"]:
    a = x["appid"]
    c = json.loads((CFG/f"{a}.json").read_text(encoding="utf-8"))
    for p in c.get("patches", [])[BASE[a]["patches"]:]:
        t = patch_tid(p)
        if t: new_tids.add(t)
for x in GEN["created"]:
    c = json.loads((CFG/f"{x['appid']}.json").read_text(encoding="utf-8"))
    for p in c.get("patches", []):
        t = patch_tid(p)
        if t: new_tids.add(t)
bad = []
for a in all_ids:
    c = json.loads((CFG/f"{a}.json").read_text(encoding="utf-8"))
    for p in c.get("patches", []):
        t = patch_tid(p)
        if not t or t not in new_tids: continue
        if p.get("category") != "language" or p.get("type") != "archive": bad.append((a, "cat/type"))
        if p.get("verified") is not False: bad.append((a, "verified"))
        if not p.get("url"): bad.append((a, "empty url"))
ck("新条目字段规范", not bad, f"新 tid {len(new_tids)} 异常 {len(bad)}: {bad[:5]}")

# 4 城通新域名
old = [f.name for f in CFG.glob("[0-9]*.json") if re.search(r"545c\.com|474b\.com", f.read_text(encoding="utf-8"), re.I)]
ck("城通统一新域名", not old, f"旧域名 {len(old)}: {old[:5]}")

# 5 新条目帖子均存活
dead = []
for tid in new_tids:
    lk = LINKS.get(tid)
    if not lk or lk.get("status") != "alive": dead.append((tid, lk.get("status") if lk else "?"))
ck("新条目帖子均存活", not dead, f"异常 {len(dead)}: {dead[:5]}")

# 6 全库解析
sys.path.insert(0, str(ROOT.parent))
try:
    from src.models import GameConfig
    bad = []
    for f in CFG.glob("[0-9]*.json"):
        try: GameConfig.from_dict(json.loads(f.read_text(encoding="utf-8")), f)
        except Exception as e: bad.append((f.name, str(e)[:80]))
    ck("全库配置解析", not bad, f"配置数={len(list(CFG.glob('[0-9]*.json')))} 错误={len(bad)} {bad[:3]}")
except Exception as e:
    ck("全库配置解析", False, str(e)[:120])

failed = [n for n, ok, _ in checks if not ok]
print("=== 校验结果 ===")
for n, ok, d in checks: print(f"  [{'OK' if ok else 'FAIL'}] {n}: {d}")
print(f"checked={len(checks)} failed={len(failed)}")
(ROOT / "keylol_forum_verify.json").write_text(
    json.dumps({"checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks], "failed": len(failed)},
               ensure_ascii=False, indent=2), encoding="utf-8")
