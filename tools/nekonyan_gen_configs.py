"""按 SteamPatchLibrary 配置规则收录 NekoNyan 官方 R18 补丁。

输入：tools/nekonyan_raw.json（Remix loaderData 解析结果）
      tools/nekonyan_links.json（43 条直链 HEAD 探测）
输出：config/<APPID>.json + dist/config/<APPID>.json
      tools/nekonyan_gen_report.json

用户口径（AskUserQuestion 选择）：「已有配置也追加官方条目」
  * 35 个 APPID：6 个新建配置，29 个已有配置只往 patches 数组末尾追加，
    原有补丁条目、name、notes、r18、header、installDir 等字段全部原样保留。
  * 只收录官网 Steam Patches 分区（42 条，全部 18+）。
    Stove Patches（韩文 Stove 商店专用、无 Steam APPID）与
    Update Patches（官网注明 NOT for the Steam version）不收录。
  * 3 条中文版补丁的官网链接是下载落地页，已解析成 down.appendingpulse.jp
    的真实 7z 直链作主 url；落地页 / Google Drive / Dropbox 分享页只作文字说明。
  * 发行商官网的安装说明是「解压 → 把文件全部复制到游戏安装目录 → 重启游戏」，
    因此一律 type=archive，程序自动解压覆盖并备份，可用「回滚」还原。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
CONFIG = ROOT / "config"
DIST_CONFIG = ROOT / "dist" / "config"
RAW = TOOLS / "nekonyan_raw.json"
LINKS = TOOLS / "nekonyan_links.json"
REPORT = TOOLS / "nekonyan_gen_report.json"

SITE = "https://patches.nekonyansoft.com/"

# 与同系列已有配置保持中文命名一致（Steam 中文名对 EXTRA2 缺失）
DISPLAY_NAME_OVERRIDE = {
    "2206340": "苍之彼方的四重奏 EXTRA2",
}

CJK = re.compile(r"[\u4e00-\u9fff]")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def archive_format(url: str) -> str:
    u = url.lower().split("?", 1)[0]
    if u.endswith(".rar"):
        return "rar"
    if u.endswith(".7z"):
        return "7z"
    if u.endswith(".zip"):
        return "zip"
    return "auto"


def version_of(url: str) -> str:
    stem = unquote(url.split("?", 1)[0].rstrip("/").split("/")[-1])
    m = re.search(r"(?:v|ver)?(\d+\.\d+(?:\.\d+)*)", stem, re.I)
    if m:
        return m.group(1)
    m = re.search(r"ver(\d+)", stem, re.I)
    return m.group(1) if m else ""


def classify(p: dict) -> tuple[str, str]:
    """返回 (变体标记, 补丁名基础文案)。"""
    n = p["source_name"]
    if "Lossless Voice" in n:
        return "voice", "官方无损语音补丁（Steam 版）"
    if p["is_portal"]:
        return "cn-extra", "国际中文版 R18 追加内容补丁（官方）"
    if ("(CN)" in n or re.search(r"\bCN\b", n)
            or re.search(r"-cn-|cn-r18", p["download"], re.I)
            or CJK.search(n)):
        return "cn", "官方 R18 追加补丁（国际中文版）"
    return "en", "官方 R18 追加补丁（Steam 版）"


def short_id(url: str, used: set[str]) -> str:
    stem = unquote(url.split("?", 1)[0].rstrip("/").split("/")[-1])
    stem = re.sub(r"\.(zip|7z|rar)+$", "", stem, flags=re.I)
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
    slug = slug[:44].strip("-") or "patch"
    pid = f"nn-r18-{slug}"
    if pid in used:
        i = 2
        while f"{pid}-{i}" in used:
            i += 1
        pid = f"{pid}-{i}"
    used.add(pid)
    return pid


def build_patch(p: dict, used: set[str]) -> dict:
    url = p["resolved_url"]
    variant, base_name = classify(p)
    ver = version_of(url)
    title = base_name + (f" v{ver}" if ver else "")

    extra_lines: list[str] = []
    if p["is_portal"] and p.get("portal"):
        portal = p["portal"]
        extra_lines.append(
            f"官网中文版落地页：{portal['portal_url']}（页面有年龄确认，"
            "配置里已改用解析出的真实 7z 直链，无需手动过页面）。"
        )
        for u in p.get("incremental_urls", []):
            extra_lines.append(
                f"仅装过旧版中文补丁的用户可改用增量包（内容不同，未写入 altUrls）：{u}"
            )
        for u in portal.get("mirror_urls", []):
            extra_lines.append(f"官网备用镜像（分享页，非直链，需手动下载）：{u}")
        if portal.get("portal_title"):
            extra_lines.append(f"官网页面标题：{portal['portal_title']}")

    blocks = [
        f"NekoNyan 官方 18+ 追加补丁，来源 {SITE}（Steam Patches 分区）；"
        f"官网条目名：{p['source_name']}。下载直链：{url}。",
        "Steam 版本体为全年龄内容，成人内容由发行商官方追加补丁安装；本条目是增量补丁，"
        "不是游戏本体或完整整合包。",
        "官网安装方式：把压缩包解压，将解压得到的全部文件复制到 Steam 游戏安装目录，"
        "然后重新启动游戏。程序按 type=archive 自动解压覆盖，覆盖前备份原文件，可用「回滚」还原。",
        "建议先把游戏更新到最新版本；安装额外内容后生成的存档可能与未安装补丁的版本不兼容。",
    ]
    if p.get("appid_corrected"):
        blocks.append(
            f"注意：官网该条目的 Steam 链接误写为 {p['appid_original']}，"
            f"已按 Steam 商店检索结果更正为真实 APPID {p['appid']}。"
        )
    blocks.extend(extra_lines)
    blocks.append("Steam 游戏本体更新后补丁可能失效，届时请到官网重新下载最新版补丁再覆盖一次。")

    return {
        "id": short_id(url, used),
        "name": title,
        "category": "r18",
        "type": "archive",
        "url": url,
        "altUrls": [],
        "localFile": "",
        "version": ver,
        "description": "\n".join(blocks),
        "target": "",
        "archiveFormat": archive_format(url),
        "stripRoot": True,
        "backup": True,
        "cert": "vendor",
        "verified": False,
        "postNote": "已解压覆盖到游戏目录；请先把游戏更新到最新版，安装后重新启动游戏。"
                    "存档可能与未安装补丁的版本不兼容",
        "enabled": True,
    }


def build_notes(appid: str, info: dict, count: int) -> str:
    zh, en = info.get("zh", ""), info.get("en", "")
    alias = "；英文名：" + en if en and en != zh else ""
    return "\n".join([
        f"官方 R18 补丁来源：NekoNyan Patches 官网 {SITE}（Steam Patches 分区）。",
        f"Steam 本体 APPID：{appid}{alias}。",
        "Steam 版为全年龄内容，成人内容由发行商官网另发的 18+ 追加补丁安装；"
        "本配置收录的是追加补丁，不是游戏本体或完整整合包。",
        "官方安装方式：把压缩包解压，将解压得到的全部文件复制到 Steam 游戏安装目录，"
        "然后重新启动游戏。程序按 type=archive 自动解压覆盖并备份原文件，可用「回滚」还原。",
        "建议先把游戏更新到最新版本；安装额外内容后生成的存档可能与未安装补丁的版本不兼容。",
        f"本配置共 {count} 个官方 R18 补丁条目；若同一游戏同时有英文版 / 国际中文版补丁，"
        "二者互斥，请只勾选与你所持版本一致的一个。",
        "官网同页另有 Stove Patches（韩文 Stove 商店专用，无 Steam APPID）与 "
        "Update Patches（官网明确注明 NOT for the Steam version），均不在本补丁库收录范围。",
        "若程序找不到游戏路径，可在本配置里手动填写 installDir 指定游戏目录。",
        "Steam 游戏本体更新后补丁可能失效，出现异常时请到官网重新下载最新版补丁再覆盖一次。",
    ])


def display_name(appid: str, info: dict) -> str:
    if appid in DISPLAY_NAME_OVERRIDE:
        return DISPLAY_NAME_OVERRIDE[appid]
    zh = (info.get("zh") or "").strip()
    if zh and CJK.search(zh):
        return zh
    return (info.get("en") or zh or f"APPID {appid}").strip()


def main() -> None:
    regenerate = "--regenerate" in sys.argv
    raw = load(RAW)
    links = load(LINKS)
    ok_urls = {r["url"] for r in links["results"] if r.get("ok")}
    patches = raw["patches"]
    names = raw["steam_names"]

    # 按 APPID 分组，保持官网顺序
    grouped: dict[str, list[dict]] = {}
    for p in patches:
        grouped.setdefault(p["appid"], []).append(p)

    # --regenerate 只允许重写本脚本上一轮处理过的 APPID，避免误伤其它配置
    own: set[str] = set()
    if regenerate and REPORT.is_file():
        try:
            own = {str(x["appid"]) for x in load(REPORT).get("configs", [])}
        except Exception:
            own = set()

    created, appended, skipped, errors = [], [], [], []
    for appid, items in sorted(grouped.items()):
        target = CONFIG / f"{appid}.json"
        exists = target.is_file()
        if exists and regenerate and appid not in own:
            skipped.append({"appid": appid, "reason": "非本脚本产物，--regenerate 跳过"})
            continue
        # 幂等：已存在的 URL 不再追加
        existing_urls: set[str] = set()
        used_ids: set[str] = set()
        cfg: dict = {}
        if exists:
            cfg = load(target)
            for old in cfg.get("patches", []):
                existing_urls.add(old.get("url", ""))
                used_ids.add(old.get("id", ""))
        fresh = []
        for p in items:
            url = p["resolved_url"]
            if url in existing_urls:
                continue
            if url not in ok_urls:
                errors.append(f"{appid}: 直链未通过探测 {url}")
            fresh.append(build_patch(p, used_ids))
            existing_urls.add(url)
        if not fresh:
            skipped.append({"appid": appid, "reason": "官方条目已全部存在，无需改动"})
            continue

        if not exists:
            info = names.get(appid, {})
            cfg = {
                "appid": appid,
                "name": display_name(appid, info),
                "installDir": "",
                "r18": False,
                "notes": build_notes(appid, info, len(fresh)),
                "patches": fresh,
            }
            created.append({"appid": appid, "name": cfg["name"],
                            "patch_count": len(fresh),
                            "urls": [x["url"] for x in fresh]})
        else:
            cfg["patches"] = list(cfg.get("patches", [])) + fresh
            appended.append({"appid": appid, "name": cfg.get("name", ""),
                             "added": len(fresh),
                             "total_patches": len(cfg["patches"]),
                             "urls": [x["url"] for x in fresh]})

        payload = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
        target.write_text(payload, encoding="utf-8")
        (DIST_CONFIG / f"{appid}.json").write_text(payload, encoding="utf-8")
        print(f"  {'追加' if exists else '新建'} {appid:<9} "
              f"{cfg.get('name','')[:26]:<28} +{len(fresh)} 条目", flush=True)

    report = {
        "source": SITE,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_patches": raw["patch_count"],
        "source_appids": raw["appid_count"],
        "mode": "已有配置追加官方条目 + 缺失配置新建",
        "created_configs": len(created),
        "appended_configs": len(appended),
        "added_patches": sum(x["patch_count"] for x in created)
                          + sum(x["added"] for x in appended),
        "skipped": skipped,
        "errors": errors,
        "appid_corrections": raw["appid_corrections"],
        "excluded_sections": raw["excluded_sections"],
        "link_probe": {"total": links["total"], "ok": links["ok"]},
        "rules": {
            "category": "r18 (all)",
            "type": "archive (发行商说明：解压并复制文件到游戏目录)",
            "cert": "vendor (cdn.nekonyansoft.com / down.appendingpulse.jp 不在 VENDOR_HOSTS)",
            "altUrls": [],
            "top_level_r18": False,
            "needsProxy": False,
            "preserve_existing": "原有补丁/notes/name/header/installDir/r18 全部不动",
        },
        "created": created,
        "appended": appended,
        "configs": [{"appid": x["appid"]} for x in created]
                   + [{"appid": x["appid"]} for x in appended],
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n新建 {len(created)} 份 / 追加 {len(appended)} 份 / "
          f"新增条目 {report['added_patches']} / 跳过 {len(skipped)} / 错误 {len(errors)}", flush=True)
    print(f"报告：{REPORT.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
