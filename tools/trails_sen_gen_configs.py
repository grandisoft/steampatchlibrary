"""按本项目配置规则，为 trails-game.com 闪轨/创轨汉化补丁页生成配置。

输入：tools/trails_sen_raw.json（trails_sen_scrape.py 产出）
输出：config/<APPID>.json × 5，并同步到 dist/config/<APPID>.json
      tools/trails_sen_gen_report.json

规则（对齐 config/251150、251290、1668510、1668520）：
  · 一个 APPID 一份 JSON，中文名在前 + 英文原名括号
  · 补丁全部是「网盘文件夹 + 多包按顺序解压覆盖」，没有单文件直链
    → category=language / type=archive / url=百度网盘分享页 / altUrls=[]
    → 一张卡片对应一个 STEP 压缩包，用户手动下载后「选择文件并安装」
  · OneDrive 是整包备用网页，不是同内容直链，只写进 notes，不进 altUrls
  · 来源、适用版本、STEP 顺序、语言设置、已知问题写进 notes / postNote
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "tools" / "trails_sen_raw.json"
CONFIG_DIR = ROOT / "config"
DIST_DIR = ROOT / "dist" / "config"
REPORT = ROOT / "tools" / "trails_sen_gen_report.json"

# 每个游戏的 STEP 卡片定义。文案依据页面正文（tools/trails_sen_raw.json 的 lines）整理。
SPECS: dict[str, dict] = {
    "538680": {
        "prefix": "sen1",
        "steps": [
            {
                "key": "step0",
                "name": "STEP-0 官方升级底包（可选：仅非 Steam 最新版需要）",
                "desc": "若游戏是从 Steam 购买并已更新到最新版本，本步可跳过。否则在网盘下载【STEP-0】闪之轨迹Steam PC版汉化整合测试补丁基础包（官方升级补丁部分），复制到游戏目录后解压到当前位置并覆盖。",
                "post": "Steam 正版且已是最新版的话请直接跳过这一包，从 STEP-1 开始安装。",
            },
            {
                "key": "step1",
                "name": "STEP-1 中文视频补丁",
                "desc": "按简体/繁体需求下载【STEP-1】闪之轨迹Steam PC版汉化整合测试补丁基础包（中文视频部分），复制到游戏目录解压覆盖。",
                "post": "完成后继续安装 STEP-2（程序与文本汉化补丁）。",
            },
            {
                "key": "step2",
                "name": "STEP-2 程序与文本汉化补丁",
                "desc": "下载【STEP-2】闪之轨迹Steam PC版程序和文本汉化测试补丁并覆盖。包内有多个文本版本：PSV 原版文本（不推荐、PC 上易卡死）；基于简体的修正文本（默认繁转简优化字库，一般玩家推荐）；技能译名优化版（译名严格统一，另有繁转简字库版与 PS4 原版繁中字库版）。",
                "post": "完成后继续安装 STEP-3（图片汉化补丁）。",
            },
            {
                "key": "step3",
                "name": "STEP-3 图片汉化补丁（含可选高清 / Reshade）",
                "desc": "下载【STEP-3】闪之轨迹Steam PC版图片汉化补丁测试版并覆盖。低配选 PS3 繁中原版图片优化版；中配（建议固态）选准高清重制版（简/繁）；高配选完全高清重制版（简/繁，需 Win10、固态与中高性能独显）。还可选装【STEP-3-Win10高配机器额外可选增强包】Reshade 特效增强，用同样方式解压覆盖。该包体积大且持续更新，后续只需下载增量升级包覆盖一次。",
                "post": "",
            },
        ],
        "setup": "运行游戏前请确保 Steam 客户端处于打开状态；在配置工具里把文本语言设为 English、语音设为 Japanese（补丁基于英文版汉化，设成 Japanese 文本会无法用中文字库运行）。",
        "extra": [
            "闪之轨迹I 的补丁全部装完后，下载和拷贝的原始压缩包均可删除。",
        ],
        "issues": [
            "闪I/闪II 部分剧情有小概率卡死，可尝试加速键，仍不行就暂时切到日文版过剧情。",
            "闪I/闪II 高清补丁高配版使用 SpecialK 插件，可能内存泄漏越玩越卡，建议多存档、卡时重启游戏。",
        ],
    },
    "748490": {
        "prefix": "sen2",
        "steps": [
            {
                "key": "step0",
                "name": "STEP-0 官方升级底包（可选：仅非 Steam 最新版需要）",
                "desc": "若游戏是从 Steam 购买并已更新到最新版本，本步可跳过。否则下载【STEP-0】闪之轨迹2蒸汽PC版最新更新资源包（官方升级补丁部分），复制到游戏目录解压覆盖。游戏目录含 Sen2Launcher.exe。",
                "post": "Steam 正版且已是最新版的话请直接跳过这一包，从 STEP-1 开始安装。",
            },
            {
                "key": "step1",
                "name": "STEP-1 中文视频补丁",
                "desc": "按简体/繁体需求下载【STEP-1】闪之轨迹2蒸汽PC版中文视频测试补丁，复制到游戏目录解压覆盖。",
                "post": "完成后继续安装 STEP-2（程序与文本汉化补丁）。",
            },
            {
                "key": "step2",
                "name": "STEP-2 程序与文本汉化补丁",
                "desc": "下载【STEP-2】闪之轨迹2蒸汽PC版程序和文本汉化补丁测试版并覆盖。文本版本区别同闪I：PSV 原版文本不推荐；基于简体的修正文本（默认繁转简字库，一般玩家推荐）；技能译名优化版，另有繁转简字库版与 PS4 原版繁中字库版。",
                "post": "完成后继续安装 STEP-3（图片汉化补丁）。",
            },
            {
                "key": "step3",
                "name": "STEP-3 图片汉化补丁（含可选高清 / Reshade）",
                "desc": "下载【STEP-3】闪之轨迹2蒸汽PC版图片汉化补丁测试版并覆盖。低配选 PS3 繁中原版优化版；中配选准高清重制版（简/繁）；高配选完全高清重制版（简/繁，需 Win10 + 固态 + 独显）。可选装【STEP-3-Win10高配机器额外可选增强包】Reshade 特效增强。后续更新只需增量升级包覆盖一次。",
                "post": "",
            },
        ],
        "setup": "运行游戏前请确保 Steam 客户端处于打开状态；在配置工具里把文本语言设为 English、语音设为 Japanese（补丁基于英文版汉化）。",
        "extra": [
            "闪之轨迹II 的补丁全部装完后，下载和拷贝的原始压缩包均可删除。",
        ],
        "issues": [
            "闪I/闪II 部分剧情有小概率卡死，可尝试加速键，仍不行就暂时切到日文版过剧情。",
            "闪I/闪II 高清补丁高配版使用 SpecialK 插件，可能内存泄漏越玩越卡，建议多存档、卡时重启游戏。",
        ],
    },
    "991270": {
        "prefix": "sen3",
        "steps": [
            {
                "key": "step1",
                "name": "STEP-1 中文视频补丁（繁体）",
                "desc": "先在 Steam 把游戏更新到最新版（页面 STEP-0 要求，无补丁文件；否则 DLC 可能无效）。再下载【STEP-1-繁体】闪之轨迹3蒸汽PC版中文视频测试补丁，复制到游戏目录解压覆盖。",
                "post": "完成后继续安装 STEP-2（文本汉化补丁体验版）；以后每次游戏更新后都要重打 STEP-2 与 STEP-3。",
            },
            {
                "key": "step2",
                "name": "STEP-2 文本汉化补丁（体验版）",
                "desc": "下载【STEP-2】闪之轨迹3蒸汽PC版文本汉化补丁体验版并覆盖。两个版本：基于繁体原版文本及字库修正（几乎不修正、可能有小瑕疵）；基于简体的修正文本+技能译名优化+仿 PS4 繁转简高清字库（简体玩家推荐）。",
                "post": "完成后继续安装 STEP-3（图片汉化补丁体验版）。",
            },
            {
                "key": "step3",
                "name": "STEP-3 图片汉化补丁（体验版）",
                "desc": "下载【STEP-3】闪之轨迹3蒸汽PC版图片汉化补丁体验版并覆盖。图片分 PS4 原版繁中版与简体化重 P 版；简体化进度较慢，混搭包里除基本界面和卡牌教程外多数仍是繁体原版，帮助手册图片也尚未按 PC 版格式重做。",
                "post": "",
            },
        ],
        "setup": "页面标注为「汉化体验版」。运行游戏前请确保 Steam 客户端处于打开状态；配置工具里文本语言请选日语 / Japanese（本补丁基于日文版汉化，选其他语言无法用中文字库运行）。游戏每次更新后需重新按顺序安装 STEP-2 与 STEP-3。",
        "extra": [],
        "issues": [
            "无法启动时请确认正版与版本正确（闪III 需 NISA 版），并安装完整的最新版游戏与运行库；可运行设置工具尝试降低分辨率。",
        ],
    },
    "1198090": {
        "prefix": "sen4",
        "steps": [
            {
                "key": "step0",
                "name": "STEP-0 底包（必装）",
                "desc": "页面要求先装步骤 0 底包，把压缩包复制到游戏目录（含 Sen4Launcher.exe）后解压到当前位置并覆盖。简体用户之后再装 STEP-2；需要繁体中文则还要装 STEP-1。",
                "post": "按顺序继续安装 STEP-2（需要繁体中文的话先装 STEP-1）。顺序不能颠倒。",
            },
            {
                "key": "step1",
                "name": "STEP-1 繁体中文包（可选）",
                "desc": "只有想体验繁体中文版原版与 MOD 时才需要：装完 STEP-0 后解压步骤 1 包覆盖，再装 STEP-2。简体用户可跳过本包。MOD 功能参考页面里的「闪之轨迹4难度MOD」文档。",
                "post": "完成后继续安装 STEP-2 更新包。",
            },
            {
                "key": "step2",
                "name": "STEP-2 更新包（必装，顺序不能错）",
                "desc": "最后解压步骤 2 更新包并覆盖到游戏根目录，完成安装。整合包可让原版、简体中文汉化版、简体中文汉化 MOD 版并存。",
                "post": "",
            },
        ],
        "setup": "想正常获得 Steam 成就：在 Steam 库点「启动游戏」→ 选「启动控制器布局工具」自动打开 Launcher，文本选 English（简中原版，ed8_4_CN.exe）或日文（简中 MOD 版，ed8_4_CN_MO.exe）；MOD 版改过游戏数据，部分成就可能无法达成。直接手动开 Launcher 或 exe 可能无法关联 Steam，不计游戏时长与成就。",
        "extra": [
            "警告：MOD 版与汉化原版使用不同的启动器和数据内容，开新档后切换版本游玩会导致断章无法使用黎恩武器的 BUG 死档，开始新周目前请先选定启动器。",
            "只适用于 Steam NIS 美版闪之轨迹4；云豹版不通用（装了也无法使用相克版 MOD 功能）。",
            "资源仍在测试阶段，虽然目前未见闪退，仍建议多存档；可用游戏自动存档恢复。",
        ],
        "issues": [
            "闪之轨迹4 MOD 可能存在未知 BUG，反馈邮箱见来源页面。",
        ],
    },
    "1668540": {
        "prefix": "reverie",
        "steps": [
            {
                "key": "step0",
                "name": "STEP-0 升级补丁（可选：版本不确定时先装）",
                "desc": "不清楚手里的游戏是否最新版本时，先安装 STEP-0 升级补丁再装 STEP-1；Steam 正版 NISA 创之轨迹只要装 STEP-1 即可变中文版。",
                "post": "完成后继续安装 STEP-1 汉化补丁。",
            },
            {
                "key": "step1",
                "name": "STEP-1 汉化补丁（NISA 正版装这一个即可）",
                "desc": "下载【STEP-1】创之轨迹北美版蒸汽补丁（内测）里的汉化整合包，复制到游戏目录解压到当前位置并覆盖。页面 2022-08-13 起把汉化补丁与 MOD 整合成完整傻瓜包。",
                "post": "",
            },
        ],
        "setup": "本补丁只支持 NISA 版 Steam 创之轨迹，请勿打在云豹版本上。继承前作存档请放在 %UserProfile%\\Saved Games\\FALCOM 下，开局可继承 NISA 零/碧/闪3/闪4 存档饰品与闪4 通关奖励。",
        "extra": [
            "页面明确说明：本补丁仅提供百度网盘下载，暂无 OneDrive 版本。",
        ],
        "issues": [],
    },
}


def build_notes(meta: dict, game: dict, spec: dict) -> str:
    appid = game["appid"]
    lines: list[str] = []
    lines.append(
        f"{game['name_cn']}（{game['name_en']}）Steam 英文版简体/繁体中文汉化补丁，"
        "来自 trails-game.com「闪之轨迹I/II/III/IV/创之轨迹 – 汉化补丁」合集页。"
    )
    lines.append(
        f"来源文章：{meta['source']}（发布 {meta['date_published']}，最后更新 {meta['date_modified']}，原作者 {meta['original_author'] or '轨迹观察者'}）。"
    )
    lines.append("")
    lines.append("【适用版本】")
    lines.append(meta["applicability"] + "。")
    lines.append(
        "具体为 Xseed 发行的闪I/II、NISA 发行的闪III/IV 与创之轨迹（Steam 英文版，商店支持语言仅英/日/法）。"
        "闪I–IV 官方中文版已发售，Steam 搜索「闪之轨迹」或 Clouded Leopard 即可，建议优先购买中文版。"
    )
    lines.append("")
    lines.append("【资源地址】")
    lines.append(f"百度网盘：{meta['baidu_url']}　提取码：{meta['baidu_code']}")
    if appid == "1668540":
        lines.append("OneDrive：本补丁仅提供百度网盘下载，暂无 OneDrive 版本。")
    else:
        lines.append(f"OneDrive 备用（可能更新不及时）：{meta['onedrive_url']}")
    lines.append(f"网盘内本作目录：{game['netdisk_dir']}")
    if game["steam_dir"]:
        lines.append(f"Steam 安装目录（页面示例）：{game['steam_dir']}")
    lines.append("")
    lines.append("【安装方式】")
    lines.append(
        "补丁以网盘文件夹分发，没有单文件直链，程序无法自动下载。点卡片上的「复制链接并打开网盘」，"
        "在网盘里进入上面的本作目录，按简体/繁体与电脑配置需求下载对应的 STEP 压缩包；"
        "然后按 STEP 编号顺序，依次点各卡片的「选择文件并安装」选中刚下载的压缩包，"
        "程序会解压覆盖到游戏目录（安装前自动备份，支持回滚）。"
    )
    lines.append("STEP 顺序不能颠倒，每个包都要解压到游戏根目录并覆盖；标为「可选」的包按页面条件跳过即可。")
    lines.append(
        "游戏更新后：在 Steam 里右键游戏 → 属性 → 本地文件 → 验证游戏文件完整性还原原版，"
        "等补丁适配后重新按顺序打一遍（STEP-1 未变化时通常从 STEP-2 开始重打）。"
    )
    lines.append("")
    lines.append("【运行设置】")
    lines.append(spec["setup"])
    if spec["extra"]:
        lines.append("")
        lines.append("【本作注意事项】")
        lines.extend("· " + x for x in spec["extra"])
    issues = [
        "游戏无法启动：请确认正版、版本正确（闪I/II 为 Xseed，闪III/IV 为 NISA，云豹版无法使用），"
        "并安装完整的最新版游戏与运行库；可运行设置工具尝试降低分辨率启动。",
        "翻译仍有不少待修正的文字表达问题，反馈邮箱见来源页面。",
    ] + spec["issues"]
    if issues:
        lines.append("")
        lines.append("【已知问题】")
        lines.extend(f"{i}. {x}" for i, x in enumerate(issues, 1))
    lines.append("")
    lines.append(meta["copyright"] + "。")
    return "\n".join(lines)


def build_patch(meta: dict, game: dict, spec: dict, step: dict, is_last: bool) -> dict:
    desc = step["desc"]
    post = step["post"]
    if is_last:
        if post:
            post += "\n"
        post += "全部 STEP 装完后请注意运行设置：\n" + spec["setup"]
    return {
        "id": f"{spec['prefix']}-{step['key']}",
        "name": step["name"],
        "category": "language",
        "type": "archive",
        "url": meta["baidu_url"],
        "altUrls": [],
        "localFile": "",
        "version": meta["date_modified"].replace("-", ""),
        "description": (
            f"来源 {meta['source']} 的网盘目录「{game['netdisk_dir']}」。{desc}"
            " 网盘分发、无直链：请先「复制链接并打开网盘」在网盘客户端下载对应压缩包，"
            "再点本卡片的「选择文件并安装」选中它。"
        ),
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "postNote": post,
        "verified": False,
        "enabled": True,
    }


def main() -> None:
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    meta = raw["meta"]
    games = {g["appid"]: g for g in raw["games"]}
    if set(games) != set(SPECS):
        raise SystemExit(f"页面游戏与生成规则不一致：{sorted(games)} vs {sorted(SPECS)}")

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for appid, spec in SPECS.items():
        game = games[appid]
        cfg_path = CONFIG_DIR / f"{appid}.json"
        if cfg_path.is_file():
            old = cfg_path.read_text(encoding="utf-8")
            if meta["source"] not in old:
                rows.append({"appid": appid, "status": "skipped",
                             "reason": "配置已存在且不是本脚本生成，未覆盖"})
                print(f"跳过 {appid}：已存在非本脚本生成的配置")
                continue

        steps = spec["steps"]
        patches = [build_patch(meta, game, spec, st, i == len(steps) - 1)
                   for i, st in enumerate(steps)]
        cfg = {
            "appid": appid,
            "name": f"{game['name_cn']}（{game['name_en']}）",
            "installDir": "",
            "notes": build_notes(meta, game, spec),
            "patches": patches,
        }
        text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
        cfg_path.write_text(text, encoding="utf-8")
        dist_path = DIST_DIR / f"{appid}.json"
        dist_path.write_text(text, encoding="utf-8")
        rows.append({
            "appid": appid,
            "name": cfg["name"],
            "status": "written",
            "netdisk_dir": game["netdisk_dir"],
            "steam_dir": game["steam_dir"],
            "patch_count": len(patches),
            "patch_ids": [p["id"] for p in patches],
            "version": patches[0]["version"],
            "url": patches[0]["url"],
            "notes_lines": len(cfg["notes"].split("\n")),
            "synced": dist_path.read_bytes() == cfg_path.read_bytes(),
        })
        print(f"生成 {cfg_path.relative_to(ROOT)} | {cfg['name']} | {len(patches)} 个 STEP 条目")

    report = {
        "source": meta["source"],
        "title": meta["title"],
        "date_published": meta["date_published"],
        "date_modified": meta["date_modified"],
        "baidu_url": meta["baidu_url"],
        "baidu_code": meta["baidu_code"],
        "onedrive_url": meta["onedrive_url"],
        "appids": list(SPECS),
        "configs": rows,
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"写出 {REPORT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
