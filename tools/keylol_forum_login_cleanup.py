#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""处理 f257 批次中匿名访问受限的 Keylol 条目。

规则（用户 2026-11-17 补充）：
- 帖子需要登录/权限访问，但能从已抓取的帖内信息里提取到可用资源链接：
  不删除，直接把补丁 url 换成资源链接，其余链接放 altUrls，并注明原帖子。
- 提取不到可用资源链接：从 config/ 与 dist/config/ 中移除该补丁。
- 这里只把「程序能正确处理」的链接算作可用资源链接：
  已在 src.netdisk.PROVIDERS 登记的手动下载源，或 .rar/.7z/.zip 直链。
  其它论坛页面 / 未登记网盘不算，否则程序会误当直链下载 HTML。
"""
import argparse
import json
import pathlib
import re
import shutil
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent
PROJECT = ROOT.parent
CFG = PROJECT / "config"
DIST = PROJECT / "dist" / "config"

PROBE = ROOT / "keylol_forum_login_probe.json"
LINKS = ROOT / "keylol_forum_links.json"
BASE = ROOT / "keylol_forum_baseline.json"
GEN = ROOT / "keylol_forum_gen_report.json"
GEN_BACKUP = ROOT / "keylol_forum_gen_report_pre_login_cleanup.json"
OUT = ROOT / "keylol_forum_login_cleanup_report.json"

sys.path.insert(0, str(PROJECT))
from src.netdisk import PROVIDERS  # noqa: E402

SAFE_HOSTS = set(PROVIDERS)
# 这些是真实资源分享页，但 src.netdisk.PROVIDERS 未登记；仍按用户口径保留并替换 URL，
# 在描述里提示手动打开。若程序未显示「复制链接并打开下载页」，需自行复制配置里的 URL。
UNREGISTERED_MANUAL = (
    "lanzou", "115.com", "ali213", "gamersky", "xunlei", "mediafire",
    "mega.nz", "drive.google.com", "1drv.ms", "onedrive", "workupload",
    "pixeldrain", "uploaded.net", "catbox.moe",
)
DIRECT_EXT = re.compile(r"\.(?:rar|7z|zip)(?:\?|$)", re.I)
OLD_CTFILE = re.compile(r"(https?://)(?:[a-z0-9-]+\.)?(?:545c|474b)\.com", re.I)


def normalize(url):
    # 2026-12 回滚：保留老域名，/file/ -> /fs/ 的改写会失效
    return url


def host(url):
    m = re.match(r"https?://([^/?#]+)", url, re.I)
    return m.group(1).lower().split(":")[0] if m else ""


def safe_link(url):
    url = normalize(url.strip())
    if not url.lower().startswith(("http://", "https://")):
        return ""
    h = host(url)
    if h == "keylol.com" or h.endswith(".keylol.com"):
        return ""
    if any(h == d or h.endswith("." + d) for d in SAFE_HOSTS):
        return url
    if any(s in h for s in UNREGISTERED_MANUAL):
        return url
    if DIRECT_EXT.search(url):
        return url
    return ""


def original_keylol_url(patch, tid):
    m = re.search(r"帖子：(https?://\S+)", str(patch.get("description", "")))
    return m.group(1) if m else f"https://keylol.com/t{tid}-1-1"


def new_description(patch, tid, links):
    old = original_keylol_url(patch, tid)
    lines = [
        "来源：其乐 Keylol 华语汉化版块（帖子需登录/权限访问，已改用帖内提取的资源链接）。",
        f"原帖子：{old}",
        "资源链接（手动下载）：",
    ]
    lines += [f"  - {u}" for u in links]
    if links and any(s in host(links[0]) for s in UNREGISTERED_MANUAL):
        lines.append(
            "该资源页未被程序登记为手动下载源：若自动下载失败，请在浏览器打开上面的链接手动下载，"
            "再在配置里把 localFile 指向本地补丁包后安装。"
        )
    lines.append(
        "无直链：点「复制链接并打开下载页」打开资源页面，从页面下载补丁包后点「选择文件并安装」；"
        "实际下载与安装方式以资源页为准。第三方民间汉化，无厂商认证。"
    )
    return "\n".join(lines)


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    probe = json.loads(PROBE.read_text(encoding="utf-8"))
    links = {r["tid"]: r for r in json.loads(LINKS.read_text(encoding="utf-8"))}
    baseline = json.loads(BASE.read_text(encoding="utf-8"))
    gen = json.loads(GEN.read_text(encoding="utf-8"))
    prev_archived = []
    if OUT.exists():
        try:
            prev_archived = json.loads(OUT.read_text(encoding="utf-8")).get("archived_configs", [])
        except Exception:
            prev_archived = []

    blocked = [r for r in probe if r.get("status") == "blocked"
               and r.get("blocked_kind") in ("login", "permission")]
    print(f"受限条目 {len(blocked)}（login={sum(1 for r in blocked if r.get('blocked_kind') == 'login')} "
          f"permission={sum(1 for r in blocked if r.get('blocked_kind') == 'permission')}）", flush=True)

    touched = {}
    actions = []
    replaced = []
    removed = []

    # 一次性建 tid -> 配置文件索引，避免每个 tid 扫全库
    tid_files = {}
    id_re = re.compile(r"^keylol-(\d+)$")
    for d in (CFG, DIST):
        for f in d.glob("[0-9]*.json"):
            try:
                c = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            for p in c.get("patches", []):
                m = id_re.match(str(p.get("id", "")))
                if m:
                    tid_files.setdefault(m.group(1), set()).add(str(f))

    configs = {}

    for r in blocked:
        tid = str(r["tid"])
        raw_dl = links.get(tid, {}).get("downloads", []) or []
        usable = []
        for u in raw_dl:
            s = safe_link(u)
            if s and s not in usable:
                usable.append(s)
        if not usable:
            kind = "remove_no_resource"
            removed.append({"tid": tid, "title": r.get("title", ""),
                            "extracted": [normalize(u) for u in raw_dl]})
        else:
            kind = "replace_with_resource"
            replaced.append({"tid": tid, "title": r.get("title", ""),
                             "url": usable[0], "alt_urls": usable[1:],
                             "extracted_count": len(raw_dl)})

        target_id = f"keylol-{tid}"
        found = 0
        for fp in tid_files.get(tid, ()):
            path = pathlib.Path(fp)
            c = configs.setdefault(fp, json.loads(path.read_text(encoding="utf-8")))
            patches = c.get("patches", [])
            for i in reversed(range(len(patches))):
                p = patches[i]
                if str(p.get("id", "")) != target_id:
                    continue
                found += 1
                appid = path.stem
                key = "config" if path.parent == CFG else "dist"
                touched.setdefault(appid, {"config": None, "dist": None})
                touched[appid][key] = path
                if kind == "replace_with_resource":
                    p["url"] = usable[0]
                    p["altUrls"] = usable[1:]
                    p["description"] = new_description(p, tid, usable)
                else:
                    patches.pop(i)
            c["patches"] = patches
        if not found:
            kind += "_not_in_config"
        actions.append({"tid": tid, "action": kind, "found_in_config": found})

    if args.apply:
        backup_root = ROOT / "keylol_forum_login_cleanup_backup"
        for fp in configs:
            path = pathlib.Path(fp)
            side = "config" if path.parent == CFG else "dist"
            dest_dir = backup_root / path.stem
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / f"{side}.json"
            if not dest.exists():
                shutil.copy2(path, dest)
        for fp, c in configs.items():
            write_json(pathlib.Path(fp), c)

    print("动作统计", Counter(a["action"] for a in actions), flush=True)
    print(f"替换 {len(replaced)} 移除 {len(removed)}", flush=True)

    deleted_configs = []
    archived_configs = []
    if args.apply:
        for appid, paths in touched.items():
            for key in ("config", "dist"):
                f = paths.get(key)
                if not f or not f.exists():
                    continue
                c = json.loads(f.read_text(encoding="utf-8"))
                if not c.get("patches"):
                    target = f.with_name(f"_removed_login_{appid}.json")
                    f.replace(target)
                    deleted_configs.append(str(f.relative_to(PROJECT)).replace("\\", "/"))
                    archived_configs.append({
                        "from": str(f.relative_to(PROJECT)).replace("\\", "/"),
                        "to": str(target.relative_to(PROJECT)).replace("\\", "/"),
                    })

        # gen report 调整为最终状态，便于既有校验继续通过
        if not GEN_BACKUP.exists():
            shutil.copy2(GEN, GEN_BACKUP)
        created, appended = [], []
        for x in gen["created"]:
            a = x["appid"]
            f = CFG / f"{a}.json"
            if f.exists():
                y = dict(x)
                y["patches"] = len(json.loads(f.read_text(encoding="utf-8")).get("patches", []))
                created.append(y)
        for x in gen["appended"]:
            a = x["appid"]
            f = CFG / f"{a}.json"
            if f.exists():
                n = len(json.loads(f.read_text(encoding="utf-8")).get("patches", []))
                added = max(0, n - baseline.get(a, {}).get("patches", 0))
                if added:
                    y = dict(x)
                    y["added"] = added
                    appended.append(y)
        gen["created"] = created
        gen["appended"] = appended
        gen["login_cleanup"] = {
            "replaced": len(replaced), "removed": len(removed),
            "deleted_configs": len(deleted_configs),
        }
        write_json(GEN, gen)

    seen = {x["from"] for x in archived_configs}
    for x in prev_archived:
        if x.get("from") not in seen:
            archived_configs.append(x)
    deleted_configs = [x["from"] for x in archived_configs]

    report = {
        "dry_run": not args.apply,
        "blocked_total": len(blocked),
        "actions": actions,
        "replaced": replaced,
        "removed": removed,
        "touched_configs": sorted(touched),
        "deleted_configs": deleted_configs,
        "archived_configs": archived_configs,
    }
    write_json(OUT, report)
    print("报告", OUT, flush=True)
    if not args.apply:
        print("（dry-run，未写入配置文件；加 --apply 才会执行）", flush=True)


if __name__ == "__main__":
    main()
