"""根据 .workbuddy/_pm_games.json + _pm_appids.json 生成 R18 补丁配置（一次性脚本，用完即删）。

规则：
- 只处理已确定 APPID 的条目；同一 APPID 已有配置则追加补丁（按 url 去重）。
- 三种语言文件不同 → 每个语言一条补丁；同一文件 → 只建一条并说明通用。
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

GAMES = ROOT / ".workbuddy" / "_pm_games.json"
APPIDS = ROOT / ".workbuddy" / "_pm_appids.json"
CONFIG = ROOT / "config"
DIST_CONFIG = ROOT / "dist" / "config"

LANG_META = {
    "cn": ("简体", "简体中文（简体中文版）"),
    "zh": ("繁体", "繁体中文（繁體中文版）"),
    "en": ("英文", "英文（English）"),
}


def stems(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def version_of(url: str, fallback: str) -> str:
    m = re.search(r"(20\d{6})", stems(url))
    if m:
        d = m.group(1)
        return f"{d[:4]}-{d[4:6]}-{d[6:]}"
    return fallback.replace("/", "-") if fallback else ""


def build_patcher(game: dict) -> tuple[str, list[dict]]:
    """返回 (显示名, patches)。"""
    en_url, zh_url, cn_url = game["en"], game["zh"], game["cn"]
    cn_title, zh_title, en_title = game["cn_title"], game["zh_title"], game["title"]
    if cn_title:
        display = cn_title
    elif zh_title:
        # 没有简体页条目时用繁体页的官方中文名，不做字表转换（标题用字不在 UI 字表范围内，
        # 硬转会漏字，宁可保留官方原名）
        display = zh_title
    else:
        display = en_title

    distinct = {u for u in (cn_url, zh_url, en_url) if u}
    if len(distinct) == 1:
        only = distinct.pop()
        patches = [{
            "id": "r18-patch",
            "name": "R18 补丁",
            "category": "r18",
            "type": "archive",
            "url": only,
            "localFile": "",
            "version": version_of(only, game["date"]),
            "description": (
                "Shiravune 官方 R18 补丁。同一份文件同时用于简体 / 繁体 / 英文三种版本"
                "（官网三语页面均指向该文件）。解压后覆盖到游戏根目录即可。"
            ),
            "target": "",
            "archiveFormat": "auto",
            "stripRoot": True,
            "backup": True,
            "verified": False,
        }]
        return display, patches

    patches = []
    for lang, url in (("cn", cn_url), ("zh", zh_url), ("en", en_url)):
        if not url:
            continue
        label, full = LANG_META[lang]
        patches.append({
            "id": f"r18-patch-{lang}",
            "name": f"R18 补丁（{label}）",
            "category": "r18",
            "type": "archive",
            "url": url,
            "localFile": "",
            "version": version_of(url, game["date"]),
            "description": (
                f"Shiravune 官方 R18 补丁 · {full}。"
                "各语言版本是独立文件，按游戏语言装其中一个即可；解压后覆盖到游戏根目录。"
            ),
            "target": "",
            "archiveFormat": "auto",
            "stripRoot": True,
            "backup": True,
            "verified": False,
        })
    return display, patches


def notes_for(game: dict, patches: list[dict]) -> str:
    langs = []
    have = {p["id"].rsplit("-", 1)[-1] if p["id"] != "r18-patch" else "all" for p in patches}
    if "all" in have:
        langs.append("简体 / 繁体 / 英文共用同一文件")
    else:
        for key in ("cn", "zh", "en"):
            if key in have:
                langs.append(LANG_META[key][1])
    names = []
    for label, value in (("英文名", game["title"]), ("繁体名", game["zh_title"]),
                         ("简体名", game["cn_title"])):
        value = (value or "").strip()
        if value and value not in [v for _, v in names]:
            names.append((label, value))
    lines = [
        "Shiravune 官方 R18 补丁（来源 patch.moe，厂商自营补丁站）。",
        "；".join(f"{label}：{value}" for label, value in names) + "。",
        "Steam 上架的是全年龄版，装此补丁后恢复成人内容；请自行确认已满 18 岁。",
        "补丁语言：" + "、".join(langs) + "。",
        "安装：下载后由本程序解压到游戏根目录并覆盖同名文件，覆盖前自动备份，可在「回滚」里还原。",
        "补丁版本日期：" + game["date"] + "（站点标注的发布日）。",
        "下载源为 Cloudflare 承载的海外站点，速度慢或失败时可在设置里开启代理后重试。",
    ]
    if game["title"] == "Princessfall":
        lines.append("注：该作 2026/11/12 发售，补丁链接在发售前后可能短暂 404，稍后重试即可。")
    return "\n".join(lines)


def main() -> int:
    games = json.loads(io.open(GAMES, encoding="utf-8").read())
    appids = json.loads(io.open(APPIDS, encoding="utf-8").read())
    created, appended, skipped = [], [], []

    for g in games:
        info = appids.get(g["title"]) or {}
        appid = info.get("appid")
        if not appid:
            skipped.append((g["title"], info.get("status", "unresolved")))
            continue
        display, patches = build_patcher(g)
        path = CONFIG / f"{appid}.json"
        if path.exists():
            data = json.loads(io.open(path, encoding="utf-8").read())
            have = {p.get("url") for p in data.get("patches", [])}
            new = [p for p in patches if p["url"] not in have]
            if not new:
                skipped.append((g["title"], "already"))
                continue
            ids = {p.get("id") for p in data["patches"]}
            for p in new:
                base, n = p["id"], 2
                while p["id"] in ids:
                    p["id"] = f"{base}-{n}"
                    n += 1
                ids.add(p["id"])
            data["patches"].extend(new)
            data["notes"] = (data.get("notes") or "").rstrip() + "\n\n【R18 补丁 · patch.moe】\n" + notes_for(g, new)
            appended.append((appid, display, len(new)))
        else:
            data = {
                "appid": str(appid),
                "name": display,
                "notes": notes_for(g, patches),
                "patches": patches,
            }
            created.append((appid, display, len(patches)))
        io.open(path, "w", encoding="utf-8", newline="\n").write(
            json.dumps(data, ensure_ascii=False, indent=1) + "\n")

    DIST_CONFIG.mkdir(parents=True, exist_ok=True)
    for appid, *_ in created + [(a, n, c) for a, n, c in appended]:
        shutil.copyfile(CONFIG / f"{appid}.json", DIST_CONFIG / f"{appid}.json")

    print(f"新建 {len(created)} 份，追加 {len(appended)} 份，跳过 {len(skipped)} 份")
    for item in skipped:
        print("  跳过:", item)
    return 0


if __name__ == "__main__":
    sys.exit(main())
