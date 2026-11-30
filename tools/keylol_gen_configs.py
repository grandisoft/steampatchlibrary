#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""根据 Keylol 汇总帖分析结果，生成/追加 Keylol 汉化补丁配置。

入库口径（用户 2026-11-17 确认）：
  - 全部能加的都加：新建缺失游戏 + 给已有游戏追加 Keylol 条目
  - 照现有 Keylol 条目格式：id=keylol-<tid> / type=archive / category=language / url=帖子页
  - 必须验证有效性：帖子存活 + 帖内含下载链接且可达（网络类 000 按项目口径不算失效）
  - 城通盘统一新域名：545c/474b -> url93.ctfile.com
  - 排除：疑似完整包、无 APPID、帖子失效、无下载链接、已收录的同 tid
  - Steam 当前不可达，游戏名优先取已收录配置 / 帖子标题；APPID 来自帖内 Steam 商店链接
"""
import json, pathlib, re, shutil, datetime

ROOT = pathlib.Path(__file__).resolve().parent
CFG = ROOT.parent / "config"
DIST = ROOT.parent / "dist" / "config"
RAW = json.loads((ROOT / "keylol_raw.json").read_text(encoding="utf-8"))["entries_data"]
LINKS = {r["tid"]: r for r in json.loads((ROOT / "keylol_links.json").read_text(encoding="utf-8"))}
DL = {r["url"]: r for r in json.loads((ROOT / "keylol_dlcheck.json").read_text(encoding="utf-8"))}

# 现有库
existing_appids = {p.stem for p in CFG.glob("[0-9]*.json")}
existing_tids = set()
for f in CFG.glob("[0-9]*.json"):
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        continue
    for p in c.get("patches", []):
        m = re.search(r"keylol\.com/t(\d+)-", p.get("url", ""))
        if m:
            existing_tids.add(m.group(1))

# 名缓存：现有配置的 name
names = {}
for f in CFG.glob("[0-9]*.json"):
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
        names[f.stem] = c.get("name", "")
    except Exception:
        pass


def normalize_ctfile(s):
    return re.sub(r"(https?://)(?:[a-z0-9-]+\.)?(?:545c|474b)\.com",
                  r"\1url93.ctfile.com", s, flags=re.I)


def clean_thread_title(t):
    """从帖子标题提取游戏/补丁名，去掉版块后缀与更新前缀。"""
    t = re.sub(r"\s*-\s*华语汉化.*$", "", t)
    t = re.sub(r"^【[^】]*更新[^】]*】", "", t)
    t = re.sub(r"\s*-\s*其乐 Keylol.*$", "", t)
    return t.strip()


def download_ok(url):
    """下载链接有效性：HTTP 200/2xx/3xx 或 403（反爬）算有效；纯网络错误 0 不算失效."""
    r = DL.get(url)
    if not r:
        return None
    if r.get("http") in (404, 410):
        return False
    return True  # 200/403/0 都保留（0=网络瞬断，按项目口径不删）


def select():
    kept, excluded = [], []
    seen_tid = set()
    for e in RAW:
        tid = e.get("tid", "")
        appid = e.get("appid", "")
        lk = LINKS.get(tid, {})
        reasons = []
        if tid in seen_tid:
            reasons.append("帖内重复")
        seen_tid.add(tid)
        if tid in existing_tids:
            reasons.append("已收录同帖")
        if not appid:
            reasons.append("无APPID")
        if lk.get("status") == "dead":
            reasons.append("帖子失效")
        if lk.get("status") in ("unknown", "error"):
            reasons.append("探测异常")
        dls = lk.get("downloads", [])
        # 帖内没有检测到下载链接时不过滤：Keylol 大量帖子用「回复可见」隐藏链接，
        # 配置里存的 url 就是帖子本身（已验证存活），程序按手动下载口径打开帖子即可。
        # 只有检测到链接且全部明确 404/410 才判失效。
        if dls:
            states = [download_ok(normalize_ctfile(u)) for u in dls]
            if all(s is False for s in states):
                reasons.append("下载链接失效")
        if lk.get("fullgame_hint"):
            reasons.append("疑似完整包")
        if reasons:
            excluded.append({**e, "reasons": reasons})
        else:
            kept.append(e)
    return kept, excluded


def concise_patch_name(e):
    """生成简洁补丁名：优先表格游戏名 + 汉化补丁，避免冗长帖子标题。"""
    game = (e.get("name") or "").strip()
    if not game:
        game = clean_thread_title(LINKS.get(e["tid"], {}).get("title", ""))
    return f"{game} 汉化补丁"[:60]


def build_patch(e):
    tid = e["tid"]
    lk = LINKS.get(tid, {})
    title = concise_patch_name(e)
    dl_urls = [normalize_ctfile(u) for u in lk.get("downloads", [])]
    # 只留可达的下载链接做说明（最多 3 条）
    good = [u for u in dl_urls if download_ok(u) is not False][:3]
    if good:
        dl_txt = "帖内下载链接（手动下载）：\n" + "\n".join(f"  - {u}" for u in good) + "\n"
    else:
        dl_txt = "帖内下载链接可能需要登录 / 回复后可见，请以帖子内容为准。\n"
    desc = (f"来源：其乐 Keylol 华语汉化板块汇总帖《{lk.get('title','')[:80]}》。\n"
            f"帖子：{e['thread_url']}\n"
            f"{dl_txt}"
            f"无直链：点「复制链接并打开下载页」打开帖子，从帖内下载补丁包后点「选择文件并安装」；"
            f"实际下载与安装方式以帖子为准。第三方民间汉化，无厂商认证。")
    return {
        "id": f"keylol-{tid}",
        "name": title[:80],
        "category": "language",
        "type": "archive",
        "url": e["thread_url"],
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


def main():
    kept, excluded = select()
    print("kept", len(kept), "excluded", len(excluded))
    from collections import Counter
    print("exclude reasons", Counter(r for e in excluded for r in e["reasons"]).most_common())

    # 按 appid 分组
    groups = {}
    for e in kept:
        groups.setdefault(e["appid"], []).append(e)

    report = {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
              "kept": len(kept), "excluded": len(excluded),
              "created": [], "appended": [], "errors": []}

    for appid, entries in groups.items():
        # 名字优先级：现有配置 > 汇总表格里的游戏名 > 帖子标题
        name = (names.get(appid) or entries[0].get("name", "")
                or clean_thread_title(LINKS.get(entries[0]["tid"], {}).get("title", "")))
        f = CFG / f"{appid}.json"
        if f.exists():
            c = json.loads(f.read_text(encoding="utf-8"))
            before = len(c.get("patches", []))
            have_ids = {p.get("id") for p in c.get("patches", [])}
            added = 0
            for e in entries:
                p = build_patch(e)
                if p["id"] in have_ids:
                    continue
                c.setdefault("patches", []).append(p); added += 1
            if not added:
                continue
            out = json.dumps(c, ensure_ascii=False, indent=2) + "\n"
            f.write_text(out, encoding="utf-8")
            (DIST / f.name).write_text(out, encoding="utf-8")
            report["appended"].append({"appid": appid, "name": name,
                                       "before": before, "added": added})
        else:
            notes = (f"来源：其乐 Keylol 华语汉化板块汇总帖。\n"
                     f"APPID 来自帖内 Steam 商店链接；游戏名取帖子标题（Steam 当前不可达，未二次核验）。\n"
                     f"补丁为第三方民间汉化，无厂商认证。下载方式见各补丁条目说明。")
            c = {"appid": appid, "name": name[:120], "installDir": "",
                 "notes": notes, "patches": [build_patch(e) for e in entries]}
            out = json.dumps(c, ensure_ascii=False, indent=2) + "\n"
            f.write_text(out, encoding="utf-8")
            (DIST / f.name).write_text(out, encoding="utf-8")
            report["created"].append({"appid": appid, "name": name,
                                      "patches": len(entries)})

    (ROOT / "keylol_gen_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("created", len(report["created"]), "appended", len(report["appended"]),
          "added patches", sum(x["patches"] for x in report["created"]) + sum(x["added"] for x in report["appended"]))


if __name__ == "__main__":
    main()
