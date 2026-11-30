#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 f257 首页新帖（14 条有效）写入配置：新建 12 份 + 追加 2 条。

口径：只收录未收录 tid、匿名可访问、有真实 Steam APPID、有可达资源链接的补丁。
资源链接写入 description；url 保留 Keylol 帖子（匿名可访问）。
"""
import json, pathlib, re, urllib.parse, datetime, shutil, sys

ROOT = pathlib.Path(__file__).resolve().parent
PROJECT = ROOT.parent
CFG = PROJECT / "config"
DIST = PROJECT / "dist" / "config"
ROWS = json.loads((ROOT / "keylol_new_probe.json").read_text(encoding="utf-8"))
CHECK = {r["url"]: r for r in json.loads((ROOT / "keylol_new_dlcheck.json").read_text(encoding="utf-8"))}
BASE = ROOT / "keylol_new_baseline.json"
REPORT = ROOT / "keylol_new_gen_report.json"

# APPID -> (干净游戏名, 补丁显示名前缀)
NAMES = {
    "1056793": ("新冰城传奇", "The Bard's Tale"),
    "1056763": ("灵武战记", "灵武战记"),
    "1056759": ("低调俱乐部的背叛", "低调俱乐部的背叛"),
    "1056718": ("女王之愿2：折磨者", "女王之愿2：折磨者"),
    "1056700": ("From Glory To Goo", "From Glory To Goo"),
    "1056683": ("Sucker for Love: Crush Landing", "Sucker for Love: Crush Landing"),
    "1056682": ("Date Everything!", "Date Everything!"),
    "1056681": ("Am I Nima", "Am I Nima"),
    "1056678": ("女王之愿：征服者", "女王之愿：征服者"),
    "1056660": ("Nelly Cootalot: The Fowl Fleet", "Nelly Cootalot: The Fowl Fleet"),
    "1056658": ("Vertical Drop Heroes HD", "Vertical Drop Heroes HD"),
    "1056614": ("狮子之歌", "狮子之歌"),
    "1056418": ("新超级幸运狐", "新超级幸运狐"),
    "1056149": ("Slain: Back from Hell", "Slain: Back from Hell"),
}
OLD_CTFILE = re.compile(r"(https?://)(?:[a-z0-9-]+\.)?(?:545c|474b)\.com", re.I)


def normalize(u):
    u = urllib.parse.unquote(u)
    if u.startswith("https://steamcommunity.com/linkfilter/?u="):
        u = urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("u", [u])[0]
    if OLD_CTFILE.search(u):
        u = OLD_CTFILE.sub(r"\1url93.ctfile.com", u)
    return u


def links_for(r):
    out = []
    for u in r.get("downloads", []):
        n = normalize(u)
        if "/issues" in n:
            continue
        chk = CHECK.get(n, {})
        if not chk.get("ok", True):
            continue
        if n not in out:
            out.append(n)
    # 优先 Release / 直链包，其次网盘页，最后仓库首页
    out.sort(key=lambda u: (0 if re.search(r"/releases|/download/|\.(?:zip|7z|rar)(?:\?|$)", u, re.I)
                            else (2 if re.search(r"github\.com/[^/]+/[^/]+/?$", u, re.I) else 1)))
    return out[:4]


def build_patch(r):
    tid = r["tid"]
    game, patch_name = NAMES[tid]
    dls = links_for(r)
    dl_txt = ("帖内下载链接（手动下载）：\n" + "\n".join(f"  - {u}" for u in dls) + "\n") if dls else \
             "帖内下载链接可能需要登录 / 回复后可见，请以帖子内容为准。\n"
    return {
        "id": f"keylol-{tid}",
        "name": f"{patch_name[:50]} 汉化补丁"[:60],
        "category": "language",
        "type": "archive",
        "url": r["url"],
        "altUrls": [],
        "localFile": "",
        "version": "",
        "description": (f"来源：其乐 Keylol 华语汉化版块。\n"
                        f"帖子：{r['url']}\n{dl_txt}"
                        f"无直链：点「复制链接并打开下载页」打开帖子，从帖内下载补丁包后点「选择文件并安装」；"
                        f"实际下载与安装方式以帖子为准。第三方民间汉化，无厂商认证。"),
        "archiveFormat": "auto",
        "verified": False,
        "enabled": True,
        "stripRoot": True,
        "backup": True,
    }


def snapshot(appids):
    snap = {}
    for a in appids:
        f = CFG / f"{a}.json"
        if not f.exists():
            continue
        c = json.loads(f.read_text(encoding="utf-8"))
        snap[a] = {
            "name": c.get("name", ""), "installDir": c.get("installDir", ""),
            "notes": c.get("notes", ""), "patch_ids": [p.get("id") for p in c.get("patches", [])],
            "patch_count": len(c.get("patches", [])),
        }
    return snap


def main():
    apply = "--apply" in sys.argv
    valid = [r for r in ROWS if r.get("status") == "alive" and r.get("appid")
             and r.get("downloads") and r["tid"] in NAMES]
    print("valid", len(valid), flush=True)
    groups = {}
    for r in valid:
        groups.setdefault(r["appid"], []).append(r)
    snap = snapshot(groups)
    if not BASE.exists() or "--refresh-baseline" in sys.argv:
        BASE.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    report = {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
              "dry_run": not apply, "source_threads": len(valid),
              "created": [], "appended": [], "skipped": []}
    for a, items in groups.items():
        p = build_patch(items[0])
        game = NAMES[items[0]["tid"]][0]
        f = CFG / f"{a}.json"
        d = DIST / f"{a}.json"
        if f.exists():
            c = json.loads(f.read_text(encoding="utf-8"))
            have = {x.get("id") for x in c.get("patches", [])}
            if p["id"] in have:
                report["skipped"].append({"appid": a, "tid": items[0]["tid"], "reason": "already present"})
                continue
            before = len(c.get("patches", []))
            c.setdefault("patches", []).append(p)
            report["appended"].append({"appid": a, "tid": items[0]["tid"], "before": before, "after": before + 1})
        else:
            c = {"appid": a, "name": game[:120], "installDir": "",
                 "notes": ("来源：其乐 Keylol 华语汉化版块。\n"
                           "APPID 来自帖内 Steam 商店链接；游戏名取帖子标题（Steam 当前不可达，未二次核验）。\n"
                           "补丁为第三方民间汉化，无厂商认证。下载方式见各补丁条目说明。"),
                 "patches": [p]}
            report["created"].append({"appid": a, "name": game, "tid": items[0]["tid"],
                                      "links": links_for(items[0])})
        out = json.dumps(c, ensure_ascii=False, indent=2) + "\n"
        if apply:
            f.write_text(out, encoding="utf-8")
            d.write_text(out, encoding="utf-8")
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("created", len(report["created"]), "appended", len(report["appended"]),
          "skipped", len(report["skipped"]), "dry_run", report["dry_run"], flush=True)
    for x in report["created"]:
        print("NEW", x["appid"], x["name"], flush=True)
    for x in report["appended"]:
        print("ADD", x["appid"], x["tid"], flush=True)


if __name__ == "__main__":
    main()
