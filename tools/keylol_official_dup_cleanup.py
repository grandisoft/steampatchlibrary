#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""移除左栏置顶的 4 个官方汉化游戏里、由 Keylol 导入造成的重复条目。

目标（APPID -> 本次新增的 Keylol tid）：
  1414250 CORPSE FACTORY                -> 1053996
  261110  Killer is Dead                -> 113108
  626600  Lost Dimension                -> 1054869
  322630  Mind Zero                     -> 1054931
只删这 4 条本次追加的 Keylol 补丁，保留官方补丁和导入前已有的条目。
"""
import argparse
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent
PROJECT = ROOT.parent
CFG = PROJECT / "config"
DIST = PROJECT / "dist" / "config"
BACKUP = ROOT / "keylol_official_dup_cleanup_backup"
GEN = ROOT / "keylol_forum_gen_report.json"
ADDED = ROOT / "keylol_forum_added_tids.json"
OUT = ROOT / "keylol_official_dup_cleanup_report.json"

TARGETS = {
    "1414250": "1053996",
    "261110": "113108",
    "626600": "1054869",
    "322630": "1054931",
}


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    sys.path.insert(0, str(PROJECT))
    from src.models import GameConfig

    rows = []
    configs = {}
    for appid, tid in TARGETS.items():
        f = CFG / f"{appid}.json"
        c = json.loads(f.read_text(encoding="utf-8"))
        g = GameConfig.from_dict(c, f)
        target_id = f"keylol-{tid}"
        target = next((p for p in c.get("patches", []) if str(p.get("id")) == target_id), None)
        official = [p for p in g.patches if p.cert_kind == "official"]
        if target is None:
            rows.append({"appid": appid, "game": g.display_name, "tid": tid,
                         "action": "not_found", "before": len(c.get("patches", []))})
            continue
        rows.append({
            "appid": appid,
            "game": g.display_name,
            "tid": tid,
            "action": "remove",
            "before": len(c.get("patches", [])),
            "after": len(c.get("patches", [])) - 1,
            "official_patches": [p.name for p in official],
            "removed_name": target.get("name", ""),
            "removed_url": target.get("url", ""),
        })
        if args.apply:
            configs[appid] = c

    if args.apply:
        for appid, c in configs.items():
            tid = TARGETS[appid]
            c["patches"] = [p for p in c.get("patches", [])
                            if str(p.get("id")) != f"keylol-{tid}"]
            out = json.dumps(c, ensure_ascii=False, indent=2) + "\n"
            for d in (CFG, DIST):
                f = d / f"{appid}.json"
                dest_dir = BACKUP / appid
                dest_dir.mkdir(parents=True, exist_ok=True)
                side = "config" if d == CFG else "dist"
                if not (dest_dir / f"{side}.json").exists():
                    shutil.copy2(f, dest_dir / f"{side}.json")
                f.write_text(out, encoding="utf-8")

        # gen report：这 4 条追加项回到基线，直接从 appended 移除
        gen = json.loads(GEN.read_text(encoding="utf-8"))
        gen["appended"] = [x for x in gen["appended"]
                           if not (x["appid"] in TARGETS and x.get("added", 0) <= 1)]
        gen["official_dup_cleanup"] = {
            "removed": len(rows), "targets": TARGETS,
        }
        write_json(GEN, gen)

        # 本批 tid 清单同步去掉这 4 个
        tids = json.loads(ADDED.read_text(encoding="utf-8"))
        drop = set(TARGETS.values())
        write_json(ADDED, [t for t in tids if str(t) not in drop])

    report = {"dry_run": not args.apply, "targets": TARGETS, "rows": rows}
    write_json(OUT, report)
    print("=== 官方汉化重复清理 ===")
    for x in rows:
        print(f"  {x['appid']:>8} {x['game'][:36]:36} {x['action']:9} "
              f"{x.get('before', '')} -> {x.get('after', '')}  {x.get('removed_name', '')}")
    print("报告", OUT)
    if not args.apply:
        print("（dry-run，未写入；加 --apply 执行）")


if __name__ == "__main__":
    main()
