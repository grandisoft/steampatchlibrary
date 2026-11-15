"""把 Saikey Studios 官方补丁页收录成 config/<APPID>.json。

数据源：https://saikeystudios.com/sk-json/saikey/v1/patches?lang=zh-hans
（页面 https://saikeystudios.com/zh-hans/patches/ 的前端就是靠它渲染，
 缓存到 tools/saikey_raw.json；刷新用 tools/saikey_scrape.py）。

收录口径（2026-11-15，用户「加入这些，不要包含试玩补丁」）：
  * 只收 direct_patch_links 里 platform=Steam / source.kind=steam 的正式补丁；
    demo_patch_url（Steam Demo Patch）、dlsite_patches、platform=Mod、
    is_upcoming 一律不收。
  * APPID 优先取 steam_page_url，并与每条补丁的 source.appId 交叉核对；
    站点偶尔漏填商店链接（如 124943 莉丝缇与勃奇诺村），此时若所有补丁的
    source.appId 一致，就用该值并记入报告（已用 Steam appdetails 二次核对）。
  * 补丁页是「浏览器里选语言 → 站点脚本现场组装 ZIP」的分发方式，没有长期
    有效的静态直链（底层是 R2 上 15 分钟过期的签名分块），因此 url 写官网
    下载页，靠 src/netdisk.py::PROVIDERS 走手动流程：复制并打开下载页 →
    用户下载 ZIP → 卡片「选择文件并安装」。
  * 下载物是 ZIP，里面是 .exe 安装向导（官方安装指南要求选与 Steam 属性
    相同的语言），所以按项目「脚本安装型」配方：type=archive + target 子目录
    + stripRoot:false + backup:false + postNote 提示手动运行安装器。
  * 站点把这类补丁标为「去码补丁 / Uncensor Patch」，统一 category=r18；
    官网来源打 cert=vendor。
  * 同一游戏多个语言各有独立下载点时拆成独立条目；一个下载点覆盖多语
    （contentLanguages 多个）时合成一条「多语通用」。

可重复运行：每次先移除目标 APPID 里旧的 saikey-* 补丁，再按当前数据重建。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RAW = HERE / "saikey_raw.json"
REPORT = HERE / "saikey_gen_report.json"
CONFIG_DIR = ROOT / "config"
SITE = "https://saikeystudios.com"
PATCH_PAGE = f"{SITE}/zh-hans/patches/"
PREFIX = "saikey-"

LANG_LABEL = {
    "English": "英文",
    "Japanese": "日文",
    "Korean": "韩文",
    "Simplified Chinese": "简体中文",
    "Traditional Chinese": "繁体中文",
    "Russian": "俄文",
    "Chinese (Simplified)": "简体中文",
    "Chinese (Traditional)": "繁体中文",
}
LANG_CODE = {
    "English": "en",
    "Japanese": "ja",
    "Korean": "ko",
    "Simplified Chinese": "zh-hans",
    "Traditional Chinese": "zh-hant",
    "Russian": "ru",
    "Chinese (Simplified)": "zh-hans",
    "Chinese (Traditional)": "zh-hant",
}
# contentLanguages 里是语言代码，lang_parts 要把它翻成中文说明
CODE_LABEL = {
    "en": "英文", "ja": "日文", "ko": "韩文",
    "zh-hans": "简体中文", "zh-hant": "繁体中文",
    "zh-cn": "简体中文", "zh-tw": "繁体中文",
    "ru": "俄文",
}

DOWNLOAD_NOTE = (
    "下载方式：Saikey Studios 官网补丁页没有静态直链，需要在浏览器里打开下载页、"
    "点「直接下载」并选择语言，由站点现场生成 ZIP。请点卡片上的"
    "「复制链接并打开下载页」，手动下载后点「选择文件并安装」。"
)
INSTALL_NOTE = (
    "ZIP 内是 .exe 安装向导，程序会把它解压到游戏目录下的独立子目录，"
    "不会覆盖游戏文件；请按下面的「安装完成后的下一步」手动运行安装器。"
)


def human_size(n: int) -> str:
    if not n or n <= 0:
        return ""
    if n >= 1024 ** 3:
        return f"约 {n / 1024 ** 3:.1f} GB"
    return f"约 {n / 1024 ** 2:.0f} MB"


def patch_page_url(raw_url: str) -> tuple[str, str]:
    """把 API 给的英文补丁页改写成中文页；同时返回产品编号。"""
    m = re.search(r"patch_product=(\d+)&patch_item=([0-9a-fA-F-]{36})", raw_url)
    if not m:
        return "", ""
    product_id, item_id = m.group(1), m.group(2)
    return f"{PATCH_PAGE}?patch_product={product_id}&patch_item={item_id}", product_id


def lang_parts(link: dict) -> tuple[str, str, bool]:
    """返回 (条目语言代码, 中文语言说明, 是否多语通用)。"""
    label = (link.get("language") or "").strip()
    langs = link.get("contentLanguages") or []
    if "," in label or len(langs) > 1:
        names = [CODE_LABEL.get(x, LANG_LABEL.get(x, x)) for x in langs]
        return "multi", "、".join(dict.fromkeys(names)), True
    code = LANG_CODE.get(label, re.sub(r"[^a-z0-9]+", "-", label.lower()) or "patch")
    return code, LANG_LABEL.get(label, label or "未标注"), False


def build_patch(link: dict, game: dict, appid: str, product_id: str, seq: int) -> dict | None:
    url, _ = patch_page_url(link.get("url") or "")
    if not url:
        return None
    code, lang_text, multi = lang_parts(link)
    updated = (link.get("updatedAt") or "").strip()
    size = (link.get("downloadSize") or {}).get("maxBytes") or 0
    size_text = human_size(int(size))
    pid = PREFIX + (code if multi else code) + (f"-{seq}" if seq > 1 else "")
    name = f"Saikey 官方 Steam 去码补丁 · {lang_text}"
    desc = [
        f"来源：Saikey Studios 官方补丁页 {PATCH_PAGE}（游戏页 {game.get('product_url') or ''}）。",
        f"站点把本补丁标为「Steam 去码补丁 / Uncensor Patch」，用于把 Steam 版恢复为完整成人内容；"
        f"按库内规则归类为 R18。",
        f"语言：{lang_text}；" + (f"体积 {size_text}；" if size_text else "")
        + (f"更新日期 {updated}。" if updated else ""),
        DOWNLOAD_NOTE,
        INSTALL_NOTE,
        "注意：在 Saikey Store 购买的游戏本体不需要本补丁；安装向导里请选择"
        "与 Steam 属性一致的语言，并把安装目录设为游戏根目录。",
    ]
    return {
        "id": pid,
        "name": name,
        "type": "archive",
        "category": "r18",
        "url": url,
        "altUrls": [],
        "localFile": "",
        "version": updated,
        "description": "".join(desc),
        "target": f"SaikeyPatch_{product_id}",
        "archiveFormat": "auto",
        "stripRoot": False,
        "backup": False,
        "postNote": (
            f"请打开游戏目录下的 SaikeyPatch_{product_id} 文件夹，运行其中的 .exe 安装程序；"
            "在补丁安装向导里选择与 Steam 属性相同的语言，安装目录选游戏根目录。"
            "完成后启动游戏，标题栏应出现 (Steam Patched Version)。"
        ),
        "cert": "vendor",
        "verified": False,
        "enabled": True,
        "needsProxy": False,
    }


def build_game(game: dict, appid: str, patches: list[dict],
               from_metadata: bool = False) -> dict:
    titles = (game.get("all_titles") or "").strip()
    id_note = (
        f"Steam APPID {appid}：站点漏填商店链接，取官方补丁元数据 source.appId，"
        "并用 Steam appdetails 核对游戏英文名一致。"
        if from_metadata else
        f"Steam APPID {appid} 由页面自带商店链接与补丁元数据双重确认。"
    )
    notes = [
        f"补丁来源：Saikey Studios 官方补丁页 {PATCH_PAGE}；"
        f"官方游戏页 {game.get('product_url') or ''}。",
        id_note + f"游戏名采用站点简体中文版名称（其它语言名：{titles}）。",
        "本页提供的「Steam 去码补丁 / Uncensor Patch」统一归类为 R18；"
        "按用户要求，Steam Demo Patch（试玩补丁）、DLsite 版补丁与模组均未收录。",
        DOWNLOAD_NOTE,
        INSTALL_NOTE,
    ]
    return {
        "appid": appid,
        "name": game.get("title") or titles.split(",")[0] or appid,
        "header": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
        "installDir": "",
        "notes": "\n".join(notes),
        "r18": False,
        "patches": patches,
    }


def main() -> int:
    data = json.loads(RAW.read_text(encoding="utf-8"))
    existing_files = {f.stem for f in CONFIG_DIR.glob("[0-9]*.json")}
    # 现有全部下载 URL，用于「链接重复不收」判定
    existing_urls: set[str] = set()
    for f in CONFIG_DIR.glob("[0-9]*.json"):
        try:
            old = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for p in old.get("patches", []):
            # 本脚本上一轮生成的条目属于「重建」，不能把自家链接算成重复来源
            if str(p.get("id", "")).startswith(PREFIX):
                continue
            if p.get("url"):
                existing_urls.add(p["url"])
            existing_urls.update(p.get("altUrls") or [])

    report: dict[str, list] = {
        "created": [], "appended": [], "skipped_demo_only": [],
        "skipped_appid_missing": [], "skipped_appid_mismatch": [],
        "skipped_duplicate_url": [], "skipped_upcoming": [],
        "skipped_non_steam_link": [], "skipped_bad_url": [],
        "appid_from_metadata": [], "demo_excluded": [],
    }
    planned: dict[str, dict] = {}

    for game in data:
        title = game.get("title") or ""
        steam_url = game.get("steam_page_url") or ""
        links = [
            p for p in (game.get("direct_patch_links") or [])
            if p.get("platform") == "Steam"
            and (p.get("source") or {}).get("kind") == "steam"
        ]
        if game.get("demo_patch_url"):
            report["demo_excluded"].append({
                "id": game.get("id"), "name": title,
                "has_steam_patch": bool(links),
                "reason": "试玩补丁下载点未收录",
            })
        m = re.search(r"/app/(\d+)", steam_url)
        appid = m.group(1) if m else ""
        from_metadata = False
        if not appid and links:
            meta_ids = {str((p.get("source") or {}).get("appId")) for p in links}
            meta_ids.discard("None")
            if len(meta_ids) == 1 and next(iter(meta_ids)).isdigit():
                appid = next(iter(meta_ids))
                from_metadata = True
                report["appid_from_metadata"].append({
                    "id": game.get("id"), "name": title, "appid": appid,
                    "reason": "站点缺商店链接，取官方补丁元数据 source.appId",
                })
        if not links:
            report["skipped_demo_only"].append({
                "id": game.get("id"), "name": title, "appid": appid,
                "reason": "没有正式 Steam 补丁" + ("（只有试玩补丁）" if game.get("demo_patch_url") else ""),
            })
            continue
        if not appid:
            report["skipped_appid_missing"].append({"id": game.get("id"), "name": title})
            continue
        if game.get("is_upcoming"):
            report["skipped_upcoming"].append({"id": game.get("id"), "name": title, "appid": appid})
            continue
        if any(str((p.get("source") or {}).get("appId")) != appid for p in links):
            report["skipped_appid_mismatch"].append({"id": game.get("id"), "name": title, "appid": appid})
            continue

        non_steam = len((game.get("direct_patch_links") or [])) - len(links)
        if non_steam:
            report["skipped_non_steam_link"].append(
                {"id": game.get("id"), "name": title, "appid": appid, "count": non_steam})

        patches: list[dict] = []
        seen_codes: set[str] = set()
        for link in links:
            url, product_id = patch_page_url(link.get("url") or "")
            if not url:
                report["skipped_bad_url"].append({"id": game.get("id"), "name": title, "url": link.get("url")})
                continue
            if url in existing_urls:
                report["skipped_duplicate_url"].append({"appid": appid, "url": url})
                continue
            code, _, _ = lang_parts(link)
            seq = 1
            while f"{PREFIX}{code}" + (f"-{seq}" if seq > 1 else "") in seen_codes:
                seq += 1
            seen_codes.add(f"{PREFIX}{code}" + (f"-{seq}" if seq > 1 else ""))
            patch = build_patch(link, game, appid, product_id, seq)
            if patch:
                patches.append(patch)
        if patches:
            planned[appid] = build_game(game, appid, patches, from_metadata)

    for appid, new_cfg in planned.items():
        path = CONFIG_DIR / f"{appid}.json"
        if appid in existing_files:
            old = json.loads(path.read_text(encoding="utf-8"))
            kept = [p for p in old.get("patches", []) if not str(p.get("id", "")).startswith(PREFIX)]
            old["patches"] = kept + new_cfg["patches"]
            # 只在原本没有来源说明时补一条，避免覆盖既有 notes
            if "Saikey" not in (old.get("notes") or ""):
                old["notes"] = (old.get("notes", "").rstrip() + "\n\n" + new_cfg["notes"]).strip()
            path.write_text(json.dumps(old, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            report["appended"].append({"appid": appid, "name": new_cfg["name"],
                                      "patches": len(new_cfg["patches"]), "kept": len(kept)})
        else:
            path.write_text(json.dumps(new_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            report["created"].append({"appid": appid, "name": new_cfg["name"],
                                     "patches": len(new_cfg["patches"])})

    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    total = sum(len(c["patches"]) for c in planned.values())
    print(f"新建配置 {len(report['created'])} 份 / 追加 {len(report['appended'])} 份，共 {total} 个补丁条目")
    for key, items in report.items():
        if key not in ("created", "appended") and items:
            print(f"  {key}: {len(items)}")
    print(f"报告 -> {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
