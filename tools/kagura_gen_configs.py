#!/usr/bin/env python3
# 把 kagura_appids.json（抓取 + APPID 反查结果）生成 config/<APPID>.json。
# 格式与已收录的第一页 10 份配置保持一致。
import hashlib
import json
import re
from collections import defaultdict
from html import unescape
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONFIG = ROOT / "config"
SRC = HERE / "kagura_appids.json"
REPORT = HERE / "kagura_gen_report.json"

BROWSER_WARN = "请勿使用 QQ/360/火狐等浏览器直接下载（易被拦截损坏），建议用本工具下载或用 Chrome/Edge。"

# 人工核实后确认的错误反查（Steam 同名但并非该游戏），降级为占位 ID，
# 避免头图显示成别的游戏、安装目录定位到别的游戏。
BAD_APPIDS = {
    "4784510": "Leviathan: Rhino 是 2025 年新作，并非 kagurafan 2018 年的《列维坦》",
}


def synthetic_appid(title_en: str, title_cn: str) -> str:
    """Steam 反查失败时生成一个稳定的 9 位内部占位 ID（不与真实 APPID 冲突）。"""
    h = hashlib.sha256((title_en + "|" + title_cn).encode("utf-8")).hexdigest()
    return "9" + str(int(h[:12], 16) % 100_000_000).zfill(8)


def patch_type(urls: list[str]) -> str:
    for u in urls:
        if not u:
            continue
        fn = unquote(u.split("?")[0]).lower()
        if fn.endswith((".zip", ".7z", ".rar")):
            return "archive"
        if fn.endswith(".exe"):
            return "installer"
    return "installer"


def has_links(g: dict) -> bool:
    return bool(g.get("primary") or g.get("alts") or g.get("google") or g.get("others"))


def build_patch(g: dict, index: int) -> dict:
    version = g.get("version") or ""
    size = g.get("size_text") or ""
    primary = g.get("primary") or ""
    alts = list(g.get("alts") or [])
    google = g.get("google") or None
    others = list(g.get("others") or [])

    # 备用地址：与上一轮第一页配置保持一致，站点给的镜像全部写进 altUrls，
    # 顺序为 神乐载点2 → 载点3 → 谷歌盘 → 网盘（百度/微云）。
    # 网盘放在末位兜底：程序无法直下网页，会被 text/html 防护拦截并给出清晰错误，
    # 不会存成损坏文件；用户也可在客户端手动下载后填 localFile。
    alt_urls = [u for u in alts if u]
    if google:
        alt_urls.append(google)
    alt_urls += [u for u in others if u]
    seen, uniq = set(), []
    for u in alt_urls:
        if u not in seen:
            seen.add(u)
            uniq.append(u)

    # 无任何神乐直链时（少数老帖只给网盘），把百度网盘作为主地址，
    # 让程序走「复制链接 + 打开资源页面」的网盘流程。
    netdisk_only = not primary and not alts
    if netdisk_only and others:
        primary = next((u for u in others if "pan.baidu.com" in u or "weiyun" in u), others[0])
    elif not primary and uniq:
        primary = uniq.pop(0)
    if primary in uniq:
        uniq.remove(primary)

    ptype = patch_type([primary] + uniq)
    ver_label = f" v{version}" if version else ""
    mirrors_note = f"已内置 {len(uniq) + 1} 个下载地址，主地址（第一个游戏地址）优先，失败自动切换备用地址。"
    desc = f"{g.get('title_en') or g.get('title_cn')} 的简体中文无码补丁{ver_label}"
    if size:
        desc += f"（约 {size}）"
    desc += "。" + mirrors_note

    pid = "r18-cn-patch" if index == 0 else f"r18-cn-patch-{index + 1}"
    return {
        "id": pid,
        "name": f"中文无码补丁包{ver_label}",
        "category": "r18",
        "type": ptype,
        "url": primary,
        "altUrls": uniq,
        "localFile": "",
        "version": version,
        "description": desc,
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "verified": False,
    }


def build_config(appid: str, group: list[dict], synthetic_reason: str = "") -> dict:
    # 游戏名取组内最短的（通常是不带 DLC/Append 后缀的本体名）
    base = sorted(group, key=lambda g: len(g["title_cn"]))[0]
    cn = base["title_cn"]
    notes_lines = [f"R18 中文无码补丁（来源 kagurafan.com，第 {base.get('page', '?')} 页）。"]
    ens = [g["title_en"] for g in group if g.get("title_en")]
    if ens:
        notes_lines.append("英文名：" + " / ".join(dict.fromkeys(ens)) + "。")
    steam_names = [g["steam_name"] for g in group
                   if g.get("steam_name") and g.get("confidence") in ("exact", "fuzzy")]
    if steam_names:
        notes_lines.append("Steam 商店名：" + " / ".join(dict.fromkeys(steam_names)) + "。")
    sizes = [g["size_text"] for g in group if g.get("size_text")]
    notes_lines.append(
        f"补丁体积约 {' / '.join(dict.fromkeys(sizes))}，Steam 与 GOG 平台通用。" if sizes
        else "Steam 与 GOG 平台通用。"
    )
    notes_lines.append(BROWSER_WARN)
    note_urls = [g["install_notes"] for g in group if g.get("install_notes")]
    if note_urls:
        notes_lines.append("安装说明：" + " / ".join(dict.fromkeys(note_urls)))

    # 网盘备用链接单独列出，方便用户在客户端手动下载
    netdisks = [u for g in group for u in (g.get("others") or [])]
    netdisks = list(dict.fromkeys(netdisks))
    if netdisks:
        notes_lines.append(
            "额外网盘备用已一并写入补丁的 altUrls 末位兜底；网盘链接不是直链，"
            "程序无法自动下载，请在网盘客户端手动下载补丁包后，把文件放到 "
            "downloads/<APPID>/ 或填写 localFile 再安装："
        )
        notes_lines += [f"  · {u}" for u in netdisks]

    if len(group) > 1:
        notes_lines.append(f"本站为本体与 DLC/追加内容分别提供了补丁，本配置内含 {len(group)} 个补丁条目。")
    if synthetic_reason:
        notes_lines.append(
            "注意：未能确认该游戏的真实 Steam APPID（" + synthetic_reason + "），"
            "本文件使用内部占位 ID。补丁下载与安装不受影响；如需自动定位游戏目录，"
            "请在配置里填写 installDir，或把文件名与 appid 一起改成真实 APPID。"
        )

    return {
        "appid": appid,
        "name": unescape(cn),
        "notes": "\n".join(notes_lines),
        "patches": [build_patch(g, i) for i, g in enumerate(group)],
    }


def main():
    games = json.loads(SRC.read_text(encoding="utf-8"))
    existing_ids = {p.stem for p in CONFIG.glob("*.json") if not p.name.startswith("_")}

    report = {
        "created": [], "skipped_no_links": [], "skipped_conflict": [],
        "synthetic": [], "bad_appid_downgraded": [], "merged": [],
    }

    groups = defaultdict(list)
    for g in games:
        if not has_links(g):
            report["skipped_no_links"].append({"title": g["title_cn"], "page": g["page"]})
            continue

        appid = g.get("appid") or ""
        confidence = g.get("confidence") or "none"
        reason = ""
        if appid in BAD_APPIDS:
            report["bad_appid_downgraded"].append(
                {"title": g["title_cn"], "appid": appid, "reason": BAD_APPIDS[appid]}
            )
            reason = "反查结果经核实为同名不同游戏"
            appid = ""
            confidence = "none"
        elif confidence in ("none", "low") or not appid:
            reason = "Steam 未检索到该游戏"
            appid = ""
        if not appid:
            appid = synthetic_appid(g.get("title_en", ""), g["title_cn"])
        groups[appid].append((g, reason))

    used = set(existing_ids)
    for appid, items in groups.items():
        gs = [x[0] for x in items]
        reasons = [x[1] for x in items if x[1]]
        final_appid = appid
        # 占位 ID 与既有文件冲突时加盐重试
        salt = 0
        while final_appid in used and salt < 20:
            salt += 1
            final_appid = synthetic_appid(gs[0].get("title_en", "") + str(salt), gs[0]["title_cn"])
        if final_appid in used:
            report["skipped_conflict"].append(
                {"title": gs[0]["title_cn"], "appid": final_appid, "reason": "APPID 与已有配置冲突"}
            )
            continue
        used.add(final_appid)

        cfg = build_config(final_appid, gs, reasons[0] if reasons else "")
        # 组内只要有补丁有有效 url 才写盘
        if not any(p["url"] for p in cfg["patches"]):
            report["skipped_no_links"].append({"title": gs[0]["title_cn"], "page": gs[0]["page"]})
            continue
        path = CONFIG / f"{final_appid}.json"
        path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report["created"].append({
            "title": cfg["name"], "appid": final_appid,
            "patches": len(cfg["patches"]), "pages": sorted({g["page"] for g in gs}),
        })
        if reasons:
            report["synthetic"].append({
                "title": cfg["name"], "appid": final_appid,
                "en": " / ".join(dict.fromkeys(g["title_en"] for g in gs if g.get("title_en"))),
                "reason": reasons[0],
            })
        if len(gs) > 1:
            report["merged"].append({
                "appid": final_appid,
                "titles": [g["title_cn"] for g in gs],
            })

    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"created={len(report['created'])} patches_total={sum(c['patches'] for c in report['created'])} "
          f"merged_groups={len(report['merged'])} synthetic={len(report['synthetic'])} "
          f"no_links={len(report['skipped_no_links'])} conflict={len(report['skipped_conflict'])}")
    print(f"report -> {REPORT}")


if __name__ == "__main__":
    main()
