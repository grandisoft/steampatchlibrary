#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验「登录受限条目资源链接替换 / 无资源条目移除」的最终状态。"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent
PROJECT = ROOT.parent
CFG = PROJECT / "config"
DIST = PROJECT / "dist" / "config"
BACKUP = ROOT / "keylol_forum_login_cleanup_backup"
CLEAN = ROOT / "keylol_forum_login_cleanup_report.json"
OUT = ROOT / "keylol_forum_login_verify.json"

clean = json.loads(CLEAN.read_text(encoding="utf-8"))
replaced = {x["tid"]: x for x in clean["replaced"]}
removed = {x["tid"] for x in clean["removed"]}

# 当前配置里所有 keylol-<tid> 补丁
current = {}
for f in CFG.glob("[0-9]*.json"):
    c = json.loads(f.read_text(encoding="utf-8"))
    for p in c.get("patches", []):
        m = re.match(r"^keylol-(\d+)$", str(p.get("id", "")))
        if m:
            current.setdefault(m.group(1), []).append((f.stem, p))

checks = []
def ck(name, ok, detail=""):
    checks.append({"name": name, "ok": bool(ok), "detail": detail})

# 1 替换条目 URL / altUrls 正确
bad = []
for tid, x in replaced.items():
    hits = current.get(tid, [])
    if len(hits) != 1:
        bad.append((tid, f"命中 {len(hits)}"))
        continue
    _a, p = hits[0]
    if p.get("url") != x["url"]:
        bad.append((tid, "url 不符"))
    if list(p.get("altUrls", [])) != list(x["alt_urls"]):
        bad.append((tid, "altUrls 不符"))
ck("资源链接替换正确", not bad, f"替换 {len(replaced)} 异常 {len(bad)} {bad[:5]}")

# 2 被移除条目已不存在
still = [tid for tid in removed if tid in current]
ck("无资源条目已移除", not still, f"移除 {len(removed)} 残留 {len(still)} {still[:5]}")

# 3 受限条目不再指向 Keylol 登录墙
bad = []
for tid in set(replaced) | removed:
    for _a, p in current.get(tid, []):
        if "keylol.com/t" in str(p.get("url", "")):
            bad.append(tid)
ck("受限条目不再指向 Keylol", not bad, f"异常 {len(bad)} {bad[:5]}")

# 4 config/dist 全库字节一致
bad = []
for f in CFG.glob("[0-9]*.json"):
    d = DIST / f.name
    if not d.exists() or f.read_bytes() != d.read_bytes():
        bad.append(f.name)
ck("config/dist 全库字节一致", not bad, f"配置 {len(list(CFG.glob('[0-9]*.json')))} 异常 {len(bad)} {bad[:5]}")

# 5 受影响配置的原有补丁未被改动（按备份前 N 条比较）
bad = []
for d in BACKUP.glob("*"):
    appid = d.name
    bf = d / "config.json"
    cf = CFG / f"{appid}.json"
    if not bf.exists() or not cf.exists():
        continue
    b = json.loads(bf.read_text(encoding="utf-8"))
    c = json.loads(cf.read_text(encoding="utf-8"))
    # 备份里的非本次 tid 补丁必须原样保留
    old_ids = {str(p.get("id")) for p in b.get("patches", [])
               if not any(str(p.get("id")) == f"keylol-{t}" for t in set(replaced) | removed)}
    now_ids = {str(p.get("id")) for p in c.get("patches", [])}
    missing = old_ids - now_ids
    if missing:
        bad.append((appid, sorted(missing)[:3]))
ck("非目标补丁未被误改", not bad, f"异常 {len(bad)} {bad[:5]}")

# 6 全库模型解析
sys.path.insert(0, str(PROJECT))
try:
    from src.models import GameConfig
    bad = []
    for f in CFG.glob("[0-9]*.json"):
        try:
            GameConfig.from_dict(json.loads(f.read_text(encoding="utf-8")), f)
        except Exception as e:
            bad.append((f.name, str(e)[:80]))
    ck("全库配置解析", not bad, f"错误 {len(bad)} {bad[:3]}")
except Exception as e:
    ck("全库配置解析", False, str(e)[:120])

failed = [x for x in checks if not x["ok"]]
print("=== 登录受限清理复核 ===")
for x in checks:
    print(f"  [{'OK' if x['ok'] else 'FAIL'}] {x['name']}: {x['detail']}")
print(f"checked={len(checks)} failed={len(failed)}")

summary = {
    "checked": len(checks), "failed": len(failed), "checks": checks,
    "blocked_total": clean.get("blocked_total", 0),
    "replaced": len(replaced), "removed": len(removed),
    "deleted_configs": clean.get("deleted_configs", []),
    "config_total": len(list(CFG.glob("[0-9]*.json"))),
    "batch_patches_remaining": sum(
        len(v) for k, v in current.items()
        if k in set(json.loads((ROOT / "keylol_forum_added_tids.json").read_text(encoding="utf-8")))
    ),
}
OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("报告", OUT)
