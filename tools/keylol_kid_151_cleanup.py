#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""移除 Killer is Dead 的 Keylol 1.5.1 旧条目（与官方 1.5.2 重复）。"""
import argparse
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent
PROJECT = ROOT.parent
CFG = PROJECT / "config"
DIST = PROJECT / "dist" / "config"
BACKUP = ROOT / "keylol_kid_151_cleanup_backup"
BASE = ROOT / "keylol_forum_baseline.json"
OUT = ROOT / "keylol_kid_151_cleanup_report.json"

APPID = "261110"
TID = "241477"


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    sys.path.insert(0, str(PROJECT))
    from src.models import GameConfig

    f = CFG / f"{APPID}.json"
    c = json.loads(f.read_text(encoding="utf-8"))
    g = GameConfig.from_dict(c, f)
    target_id = f"keylol-{TID}"
    target = next((p for p in c.get("patches", []) if str(p.get("id")) == target_id), None)
    if target is None:
        print("目标不存在，可能已移除")
        return

    official = [p for p in g.patches if p.cert_kind == "official"]
    row = {
        "appid": APPID,
        "game": g.display_name,
        "tid": TID,
        "action": "remove_old_151",
        "before": len(c.get("patches", [])),
        "after": len(c.get("patches", [])) - 1,
        "official_patches": [p.name for p in official],
        "removed_name": target.get("name", ""),
        "removed_version": target.get("version", ""),
        "removed_url": target.get("url", ""),
        "removed_description": target.get("description", ""),
    }
    print(json.dumps(row, ensure_ascii=False, indent=2))

    if args.apply:
        BACKUP.mkdir(parents=True, exist_ok=True)
        for d in (CFG, DIST):
            side = "config" if d == CFG else "dist"
            src = d / f"{APPID}.json"
            dest = BACKUP / f"{side}.json"
            if not dest.exists():
                shutil.copy2(src, dest)

        c["patches"] = [p for p in c.get("patches", [])
                        if str(p.get("id")) != target_id]
        out = json.dumps(c, ensure_ascii=False, indent=2) + "\n"
        for d in (CFG, DIST):
            (d / f"{APPID}.json").write_text(out, encoding="utf-8")

        # 用户明确要求移除旧 1.5.1，基线同步为移除后的条数
        base = json.loads(BASE.read_text(encoding="utf-8"))
        if APPID in base:
            base[APPID]["patches"] = len(c["patches"])
            write_json(BASE, base)

    write_json(OUT, {"dry_run": not args.apply, "rows": [row]})
    print("报告", OUT)
    if not args.apply:
        print("（dry-run，未写入；加 --apply 执行）")


if __name__ == "__main__":
    main()
