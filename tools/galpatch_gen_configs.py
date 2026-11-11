"""把 Visual Novel Patch Collections（galpatch-collection.pages.dev）里
「现有配置库还没有」的游戏加进 config/，并同步 dist/config/。

收录口径（用户选定「只补缺失的」）：
  * 已存在同名游戏的配置一律跳过，不改动任何现有文件（现有那批是 moyu.moe
    导入的同汉化组补丁，只是分发渠道不同，避免重复，也避免与并行写入冲突）；
  * 重复判定用「归一化中文名 + 日文原名」双向包含，能识别「宿星Girlfriend 2」
    与「宿星的女朋友2」这类译名差异；
  * 这批补丁在 VNDB→Steam 映射里查不到对应发行版，按项目既有规则
    （tools/kagura_gen_configs.py::synthetic_appid、config/943089356.json）
    生成 9 开头的稳定内部占位 ID，并在 notes 里写明需手动指定 installDir。

每个补丁显式 needsProxy: true —— 卡片标题旁显示蓝色地球徽标，
悬浮提示「可能需要代理网络」（archive.org 也在 PROXY_HOSTS 里，显式写更稳妥）。

用法：
    python tools/galpatch_gen_configs.py --dry-run
    python tools/galpatch_gen_configs.py
输出：config/<appid>.json、dist/config/<appid>.json、tools/galpatch_gen_report.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "tools" / "galpatch_raw.json"
CONFIG = ROOT / "config"
DIST = ROOT / "dist" / "config"
REPORT = ROOT / "tools" / "galpatch_gen_report.json"

SOURCE = "https://galpatch-collection.pages.dev/galgame-patch-collections/"
UPLOADS = "https://archive.org/details/@vn_patch?tab=uploads"


def norm(s: str) -> str:
    """NFKC + 只保留字母/数字/汉字/假名，用于跨译名比对。"""
    s = unicodedata.normalize("NFKC", s or "").lower()
    return "".join(
        ch for ch in s
        if ch.isalnum() or "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff"
    )


def synthetic_appid(title_en: str, title_cn: str) -> str:
    """与 tools/kagura_gen_configs.py 完全一致的稳定 9 位内部占位 ID。"""
    h = hashlib.sha256((title_en + "|" + title_cn).encode("utf-8")).hexdigest()
    return "9" + str(int(h[:12], 16) % 100_000_000).zfill(8)


def load_existing() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for p in sorted(CONFIG.glob("*.json")):
        if p.stem.startswith("_"):
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out[p.stem] = (str(d.get("name", "")), norm(json.dumps(d, ensure_ascii=False)))
    return out


def find_duplicates(g: dict, existing: dict[str, tuple[str, str]]) -> list[str]:
    cj, jj = norm(g["chs"]), norm(g["jpn"])
    hits: list[str] = []
    for appid, (_name, blob) in existing.items():
        if (cj and cj in blob) or (jj and jj in blob):
            hits.append(appid)
    return sorted(hits)


def display_name(g: dict) -> str:
    return g["chs"] if g["chs"] == g["jpn"] else f"{g['chs']}（{g['jpn']}）"


def build_notes(g: dict, appid: str) -> str:
    lines = [
        f"来源：Visual Novel Patch Collections（{SOURCE}）→ Internet Archive 的 @vn_patch 存档（{UPLOADS}）。",
        f"原作：{g['jpn']}／制作社 {g['production']}；汉化：{g['group']}。",
        "",
        "【下载方式】补丁 URL 是 archive.org 的条目详情页，不是补丁直链。程序会自动读取该条目的"
        "文件清单并挑选补丁包直链下载；若自动选中的不是你要的文件，可在页面 "
        "DOWNLOAD OPTIONS → SHOW ALL 里查看真实文件名，把本补丁的 url 改成 "
        f"https://archive.org/download/{g['item']}/<文件名> 即可。也可点「复制链接并打开下载页」"
        f"手动下载，把文件放到 downloads/{appid}/ 后再点「选择文件并安装」。",
        "",
        "【可能需要代理网络】archive.org 属海外站点，直连可能打不开或下载失败；"
        "卡片标题旁的蓝色地球徽标即为此提示，请在设置里开启代理后重试。",
        "",
        "【适用范围】本补丁面向日文原版（PC 光盘／DLsite 版），Steam 或其他平台的"
        "移植版、HD Remake、全年齢版不保证适用；安装前请自行确认游戏本体版本。",
        "",
        "【内部占位 ID】未能确认该游戏的真实 Steam APPID（VNDB→Steam 发行版映射无对应），"
        "本文件使用 9 开头的内部占位 ID，因此不会自动定位游戏目录、也没有 Steam 头图。"
        "请在配置里填写 installDir，或在设置里手动指定游戏安装目录。",
        "",
        "【安装】解压后把包内文件覆盖到游戏根目录，覆盖前程序会自动备份，可用「回滚」还原；"
        "游戏更新或重装后可能需要重新打补丁。第三方非官方汉化，不显示认证徽标。",
    ]
    if g.get("note"):
        lines += ["", f"【合集页备注】{g['note']}"]
    return "\n".join(lines)


def build_patch(g: dict) -> dict:
    desc = (
        f"{g['chs']}（{g['jpn']}，制作社 {g['production']}）的简体中文汉化补丁，"
        f"由 {g['group']} 制作，Internet Archive 存档页：{g['url']}。"
        "程序会自动解析该条目的文件清单并挑选补丁包直链；若选错文件，"
        "可在页面 DOWNLOAD OPTIONS → SHOW ALL 里查看真实文件名后把 url 改成单文件直链。"
        "解压后覆盖到游戏目录，覆盖前自动备份。archive.org 属海外站点，可能需要代理网络。"
    )
    if g.get("note"):
        desc += f" 合集页注明：{g['note']}。"
    return {
        "id": f"galpatch-{g['slug']}",
        "name": f"{g['group']} 简体中文汉化补丁",
        "category": "language",
        "type": "archive",
        "url": g["url"],
        "altUrls": [],
        "localFile": "",
        "version": "",
        "description": desc,
        "target": "",
        "archiveFormat": "auto",
        "stripRoot": True,
        "backup": True,
        "postNote": (
            "补丁已解压覆盖到游戏目录。若游戏仍显示日文，请确认补丁面向的版本与游戏本体一致"
            "（本补丁面向日文原版），并检查是否需要以日语区域／转区环境运行。"
            "建议先备份存档；游戏更新后需重新打补丁。"
        ),
        "verified": False,
        "enabled": True,
        "needsProxy": True,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="生成 galpatch-collection 缺失游戏配置")
    ap.add_argument("--dry-run", action="store_true", help="只报告，不写文件")
    args = ap.parse_args()

    raw = json.loads(RAW.read_text(encoding="utf-8"))
    existing = load_existing()
    # 重复判定只针对原有配置：本批次新条目不能参与，否则短名（如
    # 「絆きらめく恋いろは」）会被同批次的长名（「－椿恋歌－」）误判为已存在。
    baseline = dict(existing)
    used = set(existing)

    skipped: list[dict] = []
    created: list[dict] = []
    for g in raw["games"]:
        dups = find_duplicates(g, baseline)
        if dups:
            skipped.append({"chs": g["chs"], "item": g["item"],
                            "existing_appids": dups})
            continue

        appid = synthetic_appid(g["jpn"], g["chs"])
        salt = 0
        while appid in used and salt < 100:
            salt += 1
            appid = synthetic_appid(g["jpn"] + str(salt), g["chs"])
        if appid in used:
            raise SystemExit(f"占位 ID 连续冲突，无法为 {g['chs']} 生成")
        used.add(appid)

        cfg = {
            "appid": appid,
            "name": display_name(g),
            "installDir": "",
            "notes": build_notes(g, appid),
            "patches": [build_patch(g)],
        }
        text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
        if not args.dry_run:
            (CONFIG / f"{appid}.json").write_text(text, encoding="utf-8")
            DIST.mkdir(parents=True, exist_ok=True)
            (DIST / f"{appid}.json").write_text(text, encoding="utf-8")
        created.append({
            "appid": appid, "chs": g["chs"], "jpn": g["jpn"],
            "item": g["item"], "group": g["group"],
            "production": g["production"], "url": g["url"],
            "note": g["note"], "needsProxy": True,
        })

    report = {
        "source": SOURCE,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dry_run": args.dry_run,
        "policy": "只补缺失的：已有同名配置一律跳过，不改动现有文件",
        "total_in_page": raw["count"],
        "skipped_existing": len(skipped),
        "created": len(created),
        "proxy_tag": "全部补丁显式 needsProxy: true（蓝色地球徽标，悬浮提示「可能需要代理网络」）",
        "appid_policy": "9 开头内部占位 ID（synthetic_appid），未确认真实 Steam APPID，需手动填写 installDir",
        "skipped": skipped,
        "games": created,
    }
    if not args.dry_run:
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")

    print(f"页面 {raw['count']} 款 | 跳过已有 {len(skipped)} 款 | 新增 {len(created)} 款"
          f"{'（dry-run，未写文件）' if args.dry_run else ''}")
    for c in created:
        print(f"  + {c['appid']}  {c['chs']}  [{c['item']}]  needsProxy=True")
    print(f"\n报告：{REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
