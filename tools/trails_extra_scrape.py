"""解析 trails-game.com 两个补充补丁页，产出结构化原始数据。

输入：tools/trails_tokyo-xanadu-patches.html
      tools/trails_patch-zero-ao.html
输出：tools/trails_extra_raw.json
      tools/trails_<slug>_body.txt（正文纯文本副本，便于人工复核）

页面为 WordPress + Elementor，正文夹杂大量 script/style，需先剥离再按
<h1> →「最新资源」切片转成纯文本行。资源链接从原始 href 里取，避免正文
把「度盘传送门 / OneDrive」这两个锚文本吞掉。

APPID 决策（重要）：
  · 东京迷城 eX+ → 真实 Steam APPID 587260（Steam storesearch 已核实）。
  · 零/碧之轨迹「语音补丁」页面写的是欢乐百氏简体中文 PC 版（Joyo /
    WeGame / 方块平台，主程序 ed_zero.exe / ED_AO.exe），与项目里已有的
    Steam NISA 版 1668510 / 1668520（zero.exe / ao.exe）不是同一个游戏，
    Steam 上也没有这个 PC 版 → 按 tools/kagura_gen_configs.py 的
    synthetic_appid() 规则生成稳定的 9 位内部占位 ID。
"""
from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
RAW = TOOLS / "trails_extra_raw.json"

PAGES = {
    "tokyo": {
        "slug": "tokyo-xanadu-patches",
        "source": "https://trails-game.com/resource/patches/tokyo-xanadu-patches/",
        "title": "东京迷城 – 汉化补丁",
    },
    "zero_ao": {
        "slug": "patch-zero-ao",
        "source": "https://trails-game.com/resource/patches/patch-zero-ao/",
        "title": "零/碧之轨迹 – 语音补丁",
    },
}


def synthetic_appid(title_en: str, title_cn: str) -> str:
    """与 tools/kagura_gen_configs.py 一致的稳定 9 位内部占位 ID。"""
    h = hashlib.sha256((title_en + "|" + title_cn).encode("utf-8")).hexdigest()
    return "9" + str(int(h[:12], 16) % 100_000_000).zfill(8)


def clean_lines(raw_html: str) -> list[str]:
    body = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", "", raw_html,
                  flags=re.S | re.I)
    i = body.find("<h1")
    if i < 0:
        raise ValueError("页面里找不到 <h1>")
    j = body.find("最新资源", i)
    seg = body[i:j if j > i else i + 70000]
    text = html_lib.unescape(re.sub(r"<[^>]+>", "\n", seg))
    return [re.sub(r"\s+", " ", line).strip()
            for line in text.split("\n") if line.strip()]


def parse_page(key: str, spec: dict) -> dict:
    slug = spec["slug"]
    src_path = TOOLS / f"trails_{slug}.html"
    raw_html = src_path.read_text(encoding="utf-8", errors="replace")
    lines = clean_lines(raw_html)
    (TOOLS / f"trails_{slug}_body.txt").write_text("\n".join(lines) + "\n",
                                                    encoding="utf-8")
    text = "\n".join(lines)

    hrefs = [html_lib.unescape(h) for h in
             re.findall(r"href=[\"']([^\"']+)[\"']", raw_html, flags=re.I)]
    baidu = next((h for h in hrefs if "pan.baidu.com" in h), "")
    onedrive = next((h for h in hrefs if "1drv.ms" in h), "")

    published = re.search(r"发布日期\s*:\s*(\d{4}-\d{2}-\d{2})", text)
    modified = re.search(r"更新日期\s*:\s*(\d{4}-\d{2}-\d{2})", text)
    code = re.search(r"提取码\s*[:：]\s*([A-Za-z0-9]+)", text)
    author_idx = next((i for i, l in enumerate(lines) if "本文原作者为" in l), None)
    author = lines[author_idx + 1].strip(" ,，") if author_idx is not None else ""
    copyright_line = next((l for l in lines if "本资源所有文本版权归" in l), "")
    labels = list(dict.fromkeys(re.findall(r"【([^】]+)】", text)))

    meta = {
        "key": key,
        "source": spec["source"],
        "title": spec["title"],
        "date_published": published.group(1) if published else "",
        "date_modified": modified.group(1) if modified else "",
        "original_author": author,
        "baidu_url": baidu,
        "baidu_code": code.group(1) if code else "",
        "onedrive_url": onedrive,
        "copyright": copyright_line,
        "package_labels": labels,
        "body_lines": len(lines),
    }

    if key == "tokyo":
        netdisk = next((l.split("资源目录为", 1)[1].strip()
                        for l in lines if l.startswith("资源目录为")), "")
        steam_dir = re.search(r"Steam\\steamapps\\common\\Tokyo Xanadu eX\+", text)
        meta["netdisk_dir"] = netdisk
        meta["steam_dir"] = steam_dir.group(0) if steam_dir else ""
        meta["game_exe"] = "Tokyo Xanadu.exe"
        meta["platforms"] = "Steam / GOG"
        needed = ["STEP0", "STEP1", "STEP2", "STEP3", "STEP4", "STEP4可选"]
    else:
        meta["netdisk_dir"] = ""
        meta["steam_dir"] = ""
        meta["game_exe"] = "ed_zero.exe / ED_AO.exe"
        meta["platforms"] = "欢乐百氏 Joyo / WEGAME / 方块平台"
        needed = ["零轨-语音补丁1", "零轨-语音补丁2", "零轨-语音补丁3",
                  "碧轨-语音补丁1", "碧轨-语音补丁2", "碧轨-语音补丁3",
                  "语音无效修复方法测试"]

    missing = [x for x in needed if not any(x in lb for lb in labels)]
    for field in ("date_published", "date_modified", "original_author",
                  "baidu_url", "baidu_code", "onedrive_url", "copyright"):
        if not meta[field]:
            raise ValueError(f"{slug}: 缺少 {field}")
    if missing:
        raise ValueError(f"{slug}: 页面未检出预期包名 {missing}")

    print(f"[{key}] {meta['title']} 发布 {meta['date_published']} / 更新 "
          f"{meta['date_modified']} / 原作者 {meta['original_author']}")
    print(f"       包名 {len(labels)} 个：{'、'.join(labels[:8])}")
    print(f"       网盘 {meta['baidu_url']} 提取码 {meta['baidu_code']}")
    return meta


def main() -> None:
    pages = {k: parse_page(k, v) for k, v in PAGES.items()}

    used = {p.stem for p in (ROOT / "config").glob("*.json")}
    games = [
        {
            "key": "tokyo",
            "appid": "587260",
            "appid_kind": "steam",
            "appid_note": "Steam storesearch 核实：Tokyo Xanadu eX+ = 587260",
            "name_cn": "东京迷城eX+",
            "name_en": "Tokyo Xanadu eX+",
            "page": "tokyo",
            "netdisk_dir": pages["tokyo"]["netdisk_dir"],
            "steam_dir": pages["tokyo"]["steam_dir"],
            "game_exe": pages["tokyo"]["game_exe"],
        },
    ]
    for cn, en, folder, exe, voice in (
        ("零之轨迹 欢乐百氏PC版", "Trails from Zero (Joyo PC)",
         "ed_zero", "ed_zero.exe", "ed_zero_voice.exe"),
        ("碧之轨迹 欢乐百氏PC版", "Trails to Azure (Joyo PC)",
         "ED_AO", "ED_AO.exe", "ED_AO_voice.exe"),
    ):
        aid = synthetic_appid(en, cn)
        salt = 0
        while aid in used and salt < 20:
            salt += 1
            aid = synthetic_appid(en + str(salt), cn)
        if aid in used:
            raise RuntimeError(f"占位 ID 与既有配置冲突：{cn}")
        used.add(aid)
        games.append({
            "key": "zero_pc" if folder == "ed_zero" else "ao_pc",
            "appid": aid,
            "appid_kind": "synthetic",
            "appid_note": "欢乐百氏 PC 版非 Steam 游戏，按 synthetic_appid() 生成内部占位 ID",
            "name_cn": cn,
            "name_en": en,
            "page": "zero_ao",
            "netdisk_dir": "",
            "steam_dir": "",
            "game_exe": exe,
            "voice_exe": voice,
            "patch_folder": folder,
        })

    out = {"pages": pages, "games": games}
    RAW.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n游戏：")
    for g in games:
        print(f"  {g['appid']} [{g['appid_kind']}] {g['name_cn']}")
    print(f"写出 {RAW.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
