"""为 WASABI Entertainment 官网的 R18 追加补丁生成配置。

只处理官网确实提供补丁 zip 直链的游戏；只有「Steam 免费 DLC」提示图、
官网没有补丁包的作品不生成配置（本库只收录补丁 / 增量包）。

按项目既定口径：已有同名 / 同 APPID 配置一律跳过，不改动现有文件。

用法：
    python tools/wasabi_gen_configs.py --dry-run
    python tools/wasabi_gen_configs.py
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GAMES = ROOT / "tools" / "wasabi_games.json"
CONFIG = ROOT / "config"
DIST_CONFIG = ROOT / "dist" / "config"
OUT = ROOT / "tools" / "wasabi_gen_report.json"

SOURCE = "https://wasabi.sub.jp/"
HOWTO = "https://wasabi.sub.jp/how/"


def build_notes(g: dict) -> str:
    aliases = []
    if g["en"] and g["en"] != g["name"]:
        aliases.append(f"英文名：{g['en']}")
    if g["jp"]:
        aliases.append(f"日文名：{g['jp']}")
    alias_text = ("\n" + "；".join(aliases) + "。") if aliases else ""
    return (
        f"官方 R18 追加补丁来源：WASABI Entertainment 官网（{SOURCE}），"
        f"安装说明 {HOWTO}。Steam 本体 APPID {g['appid']}。"
        f"{alias_text}\n"
        "Steam 版本体为全年龄内容，R18 部分由官网另发的追加补丁安装；"
        "本条目是增量补丁包，不是游戏本体或完整整合包。\n"
        "安装方式：官网要求先把补丁 zip 完整解压，再运行包内的 exe 安装程序，"
        "在向导里粘贴 Steam 游戏安装目录（Steam 库 → 右键游戏 → 属性 → "
        "已安装文件 → 浏览，复制资源管理器地址栏路径）。\n"
        "程序只负责下载与弹窗提示：请在「安装包已就绪」弹窗里选「否」，"
        "然后到 downloads/<APPID>/ 手动完整解压 zip 并运行包内安装程序，"
        "切勿把压缩包内容直接覆盖进游戏目录。\n"
        "若安装器找不到游戏路径，可在本配置里手动填写 installDir 指定游戏目录。\n"
        "游戏本体在 Steam 更新后补丁可能失效，出现异常时请重新下载官网最新补丁再装一次。"
    )


def build_patch(g: dict, url: str) -> dict:
    return {
        "id": "wasabi-r18-patch",
        "name": "R18 追加补丁（官网 ZIP 安装包）",
        "category": "r18",
        "type": "installer",
        "url": url,
        "altUrls": [],
        "localFile": "",
        "version": "",
        "description": (
            f"WASABI Entertainment 官网提供的《{g['name']}》R18 追加补丁（ZIP 安装包）。"
            "按安装包处理，程序只负责下载：请手动完整解压 zip，运行包内 exe 安装向导，"
            "并选择/粘贴 Steam 游戏安装目录。不要把压缩包内容直接覆盖进游戏目录。"
            "官网直链，厂商来源。"
        ),
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "cert": "vendor",
        "verified": False,
        "postNote": "手动解压 zip 并运行包内安装程序，选择 Steam 游戏目录",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只预演，不写文件")
    args = ap.parse_args()

    data = json.loads(GAMES.read_text(encoding="utf-8"))
    skipped, created, no_patch = [], [], []
    for g in data["games"]:
        urls = g["patch_urls"]
        if not urls:
            no_patch.append({
                "appid": g["appid"], "name": g["name"],
                "reason": "官网仅提供 Steam 免费 DLC 提示，无补丁包",
                "steam_dlc_only": g["steam_dlc_only"],
            })
            continue
        appid = g["appid"]
        target = CONFIG / f"{appid}.json"
        if target.is_file():
            skipped.append({"appid": appid, "name": g["name"], "reason": "配置已存在"})
            continue
        cfg = {
            "appid": appid,
            "name": g["name"],
            "installDir": "",
            "notes": build_notes(g),
            "patches": [build_patch(g, u) for u in urls],
        }
        created.append({"appid": appid, "name": g["name"],
                        "url": urls[0], "cfg": cfg,
                        "en": g["en"], "jp": g["jp"]})

    print(f"页面游戏 {data['count']} 款 → 新增 {len(created)} / "
          f"跳过已有 {len(skipped)} / 无补丁包 {len(no_patch)}")
    for c in created:
        print(f"  + {c['appid']}  {c['name'][:30]:32s}  {c['url'].split('/')[-1]}")
    if skipped:
        print("  跳过：", ", ".join(f"{s['appid']}({s['reason']})" for s in skipped))

    if not args.dry_run:
        for c in created:
            text = json.dumps(c["cfg"], ensure_ascii=False, indent=2) + "\n"
            (CONFIG / f"{c['appid']}.json").write_text(text, encoding="utf-8")
            (DIST_CONFIG / f"{c['appid']}.json").write_text(text, encoding="utf-8")
        print(f"==> 已写入 config/ 与 dist/config/ 各 {len(created)} 份")

    report = {
        "source": SOURCE,
        "count_on_page": data["count"],
        "created": [
            {k: v for k, v in c.items() if k != "cfg"} for c in created
        ],
        "skipped": skipped,
        "no_patch": no_patch,
    }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"==> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
