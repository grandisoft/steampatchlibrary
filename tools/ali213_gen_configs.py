#!/usr/bin/env python3
"""把已确认 APPID 的游侠汉化补丁写入 config/（并同步 dist/config/）。

写入规则：
  * 同一 APPID 已有配置 → 追加一条补丁（同 url / 同 id 已存在则跳过，不改动其它补丁）；
  * 没有配置 → 新建，name 取 Steam 商店中文名（取不到用匹配名），header 用官方头图；
  * 补丁 url 是第三方镜像的 HTTP 直链（不是游侠详情页），程序可直接下载解压；
    详情页地址写进 notes / description，方便人工核对版本与手动下载。
  * 游侠汉化补丁多面向 PC 硬盘/破解版，不保证适用于 Steam 正版，
    notes 与 postNote 明确提示；第三方非官方补丁，verified=false。

用法：
    python tools/ali213_gen_configs.py --dry-run
    python tools/ali213_gen_configs.py
输出 tools/ali213_gen_report.json
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "build_cache" / "ali213"
MATCHED = DATA / "matched.json"
PROBE = DATA / "probe.json"
CONFIG = ROOT / "config"
DIST = ROOT / "dist" / "config"
REPORT = ROOT / "tools" / "ali213_gen_report.json"
SOURCE = "https://patch.ali213.net/hanhua/"
NOTE_MARK = "—— 以下为游侠网汉化补丁（ali213）收录说明 ——"

# 用户明确过「完整包不算补丁」（真红小站那次撤回），这里沿用同一判据。
BIG_PACKAGE = re.compile(r"整合包|完整版|硬盘版|免安装|绿色版|全集|合集版")
NON_PATCH = re.compile(r"修改器|存档|升级档|免DVD|破解补丁|作弊器|攻略|原声集")
ADULT = re.compile(r"成人|18禁|R18|工口|H-Game|18\+", re.I)


def size_bytes(text: str) -> int:
    m = re.match(r"([\d.]+)\s*([KMGT]?B?)", (text or "").strip(), re.I)
    if not m:
        return 0
    unit = m.group(2).upper().replace("B", "")
    return int(float(m.group(1)) * {"": 1, "K": 1024, "M": 1024 ** 2,
                                    "G": 1024 ** 3, "T": 1024 ** 4}.get(unit, 1))


def exclusion(m: dict) -> str:
    title = m["title"]
    if NON_PATCH.search(title):
        return "不是汉化补丁（修改器/存档/升级档等）"
    size = m.get("ed2k_size") or size_bytes(m.get("size_text", ""))
    if size > 2_000_000_000:
        return "补丁包超过 2GB，疑似完整游戏包而非补丁"
    if BIG_PACKAGE.search(title) and size > 1_500_000_000:
        return "体积超 1.5GB 且标注整合/完整版，疑似完整游戏包"
    return ""


def patch_obj(m: dict) -> dict:
    page = m.get("page_url") or f"https://patch.ali213.net/showpatch/{m['id']}.html"
    size = m.get("size_text", "")
    desc = (
        f"{m['game_name']} 的简体中文汉化补丁，来自游侠网汉化补丁栏目：{page}。"
        f"补丁包 {m['url'].rsplit('/', 1)[-1]}"
        f"{'（约 ' + size + '）' if size else ''}，"
        "下载直链由游侠「资源地址」的第三方镜像提供，程序可直接下载并解压覆盖到游戏目录。"
        "注意：游侠汉化补丁通常面向 PC 硬盘版／其他发行版本，未注明是否适用于 Steam 正版，"
        "安装前请核对游戏版本；覆盖前程序会自动备份，可用「回滚」还原。"
    )
    return {
        "id": f"ali213-{m['id']}",
        "name": m["title"],
        "type": "archive",
        "category": "language",
        "url": m["url"],
        "altUrls": m.get("alt_urls", []),
        "localFile": "",
        "version": m.get("date", ""),
        "description": desc,
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "postNote": (
            "补丁已解压覆盖到游戏目录。游侠汉化补丁可能只适用于特定版本，若游戏无法启动或"
            "仍是英文，请用「回滚」还原后核对版本；Steam 更新游戏后可能需要重新打补丁。"
            "第三方非官方汉化，不显示认证徽标。"
        ),
        "verified": False,
        "enabled": True,
    }


def notes(m: dict) -> str:
    return "\n".join([
        f"补丁来源：游侠网「汉化补丁」栏目（{SOURCE}）→ 详情页 "
        f"https://patch.ali213.net/showpatch/{m['id']}.html。",
        (f"APPID {m['appid']} 由本库已有配置（{m['matched_by'][9:]}）确认。"
         if m.get("matched_by", "").startswith("existing:")
         else f"APPID {m['appid']} 由 Steam 商店唯一精确名称匹配 + appdetails 确认"
              + (f"（商店名「{m.get('confirmed_name') or m.get('store_name')}」）" if
                 (m.get("confirmed_name") or m.get("store_name")) else "") + "。"),
        "",
        "【下载方式】url 是可直接下载的压缩包直链（游侠资源地址页给出的第三方镜像），"
        "不是补丁详情页；若直链失效，可打开上面的详情页 →「点击查找资源地址」手动下载，"
        "再用卡片上的「选择文件并安装」选中下载好的压缩包。",
        "",
        "【适用范围】游侠汉化补丁多面向 PC 硬盘版／其他发行版本，未注明适用于 Steam 正版；"
        "安装前请核对游戏本体版本，覆盖前程序会自动备份，出问题用「回滚」还原。",
        "",
        "【安装】解压后把包内文件覆盖到游戏根目录；包内若含汉化安装器 exe，"
        "请先解压出来手动运行。游戏更新或重装后可能需要重新打补丁。",
    ])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--revert", action="store_true", help="按上次报告撤销本轮全部改动")
    args = ap.parse_args()

    if args.revert:
        if not REPORT.exists():
            raise SystemExit("没有收录报告，无法撤销")
        rep = json.loads(REPORT.read_text(encoding="utf-8"))
        removed = 0
        for x in rep.get("created_list", []):
            for p in (CONFIG / f"{x['appid']}.json", DIST / f"{x['appid']}.json"):
                if p.exists():
                    p.unlink()
            removed += 1
        cleaned = 0
        for x in rep.get("appended_list", []):
            p = CONFIG / f"{x['appid']}.json"
            if not p.exists():
                continue
            cfg = json.loads(p.read_text(encoding="utf-8"))
            cfg["patches"] = [y for y in cfg.get("patches", [])
                              if not str(y.get("id", "")).startswith("ali213-")]
            notes_text = str(cfg.get("notes", ""))
            if NOTE_MARK in notes_text:
                cfg["notes"] = notes_text.split(NOTE_MARK)[0].rstrip()
            text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
            p.write_text(text, encoding="utf-8")
            (DIST / p.name).write_text(text, encoding="utf-8")
            cleaned += 1
        print(f"已撤销：删除新建配置 {removed} 份，清理追加补丁 {cleaned} 份")
        return 0

    data = json.loads(MATCHED.read_text(encoding="utf-8"))
    created: list[dict] = []
    appended: list[dict] = []
    skipped: list[dict] = []

    bad_urls: set[str] = set()
    if PROBE.exists():
        try:
            probes = json.loads(PROBE.read_text(encoding="utf-8"))
            bad_urls = {u for u, p in probes.items()
                        if p.get("code") not in (200, 206) or not p.get("magic_ok")}
        except (OSError, ValueError):
            bad_urls = set()
        print(f"直链预检：{len(bad_urls)} 个不可用，生成时跳过", flush=True)

    for m in data["items"]:
        if m["url"] in bad_urls:
            skipped.append({"appid": m["appid"], "reason": "直链预检不可用（HTTP/包体）"})
            continue
        reason = exclusion(m)
        if reason:
            skipped.append({"appid": m["appid"], "reason": reason})
            continue
        appid = m["appid"]
        path = CONFIG / f"{appid}.json"
        pt = patch_obj(m)
        if path.exists():
            try:
                cfg = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                skipped.append({"appid": appid, "reason": "现有配置损坏，跳过"})
                continue
            patches = cfg.setdefault("patches", [])
            if any(x.get("url") == pt["url"] or x.get("id") == pt["id"] for x in patches):
                skipped.append({"appid": appid, "reason": "同一补丁已存在"})
                continue
            patches.append(pt)
            cfg["notes"] = (cfg.get("notes", "") + "\n\n" + NOTE_MARK + "\n" + notes(m)).strip()
            if not args.dry_run:
                text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
                path.write_text(text, encoding="utf-8")
                DIST.mkdir(parents=True, exist_ok=True)
                (DIST / f"{appid}.json").write_text(text, encoding="utf-8")
            appended.append({"appid": appid, "name": cfg.get("name"), "patch_id": pt["id"]})
        else:
            cfg = {
                "appid": appid,
                "name": (m.get("confirmed_name") or m.get("store_name")
                         or m.get("game_name") or m["title"]),
                "header": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
                "installDir": "",
                "notes": notes(m),
                "r18": bool(ADULT.search(m["title"])),
                "patches": [pt],
            }
            if not args.dry_run:
                text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
                path.write_text(text, encoding="utf-8")
                DIST.mkdir(parents=True, exist_ok=True)
                (DIST / f"{appid}.json").write_text(text, encoding="utf-8")
            created.append({"appid": appid, "name": cfg["name"], "patch_id": pt["id"]})

    report = {
        "source": SOURCE,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dry_run": args.dry_run,
        "candidates": len(data["items"]),
        "created": len(created),
        "appended": len(appended),
        "skipped": len(skipped),
        "policy": "只加 APPID 唯一确认的；同一游戏只留最新一条；已有配置追加、同链接跳过",
        "created_list": created,
        "appended_list": appended,
        "skipped_list": skipped,
    }
    if not args.dry_run:
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    print(f"候选 {len(data['items'])} | 新建 {len(created)} | 追加 {len(appended)} | "
          f"跳过 {len(skipped)}" + ("（dry-run）" if args.dry_run else ""))
    for x in created[:15]:
        print(f"  + {x['appid']:<9} {str(x['name'])[:40]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
