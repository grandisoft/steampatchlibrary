"""按本项目配置规则，为 trails-game.com 两个补充补丁页生成配置。

输入：tools/trails_extra_raw.json（trails_extra_scrape.py 产出）
输出：config/<APPID>.json × 3，并同步到 dist/config/<APPID>.json
      tools/trails_extra_gen_report.json

规则（对齐 config/538680、1668510、251150、943089356）：
  · 一个 APPID 一份 JSON，中文名在前 + 英文原名括号
  · 两页都只有「百度网盘文件夹 + OneDrive 整包备用」，没有单文件直链
    → category=language / type=archive / url=百度网盘分享页 / altUrls=[]
    → 一张卡片对应一个压缩包，用户手动下载后「选择文件并安装」
  · OneDrive 是整包备用网页，不是同内容直链，只写进 notes，不进 altUrls
  · 东京迷城用真实 Steam APPID 587260；零/碧欢乐百氏 PC 版不在 Steam 发行，
    用内部占位 ID + notes 里的 installDir 提示，绝不追加到 Steam NISA 版
    1668510 / 1668520（那是 zero.exe / ao.exe 的另一套游戏）
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "tools" / "trails_extra_raw.json"
CONFIG_DIR = ROOT / "config"
DIST_DIR = ROOT / "dist" / "config"
REPORT = ROOT / "tools" / "trails_extra_gen_report.json"

BAIDU_HINT = ("网盘分发、无直链：请先「复制链接并打开网盘」在网盘客户端下载"
              "对应压缩包，再点本卡片的「选择文件并安装」选中它。")

# 文案依据两个页面正文（tools/trails_*_body.txt）逐条整理。
TOKYO_STEPS = [
    {
        "key": "step0",
        "name": "STEP-0 1号升级补丁（可选：仅非最新版需要）",
        "desc": ("在网盘下载【STEP0】1号升级补丁（在 20180228 前最初版本基础上安装），"
                 "解压后运行 Setup 安装，安装路径要选到游戏自身目录为止，点 Install 按指示完成。"
                 "从 Steam/GOG 购买下载并已更新到最新版本的游戏不需要这一步。"),
        "post": ("本包是官方升级补丁，程序只负责解压，请手动运行解压出来的 Setup 完成安装；"
                 "若游戏已是平台最新版，请整步跳过，直接从 STEP-1 开始。"),
    },
    {
        "key": "step1",
        "name": "STEP-1 通用中文视频补丁",
        "desc": ("下载「【STEP1】通用中文视频补丁」，复制到游戏安装目录下（含 Tokyo Xanadu.exe），"
                 "解压到当前位置；提示重复文件请选择覆盖。"),
        "post": "完成后继续安装 STEP-2（通用中文图片包）。",
    },
    {
        "key": "step2",
        "name": "STEP-2 通用中文图片包",
        "desc": ("下载「【STEP2】通用中文图片包」，同样复制到游戏安装目录解压覆盖。"
                 "解压后游戏目录下会出现很多 pkg 后缀的图片文件包，属于打补丁的正常情况；"
                 "目前图片均基于 PS4 版本的繁体中文制作。"),
        "post": "完成后继续安装 STEP-3（通用中文文本包）。",
    },
    {
        "key": "step3",
        "name": "STEP-3 通用中文文本包（简体 / 繁体二选一）",
        "desc": ("按简体/繁体需求下载「【STEP3】通用中文文本包」，复制到游戏目录解压覆盖。"
                 "两个版本：繁中版完全按主机最新补丁版本、不作翻译和图片修正；"
                 "繁转简字库版把繁体文本转为简体显示，统一了 FALCOM 前作简体版出现过的名词，"
                 "按简繁语言习惯调整并修正明显错误。"),
        "post": "完成后继续安装 STEP-4（中文主程序），并按自己的平台选包。",
    },
    {
        "key": "step4",
        "name": "STEP-4 中文主程序（Steam 包 / GOG 包二选一）",
        "desc": ("按游戏版本下载「【STEP4】中文主程序」，复制到游戏目录解压覆盖："
                 "Steam 版用 Steam 程序包，GOG 版用 GOG 程序包。"
                 "装完后必须在平台里把游戏默认语言设为日文 / Japanese"
                 "（补丁基于日文版汉化，不设置会因文本顺序问题在游戏中崩溃）。"),
        "post": ("主程序装好后，只有 Steam 版 21:9 带鱼屏用户才需要继续"
                 " STEP-4可选 超宽屏测试版；其余玩家到此完成，"
                 "请按运行设置把平台语言设为 Japanese 后再启动游戏。"),
    },
    {
        "key": "step4w",
        "name": "STEP-4可选 21:9 超宽屏测试版（仅 Steam 版带鱼屏）",
        "desc": ("Steam 正版 21:9 带鱼屏用户才需要：下载「【STEP4可选】Steam正版中文主程序"
                 "21×9超宽屏测试版」，打开压缩包，把对应自己显示器分辨率的主程序拖到游戏路径下，"
                 "并在那里直接双击运行该超宽屏主程序，在游戏里设置最接近的分辨率"
                 "（如 1920×1080 / 2560×1440）。"),
        "post": "",
    },
]

TOKYO_SETUP = (
    "Steam 版：库中 Tokyo Xanadu eX+ 右键 → 属性 → 语言 → Japanese 并关闭；"
    "GOG 版在平台界面做类似设置。补丁基于日文版汉化，不设为日文会在游戏中因文本顺序问题崩溃。"
    "运行 Steam 版游戏时请先确保客户端处于打开状态。"
)


def pc_steps(tag: str, cn_short: str, folder: str, exe: str, voice: str) -> list[dict]:
    return [
        {
            "key": "voice1",
            "name": f"语音补丁1 · 语音文件 + 可切换进化版BGM（{tag}）",
            "desc": (f"在网盘下载【{tag}-语音补丁1】{cn_short}简体PC 语音补丁语音文件"
                     "+可切换的进化版BGM。页面要求三个包都下载到同一个「非游戏安装目录」的文件夹里；"
                     f"这是第 1 个包，必须先解压它，后两个包依次解压覆盖到同一位置，"
                     f"才能合并出 {folder} 文件夹。"),
            "post": f"继续下载并按顺序安装语音补丁2（其它程序和资源优化文件），三个包缺一不可。",
        },
        {
            "key": "voice2",
            "name": f"语音补丁2 · 其它程序与资源优化文件（{tag}）",
            "desc": (f"下载【{tag}-语音补丁2】{cn_short}简体PC 语音补丁需要的其它程序和资源优化文件，"
                     "解压到与补丁1 相同的位置，提示有重复文件请选择覆盖。"),
            "post": "继续按顺序安装语音补丁3（程序+脚本）。",
        },
        {
            "key": "voice3",
            "name": f"语音补丁3 · 程序 + 脚本（{tag}）",
            "desc": (f"下载【{tag}-语音补丁3】{cn_short}简体PC 语音补丁程序+脚本，"
                     f"同样解压覆盖到同一位置。三个包合并后应得到 {folder} 文件夹；"
                     f"页面要求把 {folder} 内全部文件复制到含 {exe} 的游戏目录并覆盖。"
                     "本程序会自动解压到游戏目录（安装前备份、支持回滚），"
                     f"若解压后游戏目录里出现了 {folder} 文件夹，请手动把里面的全部文件"
                     "移动到游戏根目录后再继续。"),
            "post": "",
        },
    ]


def build_tokyo_notes(meta: dict, game: dict) -> str:
    return "\n".join([
        f"{game['name_cn']}（{game['name_en']}）Steam / GOG 版简体中文汉化补丁，"
        "来自 trails-game.com「东京迷城 – 汉化补丁」页面。",
        f"来源文章：{meta['source']}（发布 {meta['date_published']}，"
        f"最后更新 {meta['date_modified']}，原作者 {meta['original_author']}）。",
        "",
        "【适用版本】",
        "目前游戏可在 Steam 或 GOG 购买，搜索关键字 Tokyo Xanadu；本补丁基于日文版游戏汉化，"
        "Steam 版与 GOG 版共用 STEP-1～3，STEP-4 中文主程序需按平台分别选包。",
        "从 Steam/GOG 购买下载并已更新到最新版本的游戏不需要 STEP-0（1 号升级补丁只给 "
        "2018-02-28 前的最初版本用）。云豹发行的官方繁体中文版不适用本补丁。",
        "",
        "【资源地址】",
        f"百度网盘：{meta['baidu_url']}　提取码：{meta['baidu_code']}",
        f"OneDrive 备用（可能更新不及时）：{meta['onedrive_url']}",
        f"网盘内本作目录：{game['netdisk_dir']}",
        f"Steam 安装目录（页面示例）：{game['steam_dir']}",
        f"游戏目录判据：目录下应有 {game['game_exe']}；单独安装的请按自己的路径定位。",
        "",
        "【安装方式】",
        "补丁以网盘文件夹分发，没有单文件直链，程序无法自动下载。点卡片上的「复制链接并打开网盘」，"
        "进入上面的本作目录，按 STEP 编号下载对应压缩包；然后按 STEP-0 → 1 → 2 → 3 → 4 顺序，"
        "依次点各卡片的「选择文件并安装」选中刚下载的压缩包，"
        "程序会解压覆盖到游戏目录（安装前自动备份，支持回滚）。",
        "STEP 顺序不能颠倒，每个包都要解压到游戏根目录并覆盖；简体 / 繁体在 STEP-3 里二选一，"
        "STEP-4 按 Steam / GOG 平台二选一，标为「可选」的包按页面条件跳过即可。",
        "STEP-0 特殊：这是官方 1 号升级补丁，解压后需手动运行包内 Setup 完成安装"
        "（程序只负责解压，不会代点安装向导），安装路径要选到游戏自身目录为止。",
        "",
        "【运行设置】",
        TOKYO_SETUP,
        "21:9 带鱼屏（仅 Steam 版）：STEP-4 可选包内按分辨率提供多个主程序，"
        "把对应自己显示器的那个拖到游戏路径下后直接双击运行它，"
        "并在游戏里设置最接近的分辨率（如 1920×1080 / 2560×1440）。",
        "",
        "【游戏更新后】",
        "在平台里重新验证游戏完整性，恢复到原版最新版本，等汉化补丁适配后重新按顺序打一遍"
        "（STEP-1 没有变化时通常只需从 STEP-2 开始重打）。GOG 版请自行探索对应操作。",
        "",
        "【本作注意事项】",
        "· 全部安装完成后，下载和拷贝的原始压缩包均可删除。",
        "· 图片均基于 PS4 版繁体中文制作；STEP-2 装完后游戏目录出现很多 pkg 后缀图片文件包属正常现象。",
        "· STEP-3 两个版本：繁中版完全按主机最新补丁版本、不作翻译与图片修正；"
        "繁转简字库版把繁体转简体显示，统一系列前作名词、按简繁习惯调整并修正明显错误。",
        "",
        meta["copyright"] + "。",
    ])


def build_pc_notes(meta: dict, game: dict) -> str:
    folder = game["patch_folder"]
    exe = game["game_exe"]
    voice = game["voice_exe"]
    is_zero = folder == "ed_zero"
    tag = "零轨" if is_zero else "碧轨"
    cn_short = "零之轨迹" if is_zero else "碧之轨迹"
    other_id = "1668510" if is_zero else "1668520"
    other_en = "Trails from Zero" if is_zero else "Trails to Azure"
    other_exe = "zero.exe" if is_zero else "ao.exe"

    lines = [
        f"{game['name_cn']}（Joyo / WEGAME / 方块平台）剧情语音补丁与素材、BUG、文本优化整合包，"
        "来自 trails-game.com「零/碧之轨迹 – 语音补丁」页面。",
        f"来源文章：{meta['source']}（发布 {meta['date_published']}，"
        f"最后更新 {meta['date_modified']}，原作者 {meta['original_author']}）。",
        "",
        "【重要：适用版本】",
        f"本页补丁只适用于欢乐百氏代理的简体中文 PC 版（Joyo 平台、WEGAME、方块平台，"
        f"含早期实体/数字版），游戏目录里的主程序是 {exe}，打补丁后启动 {voice}。",
        f"这是一套非 Steam 版游戏：它不是 Steam 版 NISA《{other_en}》"
        f"（APPID {other_id}，主程序 {other_exe}）的补丁——"
        "那款在项目里有独立配置，请勿混用。",
        "本补丁也不是汉化补丁：游戏本体已是简体中文版，它增加 PSV 进化版剧情语音、"
        "可切换进化版 BGM，并对素材、BUG、文本做了优化。",
        "",
        "【内部占位 APPID / 游戏目录】",
        f"欢乐百氏 PC 版不在 Steam 发行，没有真实 Steam APPID，本文件按项目规则使用内部占位 ID "
        f"{game['appid']}。补丁下载与安装不受影响，但程序无法通过 Steam 自动定位游戏目录："
        "请在本工具里手动指定游戏目录，或在配置里填写 installDir（绝对路径），"
        "或把文件名与 appid 一起改成你能识别的标识。",
        f"查找游戏目录：方块平台左侧「我的游戏」→ 右键《{cn_short}》→「安装目录」；"
        "刚装完游戏务必先重启方块平台，否则打开的会是平台自己的目录而不是游戏目录。"
        f"也可以用 Everything 全盘搜索 {exe} 定位。",
        "",
        "【资源地址】",
        f"百度网盘：{meta['baidu_url']}　提取码：{meta['baidu_code']}",
        f"OneDrive 备用（可能更新不及时）：{meta['onedrive_url']}",
        f"网盘内检索：页面未给固定子目录名，按包名【{tag}-语音补丁1】/【{tag}-语音补丁2】/"
        f"【{tag}-语音补丁3】筛选三个压缩包。",
        "",
        "【安装方式】",
        "页面要求三个压缩包下载到同一个「非游戏安装目录」的文件夹，依次解压到当前位置"
        f"（后两个包提示重复时选覆盖），合并出 {folder} 文件夹，再把 {folder} 内全部文件"
        f"复制到含 {exe} 的游戏目录并覆盖。",
        "本程序一张卡片对应一个压缩包：按「语音补丁1 → 2 → 3」顺序，"
        "每张卡片先「复制链接并打开网盘」下载，再点「选择文件并安装」选中该包，"
        "程序会解压覆盖到游戏目录（安装前自动备份，支持回滚）。顺序不能颠倒，三个包都要装。",
        f"若解压后游戏目录里出现了一个 {folder} 文件夹（说明压缩包顶层目录未被剥离），"
        f"请手动把该文件夹内的全部文件移动到游戏根目录（与 {exe} 同级）再继续；"
        "也可以完全按页面手动方式操作，不使用本程序的自动解压。",
        "",
        "【装完后的手动步骤（程序不会代做）】",
        "1. 高分辨率且 Win10/Win8/8.1 默认 DPI 不是 100% 时，双击游戏目录里"
        "「运行该文件修复系统运行游戏时的HIDPI兼容性(Win10和Win8).cmd」，"
        "否则窗口会被系统缩放、又卡又模糊。",
        "2. 运行游戏目录下的 Config.exe 设置分辨率等，设完关闭。",
        f"3. 关闭平台（Joyo / WeGame / 方块平台），直接双击 {voice} 开始游戏；"
        "不要通过平台运行游戏和设置程序，平台内存保护会让打了语音补丁的游戏无法正常运行。",
        "4. 进入游戏后观察左上角是否显示「语音补丁」字样。",
    ]
    if is_zero:
        lines += [
            "",
            "【存档兼容】",
            "旧版存档在游戏目录 savedata 下是 SAV0001（四位数）格式，与本补丁不兼容："
            "需运行游戏目录下「升级零之轨迹1.00版下的存档为1.01版.cmd」，"
            "按提示与「存档编号转换方法.png」示例手动升级；SAV00001（五位数）为新版，兼容。",
        ]
    lines += [
        "",
        "【可选组件】",
        "· 左上角没有「语音补丁」提示：下载【语音无效修复方法测试】"
        "游戏开始时左上没有显示语音补丁提示请解压本包运行后重启.zip，"
        "解压后运行「请运行我.bat」，用户账户控制选是，完成后重启再试；"
        "仍无效只能当无语音版游玩，修复程序原始文件可删除。",
        "· 游戏中按主键盘（非小键盘）的 0 切换自动对话播放状态，默认不启用，"
        "自动对话会按说话与文字长度自动播放。",
        "· 双击游戏目录里「一键转换游戏音乐为xxx」可切换为 PSV 版背景音乐。",
        f"· 扩充包3（{'零轨为 Reshade 抗锯齿、ScrollLock 控制开关' if is_zero else '碧轨为 FXAA 抗锯齿'}）："
        f"把压缩包内全部文件拖到含 {voice} 的游戏目录即可，进游戏自动启用抗锯齿"
        f"{'，可按 ScrollLock 关闭' if is_zero else ''}。修改字体或按键提示的扩充包用法相同。",
    ]
    if not is_zero:
        lines.append(
            "· 双显卡电脑不要使用扩充包3，否则游戏会默认以集成/核心显卡运行而变卡，"
            "推荐直接在显卡控制面板里为游戏设置抗锯齿。"
        )
    lines += ["", meta["copyright"] + "。"]
    return "\n".join(lines)


def build_patch(meta: dict, game: dict, prefix: str, step: dict,
                version: str, is_last: bool, last_note: str) -> dict:
    post = step["post"]
    if is_last and last_note:
        post = (post + "\n" if post else "") + last_note
    return {
        "id": f"{prefix}-{step['key']}",
        "name": step["name"],
        "category": "language",
        "type": "archive",
        "url": meta["baidu_url"],
        "altUrls": [],
        "localFile": "",
        "version": version,
        "description": step["desc"] + " " + BAIDU_HINT,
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
    pages = raw["pages"]
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    rows = []

    for game in raw["games"]:
        key = game["key"]
        appid = game["appid"]
        meta = pages[game["page"]]
        version = meta["date_modified"].replace("-", "")
        cfg_path = CONFIG_DIR / f"{appid}.json"

        if cfg_path.is_file():
            old = cfg_path.read_text(encoding="utf-8")
            if meta["source"] not in old:
                rows.append({"appid": appid, "status": "skipped",
                             "reason": "配置已存在且不是本脚本生成，未覆盖"})
                print(f"跳过 {appid}：已存在非本脚本生成的配置")
                continue

        if key == "tokyo":
            name = f"{game['name_cn']}（{game['name_en']}）"
            notes = build_tokyo_notes(meta, game)
            steps = TOKYO_STEPS
            prefix = "xanadu"
            last_note = ("全部 STEP 装完后请注意运行设置：\n" + TOKYO_SETUP
                         + "\n装完后下载和拷贝的原始压缩包均可删除。")
        else:
            tag = "零轨" if game["patch_folder"] == "ed_zero" else "碧轨"
            cn_short = "零之轨迹" if tag == "零轨" else "碧之轨迹"
            name = f"{game['name_cn']}（{game['name_en'].split(' (')[0]} · 非 Steam）"
            notes = build_pc_notes(meta, game)
            steps = pc_steps(tag, cn_short, game["patch_folder"],
                             game["game_exe"], game["voice_exe"])
            prefix = "zero-pc" if tag == "零轨" else "ao-pc"
            last_note = (
                f"三个包都装完后还必须手动完成：DPI 不是 100% 时运行"
                "「运行该文件修复系统运行游戏时的HIDPI兼容性(Win10和Win8).cmd」；"
                "运行 Config.exe 设置分辨率；关闭平台后直接运行 "
                f"{game['voice_exe']} 开始游戏（不要通过平台启动）；"
                "进游戏确认左上角显示「语音补丁」。"
            )

        patches = [build_patch(meta, game, prefix, st, version,
                               i == len(steps) - 1, last_note)
                   for i, st in enumerate(steps)]
        cfg = {
            "appid": appid,
            "name": name,
            "installDir": "",
            "notes": notes,
            "patches": patches,
        }
        text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
        cfg_path.write_text(text, encoding="utf-8")
        dist_path = DIST_DIR / f"{appid}.json"
        dist_path.write_text(text, encoding="utf-8")
        rows.append({
            "appid": appid,
            "name": name,
            "appid_kind": game["appid_kind"],
            "appid_note": game["appid_note"],
            "source": meta["source"],
            "status": "written",
            "patch_count": len(patches),
            "patch_ids": [p["id"] for p in patches],
            "version": version,
            "url": patches[0]["url"],
            "notes_lines": len(notes.split("\n")),
            "synced": dist_path.read_bytes() == cfg_path.read_bytes(),
        })
        print(f"生成 {cfg_path.relative_to(ROOT)} | {name} | {len(patches)} 个条目")

    report = {
        "sources": {k: v["source"] for k, v in pages.items()},
        "date_modified": {k: v["date_modified"] for k, v in pages.items()},
        "baidu_url": pages["tokyo"]["baidu_url"],
        "baidu_code": pages["tokyo"]["baidu_code"],
        "onedrive_url": pages["tokyo"]["onedrive_url"],
        "configs": rows,
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"写出 {REPORT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
