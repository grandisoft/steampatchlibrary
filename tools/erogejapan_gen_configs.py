"""按 SteamPatchLibrary 配置规则生成 Eroge Japan 官方 R18 补丁配置。

输入：
  tools/erogejapan_raw.json        18 款结构化数据
  tools/erogejapan_links.json      29 条官网 ZIP 直链探测结果
  tools/erogejapan_zip_probe.json  ZIP 内部结构抽样（判定 archive / installer）

输出：
  config/<APPID>.json + dist/config/<APPID>.json
  tools/erogejapan_gen_report.json

规则要点：
  * 一个 APPID 一份配置；只补缺失的，不改动已有配置（项目默认口径）。
  * 补丁 category 一律 r18；顶层不设 r18（游戏本体是全年龄，R18 来自追加补丁）。
  * 主 url 用官网 /r18patch/*.zip 直链（29/29 实测 200 application/zip）。
  * 网盘分享页（MEGA / MediaFire / 百度 / 微云）不是直链，不写进 altUrls，
    只作为文字镜像清单放进 description / notes，避免程序把网页下载成补丁包。
  * 官网域名不在 VENDOR_HOSTS 里，因此每个条目显式 cert: vendor。
  * ZIP 内含安装向导（*_Installer.zip / Succubus_R18Patch_*.zip）→ type=installer；
    纯文件覆盖包（多语系 *_Patch_SC.zip、Manager_R18Patch_*.zip）→ type=archive。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
CONFIG = ROOT / "config"
DIST_CONFIG = ROOT / "dist" / "config"
RAW = TOOLS / "erogejapan_raw.json"
LINKS = TOOLS / "erogejapan_links.json"
ZIP_PROBE = TOOLS / "erogejapan_zip_probe.json"
REPORT = TOOLS / "erogejapan_gen_report.json"

LIST_URL = "https://erogejapan.com/zh-Hans/patch/"

# 官网三步安装说明（解压 ZIP → 双击安装程序 → 点击应用补丁）+ ZIP 内含 exe 的追加包
INSTALLER_SLUGS = {
    "trap_yuri_tempest", "sinisistar2", "dysthanasia", "womb_defence_force",
    "trap_yuri_garden", "witchs_rhythm_puzzle", "demon-sword-incubus",
    "isekai_succubus", "trap_genesis", "sod_sh", "slave_princess_sarah",
    "trap_legend", "trap_shrine",
}
# 官网只说「请阅读下载文件中附带的说明」，ZIP 内为数据/配置文件，无安装向导
ARCHIVE_SLUGS = {
    "manager_can_be_tough", "sfv_ce", "strip_fighter_zero_r18_patch",
    "studios_fighters_r18_patch", "gamble_fight_plus",
}

# 多语系页面：四种语言各自一个 ZIP，互斥，只勾选一个
LANG_GROUPS = [
    ("简体中文", "sc", "简体中文"),
    ("繁體中文", "tc", "繁體中文"),
    ("English", "en", "英文"),
    ("日本語", "jp", "日文"),
]

MIRROR_LABEL = {
    "mega": "MEGA", "mediafire": "MediaFire", "baidu": "百度网盘",
    "weiyun": "腾讯微云", "erogejapan": "Eroge Japan 官网直链",
}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def human_size(n: int) -> str:
    if not n:
        return ""
    if n >= 1024 ** 3:
        return f"约 {n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"约 {n / 1024 ** 2:.1f} MB"
    return f"约 {n / 1024:.0f} KB"


def clean_sentence(text: str) -> str:
    """去掉官网文本自带的句末标点，避免拼接后出现「。。」。"""
    return (text or "").strip().rstrip("。.；;")


def mirror_lines(mirrors: list[dict], skip_url: str) -> list[str]:
    out = []
    for m in mirrors:
        if m["url"] == skip_url:
            continue
        label = MIRROR_LABEL.get(m["mirror"], m["name"] or m["mirror"] or "镜像")
        url = m["url"]
        extra = ""
        if m["mirror"] == "baidu":
            if "pwd=" in url:
                extra = "（提取码已拼在链接里）"
            elif m.get("code"):
                url = url + ("&" if "?" in url else "?") + "pwd=" + m["code"]
                extra = f"（已补上官网标注的提取码 {m['code']}）"
        out.append(f"  · {label}：{url}{extra}")
    return out


def build_game_notes(g: dict, patch_count: int, is_multi: bool, patch_type: str) -> str:
    name = g["card_name"]
    version = g["version"] or g["card_version"] or "未标注"
    date = g["release_date"] or "未标注"
    steps = clean_sentence(" → ".join(g["install_steps"])) if g["install_steps"] else (
        clean_sentence(g["install_text"].split(" <div")[0]) or "请阅读下载文件中附带的说明")
    version_line = f"官网版本：{version}；发布日期：{date}"
    version_line += "；官网标注「Steam 版专用」。" if g["steam_only"] else "。"
    lines = [
        f"官方 R18 补丁来源：Eroge Japan 官网补丁列表 {LIST_URL}；本作补丁详情页：{g['patch_url']}。",
        f"Steam 本体 APPID：{g['appid']}。Steam 版为全年龄内容，成人内容需安装官网另发的 R18 追加补丁；"
        "本配置收录的是追加补丁，不是游戏本体或完整整合包。",
        version_line,
        f"官网安装方法：{steps}。",
    ]
    if g["download_note"]:
        lines.append(f"官网下载提示：{clean_sentence(g['download_note'])}。")
    if patch_type == "installer":
        lines.append(
            "本补丁 ZIP 内含安装向导，按安装包（type=installer）处理：程序只负责下载与弹窗，"
            "请在「安装包已就绪」弹窗里选「否」，然后到 downloads/<APPID>/ 手动完整解压 ZIP，"
            "运行包内安装程序并在向导里选择 Steam 游戏安装目录；切勿把压缩包内容直接覆盖进游戏目录。"
        )
    else:
        lines.append(
            "本补丁 ZIP 是纯文件覆盖包（数据 / 配置 / 说明文件，无安装向导），按压缩包（type=archive）处理："
            "程序会解压并覆盖到 Steam 游戏目录，覆盖前自动备份原文件，可用「回滚」还原。"
            "安装后请阅读包内附带的说明（补丁说明（必读）.pdf / png 等）。"
        )
    if is_multi:
        lines.append(
            "官网按 English / 日本語 / 简体中文 / 繁體中文 分别提供补丁包，内容互不相同；"
            "本配置收录全部四个版本，四者互斥，请只勾选其中一个安装。"
        )
    kinds = sorted({MIRROR_LABEL.get(m["mirror"], m["name"] or "网盘")
                    for mirrors in g["files"].values() for m in mirrors
                    if m["mirror"] != "erogejapan"})
    mirror_names = " / ".join(kinds) if kinds else "网盘"
    lines.append(
        f"官网同页还提供 {mirror_names} 镜像（官网标注「内容均相同」），"
        "但这些都是网盘分享页而非直链，程序不会自动下载；本配置主地址一律使用官网 ZIP 直链，"
        "镜像地址逐条写在各补丁的 description 里，需要时请在浏览器手动下载后放到 "
        "downloads/<APPID>/ 或填写 localFile 再安装。"
        "若安装器 / 程序找不到游戏路径，可在本配置里手动填写 installDir 指定游戏目录。"
    )
    if g["gog_url"]:
        lines.append(
            f"持有 GOG 版的玩家请改用 GOG 上的 UNRATED DLC：{g['gog_url']}，不要用本补丁。"
        )
    if g["warning_main"]:
        lines.append(f"官网成人内容警告：{g['warning_main']}")
    lines.append(
        "Steam 游戏本体更新后补丁通常会失效，出现异常时请到官网重新下载最新版补丁再装一次。"
    )
    return "\n".join(lines)


def build_patch(g: dict, group: str, mirrors: list[dict], primary: dict,
                patch_type: str, lang_code: str, lang_label: str,
                size_hint: str) -> dict:
    slug_id = g["slug"].replace("_", "-").replace(" ", "-")
    pid = f"ej-r18-{slug_id}" + (f"-{lang_code}" if lang_code else "")
    ver = (g["version"] or g["card_version"] or "").replace("Ver.", "").strip()
    name = g["card_name"]
    variant_desc = f"{lang_label}版 " if lang_label else ""
    ver_tag = f" v{ver}" if ver else ""
    if lang_label:
        title = f"R18 追加补丁{ver_tag}（{lang_label}版 · 官网 ZIP）"
    else:
        title = f"R18 追加补丁{ver_tag}（官网 ZIP）"

    alt_text = mirror_lines(mirrors, primary["url"])
    mirror_block = ("\n官网备用镜像（网盘分享页，非直链，程序不自动下载）：\n"
                    + "\n".join(alt_text)) if alt_text else ""

    if patch_type == "installer":
        desc = (
            f"Eroge Japan 官网提供的《{name}》{variant_desc}R18 追加补丁"
            f"（{ver or '官网未标注版本号'}，ZIP 安装包{('，' + size_hint) if size_hint else ''}）。"
            "官网直链，厂商来源。ZIP 内含官方安装向导：请在「安装包已就绪」弹窗里选「否」，"
            "到 downloads/<APPID>/ 手动完整解压，再运行包内安装程序并选择 Steam 游戏安装目录，"
            "不要把压缩包内容直接覆盖进游戏目录。"
            + mirror_block
        )
        post_note = "在弹窗选「否」，手动完整解压 ZIP 并运行包内安装程序，选择 Steam 游戏目录"
    else:
        desc = (
            f"Eroge Japan 官网提供的《{name}》{variant_desc}R18 追加补丁"
            f"（{ver or '官网未标注版本号'}，ZIP 文件覆盖包{('，' + size_hint) if size_hint else ''}）。"
            "官网直链，厂商来源。ZIP 内为数据 / 配置 / 说明文件，无安装向导；"
            "程序会解压覆盖到 Steam 游戏目录并自动备份被覆盖的原文件，安装后请阅读包内说明。"
            + mirror_block
        )
        post_note = "覆盖后请阅读包内说明文件；Steam 更新游戏后需重新安装补丁"

    return {
        "id": pid,
        "name": title,
        "category": "r18",
        "type": patch_type,
        "url": primary["url"],
        "altUrls": [],
        "localFile": "",
        "version": ver,
        "description": desc,
        "target": "",
        "archiveFormat": "zip",
        "stripRoot": True,
        "backup": True,
        "cert": "vendor",
        "verified": False,
        "postNote": post_note,
        "enabled": True,
    }


def main() -> None:
    # --regenerate：只允许覆写「本脚本上一轮自己生成的」配置，用于修正文案；
    # 绝不会触碰库里其它配置，也不改变「只补缺失的」默认口径。
    regenerate = "--regenerate" in sys.argv
    own_appids: set[str] = set()
    if regenerate and REPORT.is_file():
        try:
            own_appids = {str(c["appid"]) for c in load_json(REPORT).get("configs", [])}
        except Exception:
            own_appids = set()

    data = load_json(RAW)
    link_data = load_json(LINKS)
    size_by_url = {r["url"]: r.get("content_length", 0)
                   for r in link_data.get("results", [])}
    link_ok = {r["url"] for r in link_data.get("results", []) if r.get("ok")}

    CONFIG.mkdir(parents=True, exist_ok=True)
    DIST_CONFIG.mkdir(parents=True, exist_ok=True)

    written: list[dict] = []
    skipped: list[dict] = []
    errors: list[str] = []

    for g in data["games"]:
        appid = g["appid"]
        target = CONFIG / f"{appid}.json"
        if target.exists() and not (regenerate and appid in own_appids):
            skipped.append({
                "appid": appid, "slug": g["slug"], "name": g["card_name"],
                "reason": "config/<APPID>.json 已存在，按默认口径只补缺失的、不改动现有文件",
                "existing_patch_url": g["patch_url"],
            })
            print(f"  跳过 {appid} {g['card_name']}（已有配置）", flush=True)
            continue

        if g["slug"] not in INSTALLER_SLUGS | ARCHIVE_SLUGS:
            errors.append(f"{g['slug']}: 未分类补丁类型")
            continue
        patch_type = "installer" if g["slug"] in INSTALLER_SLUGS else "archive"
        groups = g["files"]
        lang_keys = [k for k, _c, _l in LANG_GROUPS if k in groups]
        is_multi = len(lang_keys) >= 2

        if is_multi:
            selected = [(k, c, l) for k, c, l in LANG_GROUPS if k in groups]
        else:
            # 单包页面：取含官网直链的那个分组（通常是唯一分组 / PC）
            best = None
            for k, mirrors in groups.items():
                if any("erogejapan.com/r18patch/" in m["url"] for m in mirrors):
                    best = (k, mirrors)
                    break
            if best is None:
                errors.append(f"{g['slug']}: 没有官网 ZIP 直链，无法生成自动下载配置")
                skipped.append({
                    "appid": appid, "slug": g["slug"], "name": g["card_name"],
                    "reason": "官网只提供网盘镜像、无 ZIP 直链；按直链收录口径跳过",
                    "existing_patch_url": g["patch_url"],
                })
                continue
            selected = [(best[0], "", "")]

        patches = []
        for group, lang_code, lang_label in selected:
            mirrors = groups[group]
            primary = next((m for m in mirrors
                            if "erogejapan.com/r18patch/" in m["url"]), None)
            if primary is None:
                errors.append(f"{g['slug']}/{group}: 该分组缺官网 ZIP 直链")
                continue
            if primary["url"] not in link_ok:
                errors.append(f"{g['slug']}/{group}: 官网直链探测未通过 {primary['url']}")
            size_hint = human_size(size_by_url.get(primary["url"], 0))
            patches.append(build_patch(g, group, mirrors, primary, patch_type,
                                       lang_code, lang_label, size_hint))

        if not patches:
            continue

        cfg = {
            "appid": appid,
            "name": g["card_name"],
            "installDir": "",
            "notes": build_game_notes(g, len(patches), is_multi, patch_type),
            "patches": patches,
        }
        payload = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
        target.write_text(payload, encoding="utf-8")
        (DIST_CONFIG / f"{appid}.json").write_text(payload, encoding="utf-8")
        written.append({
            "appid": appid,
            "name": g["card_name"],
            "slug": g["slug"],
            "patch_url": g["patch_url"],
            "type": patch_type,
            "version": g["version"] or g["card_version"],
            "patch_count": len(patches),
            "urls": [p["url"] for p in patches],
        })
        print(f"  ✓ {appid} {g['card_name']}  {patch_type:<9} "
              f"{len(patches)} 条目", flush=True)

    report = {
        "source": LIST_URL,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_games": data["count"],
        "written_configs": len(written),
        "written_patches": sum(w["patch_count"] for w in written),
        "skipped": skipped,
        "errors": errors,
        "rules": {
            "only_missing": True,
            "category": "r18 (all patches)",
            "top_level_r18": False,
            "cert": "vendor (explicit; erogejapan.com not in VENDOR_HOSTS)",
            "primary_url": "erogejapan.com/r18patch/*.zip direct link",
            "netdisk_mirrors": "text only in notes/description, never in altUrls",
            "patch_type": "installer when ZIP contains an exe wizard; archive otherwise",
            "needsProxy": False,
        },
        "link_probe": {
            "total": link_data.get("total"), "ok": link_data.get("ok"),
            "failed": link_data.get("failed"),
        },
        "configs": written,
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n新增 {len(written)} 份配置 / {report['written_patches']} 个补丁条目；"
          f"跳过 {len(skipped)}；错误 {len(errors)}", flush=True)
    print(f"报告：{REPORT.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
