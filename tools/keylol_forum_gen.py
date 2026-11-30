#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 f257 版块「有效且有真实 Steam APPID」的补丁写入配置。

口径（用户 2026-11-17 确认）：只加 754 个有真实 APPID 的，跳过 540 个无 APPID 的。
格式沿用现有 Keylol 条目：id=keylol-<tid> / type=archive / category=language / url=帖子页。
游戏名：已有配置用原名（不动）；新建用从标题提取的干净游戏名。
"""
import json, pathlib, re, datetime

ROOT = pathlib.Path(__file__).resolve().parent
CFG = ROOT.parent / "config"
DIST = ROOT.parent / "dist" / "config"
DETAIL = json.loads((ROOT / "keylol_forum_detail.json").read_text(encoding="utf-8"))
LINKS = {r["tid"]: r for r in json.loads((ROOT / "keylol_forum_links.json").read_text(encoding="utf-8"))}
BASE = json.loads((ROOT / "keylol_forum_baseline.json").read_text(encoding="utf-8"))

GLOBAL = {"4622110", "5164110"}

# 现有名
names = {a: v["name"] for a, v in BASE.items()}


def normalize_ctfile(s):
    return re.sub(r"(https?://)(?:[a-z0-9-]+\.)?(?:545c|474b)\.com",
                  r"\1url93.ctfile.com", s, flags=re.I)


def build_patch(x):
    tid = x["tid"]
    lk = LINKS.get(tid, {})
    game = x.get("game_name", "").strip() or x.get("title", "").strip()
    title = clean_title(x.get("title", ""))
    dls = [normalize_ctfile(u) for u in lk.get("downloads", [])][:3]
    dl_txt = ("帖内下载链接（手动下载）：\n" + "\n".join(f"  - {u}" for u in dls) + "\n") if dls else \
             "帖内下载链接可能需要登录 / 回复后可见，请以帖子内容为准。\n"
    desc = (f"来源：其乐 Keylol 华语汉化版块。\n"
            f"帖子：{x['url']}\n"
            f"{dl_txt}"
            f"无直链：点「复制链接并打开下载页」打开帖子，从帖内下载补丁包后点「选择文件并安装」；"
            f"实际下载与安装方式以帖子为准。第三方民间汉化，无厂商认证。")
    return {
        "id": f"keylol-{tid}",
        "name": f"{game[:50]} 汉化补丁"[:60],
        "category": "language",
        "type": "archive",
        "url": x["url"],
        "altUrls": [],
        "localFile": "",
        "version": "",
        "description": desc,
        "archiveFormat": "auto",
        "verified": False,
        "enabled": True,
        "stripRoot": True,
        "backup": True,
    }


def clean_title(t):
    t = re.sub(r"^\s*(【[^】]*】|\[[^\]]*\])\s*", "", t)
    return t.strip()


def main():
    # 只保留有真实 APPID（非全局 ID）的
    valid = [x for x in DETAIL if x.get("appid") and x["appid"] not in GLOBAL]
    print("valid with real appid", len(valid))
    groups = {}
    for x in valid:
        groups.setdefault(x["appid"], []).append(x)

    report = {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
              "source_threads": len(valid), "created": [], "appended": [], "skipped_no_appid": 540}

    for appid, items in groups.items():
        name = names.get(appid) or items[0].get("game_name", "").strip() or clean_title(items[0].get("title", ""))
        f = CFG / f"{appid}.json"
        if f.exists():
            c = json.loads(f.read_text(encoding="utf-8"))
            before = len(c.get("patches", []))
            have = {p.get("id") for p in c.get("patches", [])}
            added = 0
            for x in items:
                p = build_patch(x)
                if p["id"] in have:
                    continue
                c.setdefault("patches", []).append(p); added += 1
            if not added:
                continue
            out = json.dumps(c, ensure_ascii=False, indent=2) + "\n"
            f.write_text(out, encoding="utf-8"); (DIST / f.name).write_text(out, encoding="utf-8")
            report["appended"].append({"appid": appid, "before": before, "added": added})
        else:
            notes = ("来源：其乐 Keylol 华语汉化版块。\n"
                     "APPID 来自帖内 Steam 商店链接；游戏名取帖子标题（Steam 当前不可达，未二次核验）。\n"
                     "补丁为第三方民间汉化，无厂商认证。下载方式见各补丁条目说明。")
            c = {"appid": appid, "name": name[:120], "installDir": "", "notes": notes,
                 "patches": [build_patch(x) for x in items]}
            out = json.dumps(c, ensure_ascii=False, indent=2) + "\n"
            f.write_text(out, encoding="utf-8"); (DIST / f.name).write_text(out, encoding="utf-8")
            report["created"].append({"appid": appid, "name": name, "patches": len(items)})

    (ROOT / "keylol_forum_gen_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("created", len(report["created"]), "appended", len(report["appended"]),
          "patches", sum(x["patches"] for x in report["created"]) + sum(x["added"] for x in report["appended"]))


if __name__ == "__main__":
    main()
