#!/usr/bin/env python3
# 由 otaku_raw.json + otaku_gdrive_names.json 生成 config/<APPID>.json。
#
# 收录约定（项目规则 + 用户 2026-11-15 要求）：
#   * 只收 otaku-plan.net 详情页 PATCH 区块里的补丁，不收游戏本体；
#   * URL 里的数字即页面自带 Steam 购买链接的 APPID（apdid_mismatch=0），无需反查；
#   * 所有补丁统一 category=r18（用户明确「这些都归类为 R18 的」）；
#   * 来源/链接与库里重复的不加；APPID 已有配置的不覆盖；
#   * Google Drive / Dropbox 分享页改写成真实直链，程序可自动下载；
#     两者都是海外源，显式 needsProxy=true 打地球徽标，description 里保留
#     原始分享页供手动下载（自动下载失败时用「选择文件并安装」）。
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONFIG = ROOT / "config"
RAW = HERE / "otaku_raw.json"
NAMES = HERE / "otaku_gdrive_names.json"
REPORT = HERE / "otaku_gen_report.json"

SITE = "OTAKU Plan"
DLL_NOTE = "站点另提供单独的 DLL 文件（不是可直接安装的补丁包），需要时请手动下载："


def file_id(url: str) -> str:
    m = re.search(r"/file/d/([^/?]+)", url) or re.search(r"[?&]id=([^&]+)", url)
    return m.group(1) if m else ""


def direct_url(url: str) -> str:
    """把分享页改写成程序能直下的地址。"""
    p = urlparse(url)
    if "dropbox.com" in p.netloc:
        q = dict(parse_qsl(p.query, keep_blank_values=True))
        q["dl"] = "1"
        return urlunparse(p._replace(query=urlencode(q)))
    if "drive.google.com" in p.netloc:
        fid = file_id(url)
        if fid:
            return ("https://drive.usercontent.google.com/download?"
                    f"id={fid}&export=download&confirm=t")
    return url


def patch_filename(url: str, names: dict[str, str]) -> str:
    p = urlparse(url)
    if "dropbox.com" in p.netloc:
        return unquote(p.path).rsplit("/", 1)[-1]
    if "drive.google.com" in p.netloc:
        return names.get(url, "")
    return unquote(p.path).rsplit("/", 1)[-1]


def norm_key(fn: str) -> str:
    """同一补丁在 Drive / Dropbox 上的文件名常只差空格与连字符。"""
    return re.sub(r"[\s\-_]+", "", fn.lower())


def lang_of(label: str, fname: str) -> str:
    s = label + " " + fname
    if any(k in s for k in ("繁體", "繁体")) or re.search(r"\bTCN\b", s, re.I):
        return "tc"
    if "한국어" in s or re.search(r"\bKR\b", s, re.I):
        return "kr"
    return "en"


LANG_LABEL = {"en": "英文", "tc": "繁体中文", "kr": "韩文"}


def patch_type(fn: str) -> str:
    low = fn.lower()
    if low.endswith((".zip", ".7z", ".rar", ".001", ".tar", ".gz")):
        return "archive"
    if low.endswith((".exe", ".msi")):
        return "installer"
    return "installer"  # 站点补丁绝大多数是独立 exe 安装器


def version_of(fn: str) -> str:
    m = re.search(r"(?:patch|v)\s*(\d+(?:\.\d+)+)", fn, re.I)
    return m.group(1) if m else ""


def build_patch(group: list[dict], lang: str, index: int, appid: str) -> dict:
    fnames = [g["fn"] for g in group if g["fn"]]
    fname = fnames[0] if fnames else "补丁"
    # 主地址优先 Dropbox（单文件 exe/zip 直链最稳），其余作为备用
    ordered = sorted(group, key=lambda g: 0 if "dropbox.com" in g["url"] else 1)
    urls = [direct_url(g["url"]) for g in ordered]
    primary = urls[0]
    alts = [u for u in urls[1:] if u != primary]
    seen, uniq = set(), []
    for u in alts:
        if u not in seen:
            seen.add(u)
            uniq.append(u)

    original = "\n".join(f"  · {g['url']}" for g in ordered)
    label = LANG_LABEL[lang]
    desc = (
        f"来源：{SITE} 官方游戏页 https://otaku-plan.net/games/{appid} 的 PATCH 区块"
        f"（{label}补丁）。补丁文件：{fname}。"
        f"已内置 {len(uniq) + 1} 个下载地址，主地址优先，失败自动切换备用地址。\n"
        "资源托管在 Google Drive / Dropbox，国内直连通常需要代理（已标注地球徽标）；"
        "若自动下载提示「返回的是网页」，请把下面的原始分享页复制到浏览器手动下载，"
        "再用「选择文件并安装」选中补丁包：\n" + original
    )
    suffix = "" if index == 0 else f"-{index + 1}"
    return {
        "id": f"otaku-{lang}-patch{suffix}",
        "name": f"官方{label}补丁" + (f" {index + 1}" if index else ""),
        "type": patch_type(fname),
        "category": "r18",
        "url": primary,
        "altUrls": uniq,
        "localFile": "",
        "version": version_of(fname),
        "description": desc,
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "verified": False,
        "enabled": True,
        "needsProxy": True,
    }


def build_config(game: dict, groups: dict[str, list[dict]], dlls: list[str]) -> dict:
    appid = game["appid"]
    cn = game.get("name_zh") or game.get("name") or f"APPID {appid}"
    en = game.get("name") or ""
    lines = [
        f"补丁来源：{SITE} 官方游戏页 https://otaku-plan.net/games/{appid}"
        + (f"（英文原名：{en}）。" if en else "。"),
        "站点 PATCH 区块提供的补丁按用户要求统一归类为 R18；因本配置内补丁全部为 "
        "R18 分类，程序会把整款游戏视为 R18 游戏，在「一般向」模式下隐藏。",
        "所有下载地址均为 Google Drive / Dropbox 海外网盘，国内建议挂代理；"
        "如需手动下载，复制补丁 description 里的原始分享页到浏览器，"
        "下载后用「选择文件并安装」选中补丁包。",
    ]
    # 一组链接只生成一个补丁条目：同组内标签可能中英混用（例如同一文件在
    # GOOGLE DRIVE 与 DROPBOX（繁體中文）下各挂一次），按多数标签定语言。
    lang_groups: dict[str, list[list[dict]]] = defaultdict(list)
    for group in groups.values():
        votes = [lang_of(g["label"], g["fn"]) for g in group]
        lang_groups[Counter(votes).most_common(1)[0][0]].append(group)
    langs = [x for x in ("en", "tc", "kr") if lang_groups.get(x)]
    lines.append("本配置含 %d 个补丁条目（%s）。" % (
        len(groups), " / ".join(LANG_LABEL[x] for x in langs)))
    if dlls:
        lines.append(DLL_NOTE)
        lines += [f"  · {u}" for u in dlls]
    patches = []
    for lang in ("en", "tc", "kr"):
        for i, group in enumerate(lang_groups.get(lang, [])):
            patches.append(build_patch(group, lang, i, appid))
    return {
        "appid": appid,
        "name": cn,
        "header": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
        "installDir": "",
        "notes": "\n".join(lines),
        "r18": False,
        "patches": patches,
    }


def main() -> None:
    data = json.loads(RAW.read_text(encoding="utf-8"))
    names = json.loads(NAMES.read_text(encoding="utf-8")) if NAMES.exists() else {}
    existing_urls: set[str] = set()
    for f in CONFIG.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for p in d.get("patches", []):
            if p.get("url"):
                existing_urls.add(p["url"])
            existing_urls.update(p.get("altUrls") or [])
    # 同一份网盘文件可能因参数不同写成两个 URL，按文件标识再兜一层去重
    existing_ids: set[str] = set()
    for u in existing_urls:
        fid = file_id(u)
        if fid:
            existing_ids.add(fid)
        db = re.search(r"/scl/fi/([^/?]+)", u)
        if db:
            existing_ids.add("db:" + db.group(1))

    report = {"created": [], "skipped_existing_appid": [], "skipped_no_patch": [],
              "skipped_duplicate": [], "missing_filename": [], "dll_links": [],
              "patches_by_lang": defaultdict(int)}
    for g in data:
        appid = g["appid"]
        if not g["patches"]:
            report["skipped_no_patch"].append(appid)
            continue
        if (CONFIG / f"{appid}.json").exists():
            report["skipped_existing_appid"].append(appid)
            continue

        groups: dict[str, list[dict]] = defaultdict(list)
        dlls: list[str] = []
        for ln in g["patches"]:
            url = ln["url"]
            fid = file_id(url) if "drive.google.com" in url else ""
            db = re.search(r"/scl/fi/([^/?]+)", url) if "dropbox.com" in url else None
            dbid = "db:" + db.group(1) if db else ""
            if (url in existing_urls or (fid and fid in existing_ids)
                    or (dbid and dbid in existing_ids)):
                report["skipped_duplicate"].append({"appid": appid, "url": url})
                continue
            fn = patch_filename(url, names)
            if not fn:
                fn = ln["label"] or "补丁"
                report["missing_filename"].append({"appid": appid, "url": url})
            if fn.lower().endswith(".dll"):
                dlls.append(url)
                continue
            # 文件名未知时按 URL 独立成组，避免把不同补丁误并成镜像
            key = norm_key(fn) if fn else url
            groups[key].append({"url": url, "fn": fn, "label": ln["label"]})
        if dlls:
            report["dll_links"].append({"appid": appid, "urls": dlls})
        if not groups:
            report["skipped_duplicate"].append({"appid": appid, "url": "all links duplicated"})
            continue

        cfg = build_config(g, groups, dlls)
        (CONFIG / f"{appid}.json").write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for p in cfg["patches"]:
            report["patches_by_lang"][p["id"]] += 1
        report["created"].append({
            "appid": appid, "name": cfg["name"],
            "en": g.get("name"), "patches": len(cfg["patches"]),
            "links": sum(len(v) for v in groups.values()),
        })

    report["patches_by_lang"] = dict(report["patches_by_lang"])
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    print(f"created={len(report['created'])} "
          f"patches={sum(c['patches'] for c in report['created'])} "
          f"no_patch={len(report['skipped_no_patch'])} "
          f"existing_appid={len(report['skipped_existing_appid'])} "
          f"duplicate_links={len(report['skipped_duplicate'])} "
          f"missing_filename={len(report['missing_filename'])}")
    print(f"report -> {REPORT}")


if __name__ == "__main__":
    main()
