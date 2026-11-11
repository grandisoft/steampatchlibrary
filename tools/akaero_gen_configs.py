#!/usr/bin/env python3
"""把 akaero_raw.json 生成 config/<APPID>.json。

遵守程序自身的配置规则（src/models.py、src/config_store.py、src/ui/help_text.py）：
  · 一个 APPID 一个 JSON，文件名与 appid 一致，字段用驼峰别名；
  · archive  = 压缩包直装，程序自动解压到游戏目录；
    installer= 安装向导，程序下载后弹窗交给用户执行；
  · altUrls 为同内容的备用地址（主地址失败按顺序回退）；
  · 「简繁都要」= 每个游戏配置内同时收录简体中文、繁體中文两个补丁条目，
    因为规则限定一个 APPID 只能有一份配置文件。两个条目互斥，notes 里明确提示。
"""
from __future__ import annotations

import json
import re
import shutil
from html import unescape
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONFIG = ROOT / "config"
DIST_CONFIG = ROOT / "dist" / "config"
SRC = HERE / "akaero_raw.json"
REPORT = HERE / "akaero_gen_report.json"

SOURCE_URL = "https://www.akaerocore.com/zh-cn/patches"
LANGS = (
    ("sc", "akaero-sc-patch", "简体中文补丁", "简体中文"),
    ("tc", "akaero-tc-patch", "繁體中文補丁", "繁體中文"),
)


def ext_of(url: str) -> str:
    fn = unquote(url.split("?")[0]).lower()
    return Path(fn).suffix


def version_of(url: str) -> str:
    """官网没有语义版本号，用补丁文件名里的发布日期作为版本标识。"""
    fn = unquote(url.split("?")[0]).rsplit("/", 1)[-1]
    m = re.search(r"(20\d{6})", fn)
    if m:
        return m.group(1)
    m = re.search(r"(?<!\d)(\d{4})(?!\d)", fn)
    return m.group(1) if m else ""


def version_label(v: str) -> str:
    if len(v) == 8 and v.isdigit():
        return f"{v[:4]}-{v[4:6]}-{v[6:]}"
    return v


def patch_type(url: str, install_mode: str) -> tuple[str, str]:
    """返回 (type, 判定说明)。

    官网安装教程有两类：
      overwrite -> 解压后把文件全部复制覆盖到游戏目录 = archive 可直装；
      wizard    -> 必须运行安装程序 = installer（zip/rar/7z 内装安装向导的，
                   下载后需用户手动解压再运行，绝不能让程序把包内容覆盖进游戏目录）。
    """
    ext = ext_of(url)
    if ext == ".exe":
        return "installer", "exe 安装向导"
    if install_mode == "wizard":
        return "installer", "压缩包内含安装向导，需手动解压后运行"
    if install_mode == "overwrite":
        return "archive", "官网教程为解压后整体覆盖，程序可自动直装"
    if ext in (".zip", ".7z", ".rar"):
        return "archive", "压缩包（未标注安装方式，按直装处理）"
    return "installer", "非压缩包，按安装向导处理"


def install_text(install_mode: str, ext: str) -> str:
    if install_mode == "overwrite":
        return ("官网教程：解压后把包内文件全部复制到游戏安装目录并覆盖。"
                "程序会自动完成解压、备份与回滚。")
    if ext == ".exe":
        return ("官网教程：直接运行下载的安装程序，在向导里选择 Steam 游戏目录完成安装；"
                "程序只负责下载并弹窗确认启动，不会代替你点击安装向导。")
    return ("官网教程：先完整解压补丁包，再运行包内的安装程序"
            "（FalseMyth2_Patch_*.exe / Patch Installer.exe），"
            "在向导里选择 Steam 游戏目录完成安装。本条目按安装包处理，"
            "程序只负责下载：请在弹窗中选「否」，再到 downloads/<APPID>/ "
            "手动解压并运行包内安装程序，切勿把压缩包内容直接覆盖进游戏目录。")


def build_patch(game: dict, key: str, pid: str, label: str, lang_name: str) -> dict:
    url = game["links"].get(key, "")
    if not url:
        raise ValueError(f"{game['appid']} 缺少 {lang_name} 下载地址")
    version = version_of(url)
    vlabel = version_label(version)
    ptype, reason = patch_type(url, game["install_mode"])
    ext = ext_of(url).lstrip(".").upper() or "文件"

    # 备用地址：只有简体条目有官网的百度网盘镜像；绝不把另一语系直链当镜像。
    alt: list[str] = []
    if key == "sc" and game["links"].get("baidu"):
        alt.append(game["links"]["baidu"])

    mirrors_note = (f"已内置 {len(alt) + 1} 个下载地址，主地址优先，失败自动切换备用地址。"
                    if alt else "使用官网直链下载。")
    mode_note = install_text(game["install_mode"], ext_of(url))
    desc = (f"来自 akaeroCore 官网的《{game['title_cn']}》{lang_name}补丁"
            f"（{vlabel or '官网最新版'}，{ext}）。{mode_note}{mirrors_note}")

    return {
        "id": pid,
        "name": f"{label}（{vlabel}）" if vlabel else label,
        "category": "r18",
        "type": ptype,
        "url": url,
        "altUrls": alt,
        "localFile": "",
        "version": version,
        "description": desc,
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "verified": False,
        "_type_reason": reason,  # 仅用于生成报告，写盘前剔除
    }


def build_config(game: dict) -> dict:
    patches = [build_patch(game, key, pid, label, lang)
               for key, pid, label, lang in LANGS]

    notes = [
        f"官方补丁来源：akaeroCore 补丁页（{SOURCE_URL}），开发商：{game['developer']}。",
        f"繁体名称：{game['title_tw']}；英文名称：{game['title_en']}。",
        "本配置同时收录「简体中文」与「繁體中文」两个补丁条目，二者互斥，"
        "请只勾选其中一个安装；官网说明补丁语系与游戏内语系设定互相独立。",
        "安装前请在 Steam 库 → 游戏属性 → 语言中先把游戏语言设为与补丁一致的语系；"
        "装错语系导致文字异常时，用 Steam「验证游戏文件完整性」还原后重装正确语系补丁。",
    ]
    if game["install_mode"] == "wizard":
        if ext_of(game["links"]["sc"]) == ".exe":
            notes.append("安装方式：官网要求直接运行 exe 安装向导，程序下载后弹窗确认启动，"
                         "请在向导里把目标目录设为界面显示的「安装目录」。")
        else:
            notes.append(
                "安装方式：官网要求运行包内安装向导。程序只负责下载与弹窗；"
                "zip/rar/7z 补丁包请在弹窗选「否」后，到 downloads/<APPID>/ 手动完整解压，"
                "再运行包内安装程序并选择 Steam 游戏目录。"
            )
    else:
        notes.append("安装方式：官网教程为解压后把包内文件全部覆盖到游戏目录，"
                     "本程序可直接自动完成解压、备份与回滚。")
    if game["links"].get("baidu"):
        notes.append(
            "百度网盘备用已写入简体条目的 altUrls 末位兜底；网盘链接不是直链，程序无法自动下载，"
            "请在网盘客户端手动下载后放到 downloads/<APPID>/ 或填写 localFile 再安装："
            f"\n  · {game['links']['baidu']}"
        )
    else:
        notes.append("本作品官网未提供网盘备用地址。")
    if game["links"].get("sc") == game["links"].get("tc"):
        notes.append("注意：该作品官网的简体与繁體中文共用一个补丁包（包内含多语系），"
                     "两个条目的下载地址相同，任选其一安装即可，无需重复安装。")
    if game["update_date"]:
        notes.append(f"官网标注的补丁教程更新日期：{game['update_date']}。")
    notes.append("Steam 版本更新后补丁通常会失效，出现异常时请重新下载最新版补丁再覆盖一次。")

    return {
        "appid": game["appid"],
        "name": unescape(game["title_cn"]),
        "notes": "\n".join(notes),
        "patches": patches,
    }


def main() -> None:
    games = json.loads(SRC.read_text(encoding="utf-8"))
    report: dict = {
        "source": SOURCE_URL,
        "config_rule": "一个 APPID 一份配置；简繁作为两个互斥补丁条目收录在同一份配置里",
        "created": [], "skipped": [], "warnings": [], "types": {},
    }

    for g in games:
        missing = [lang for key, _pid, _label, lang in LANGS if not g["links"].get(key)]
        if missing:
            report["skipped"].append({"appid": g["appid"], "title": g["title_cn"],
                                      "reason": f"缺少 {'/'.join(missing)} 链接"})
            continue
        path = CONFIG / f"{g['appid']}.json"
        if path.exists():
            report["skipped"].append({"appid": g["appid"], "title": g["title_cn"],
                                      "reason": "配置已存在，未覆盖"})
            continue

        cfg = build_config(g)
        type_reasons = [p.pop("_type_reason") for p in cfg["patches"]]
        path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # exe 同级的 config/ 是程序实际读取的目录，同步一份
        dest = DIST_CONFIG / path.name
        if DIST_CONFIG.exists() and not dest.exists():
            shutil.copy2(path, dest)

        report["created"].append({
            "appid": g["appid"], "name": cfg["name"], "title_tw": g["title_tw"],
            "title_en": g["title_en"], "developer": g["developer"],
            "file": str(path.relative_to(ROOT)).replace("\\", "/"),
            "patches": [{"id": p["id"], "name": p["name"], "type": p["type"],
                         "version": p["version"], "url": p["url"],
                         "altUrls": p["altUrls"]} for p in cfg["patches"]],
            "install_mode": g["install_mode"],
            "same_package": g["links"]["sc"] == g["links"]["tc"],
        })
        report["types"].setdefault(g["install_mode"], []).append(g["appid"])
        if any("内含安装向导" in r for r in type_reasons):
            report["warnings"].append({
                "appid": g["appid"], "title": g["title_cn"],
                "reason": "补丁为压缩包但内含安装向导，已标为 installer，需用户手动解压运行",
            })

    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"created={len(report['created'])} patches={2 * len(report['created'])} "
          f"skipped={len(report['skipped'])} -> {REPORT}")


if __name__ == "__main__":
    main()
