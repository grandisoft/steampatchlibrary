"""解析 trails-game.com《闪之轨迹I/II/III/IV/创之轨迹 – 汉化补丁》页面。

输入：tools/trails_sen.html（curl 抓下来的页面快照，可重新抓取）
输出：tools/trails_sen_raw.json（结构化数据，供 trails_sen_gen_configs.py 使用）

APPID 由 Steam 官方搜索/商店接口核对（见 tools/trails_sen_appids.json），
本脚本只负责从 HTML 里解析页面事实，不臆造下载直链。
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "tools" / "trails_sen.html"
OUT_PATH = ROOT / "tools" / "trails_sen_raw.json"
SOURCE_URL = "https://trails-game.com/resource/patches/patch-sen/"

# 页面里 5 个小节的标题（h4 / h3 混用），按出现顺序
SECTIONS = [
    ("538680", "闪之轨迹 I"),
    ("748490", "闪之轨迹 II"),
    ("991270", "闪之轨迹 III – 汉化体验版"),
    ("1198090", "闪之轨迹 IV"),
    ("1668540", "创之轨迹"),
]

# 英文原名来自 Steam 商店 API（appdetails）
STEAM_NAMES = {
    "538680": "The Legend of Heroes: Trails of Cold Steel",
    "748490": "The Legend of Heroes: Trails of Cold Steel II",
    "991270": "The Legend of Heroes: Trails of Cold Steel III",
    "1198090": "The Legend of Heroes: Trails of Cold Steel IV",
    "1668540": "The Legend of Heroes: Trails into Reverie",
}

CN_NAMES = {
    "538680": "闪之轨迹I",
    "748490": "闪之轨迹II",
    "991270": "闪之轨迹III",
    "1198090": "闪之轨迹IV",
    "1668540": "创之轨迹",
}


def clean_lines(raw: str) -> list[str]:
    """去掉 script/style 后把正文转成一行一条的纯文本。"""
    body = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", "", raw, flags=re.S | re.I)
    start = body.find("<h1")
    end = body.find("相关文章", start)
    if end < 0:
        end = body.find("最新资源", start)
    seg = body[start:end if end > start else start + 70000]
    text = html.unescape(re.sub(r"<[^>]+>", "\n", seg))
    return [re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n") if ln.strip()]


def parse_meta(raw: str, lines: list[str]) -> dict:
    # JSON-LD 里的发布 / 更新日期
    published = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})', raw)
    modified = re.search(r'"dateModified"\s*:\s*"(\d{4}-\d{2}-\d{2})', raw)
    baidu = re.search(r'href="(https://pan\.baidu\.com/[^"]+)"', raw)
    onedrive = re.search(r'href="(https://1drv\.ms/[^"]+)"', raw)
    code = re.search(r"提取码\s*[:：]\s*([0-9a-zA-Z]+)", "\n".join(lines))
    title = re.search(r"<title>(.*?)</title>", raw, re.S)
    author_line = ""
    for i, l in enumerate(lines):
        if "本文原作者为" in l:
            author_line = (l.replace("本文原作者为", "").strip(" ,，。")
                           or (lines[i + 1] if i + 1 < len(lines) else ""))
            break
    applicability = next((l for l in lines if "此补丁只适用于" in l), "")
    return {
        "source": SOURCE_URL,
        "title": html.unescape(title.group(1)).strip() if title else "",
        "date_published": published.group(1) if published else "",
        "date_modified": modified.group(1) if modified else "",
        "baidu_url": baidu.group(1) if baidu else "",
        "baidu_code": code.group(1) if code else "",
        "onedrive_url": onedrive.group(1) if onedrive else "",
        "original_author": author_line.replace("本文原作者为", "").strip(" ,，。"),
        "applicability": applicability,
        "copyright": next((l for l in lines if "版权归索尼互动娱乐" in l), ""),
    }


def section_bounds(lines: list[str]) -> list[tuple[str, int, int]]:
    """定位 5 个小节在正文行里的起止位置（跳过页首和文章底部的重复标题）。"""
    heads: list[tuple[str, int]] = []
    for appid, heading in SECTIONS:
        # 要求标题后面紧跟「资源目录为 / 补充说明」才认作正文小节
        for i, line in enumerate(lines):
            if line.strip() == heading and i > 20:
                nxt = " ".join(lines[i + 1:i + 4])
                if "资源目录为" in nxt or "补充说明" in nxt:
                    heads.append((appid, i))
                    break
    bounds = []
    for n, (appid, start) in enumerate(heads):
        end = heads[n + 1][1] if n + 1 < len(heads) else len(lines)
        bounds.append((appid, start, end))
    return bounds


def parse_section(appid: str, lines: list[str]) -> dict:
    text = "\n".join(lines)
    # 网盘里的资源目录名：闪I~III 用「资源目录为…补丁。」，闪IV/创轨用「文件位于“…”文件夹中」
    d = re.search(r"文件位于[「“\"']([^」”\"']+)[」”\"']", text)
    if d:
        netdisk_dir = d.group(1).strip()
    else:
        d = re.search(r"资源目录为([^。\n]+?)补丁[。\n]", text)
        netdisk_dir = d.group(1).strip() if d else ""
    netdisk_dir = netdisk_dir.strip("「」\"'，,。 ")
    # Steam 安装目录：页面闪II 的 STEP-0 行把目录误写成一代，取最长的一条（II 结尾）
    steam_dirs = list(dict.fromkeys(
        re.findall(r"Steam为(Steam\\steamapps\\common\\[^，,。\n）)]+)", text)
    ))
    steam_dir = max(steam_dirs, key=len).strip() if steam_dirs else ""
    # 所有 STEP 压缩包名称
    steps = re.findall(r"【(STEP-[0-9][^】]*)】([^，,。\n」\"']*)", text)
    step_names = []
    for tag, tail in steps:
        name = (tag + "】" + tail).strip().rstrip("」”\"'‘“ ")
        if name not in step_names:
            step_names.append(name)
    return {
        "appid": appid,
        "name_cn": CN_NAMES[appid],
        "name_en": STEAM_NAMES[appid],
        "netdisk_dir": netdisk_dir,
        "steam_dir": steam_dir,
        "step_packages": step_names,
        "line_count": len(lines),
        "lines": lines,
    }


def main() -> None:
    raw = HTML_PATH.read_text(encoding="utf-8", errors="replace")
    lines = clean_lines(raw)
    meta = parse_meta(raw, lines)
    bounds = section_bounds(lines)
    if len(bounds) != len(SECTIONS):
        raise SystemExit(f"小节定位失败：只找到 {len(bounds)} 个，期望 {len(SECTIONS)} 个")
    games = [parse_section(appid, lines[start:end]) for appid, start, end in bounds]
    out = {"meta": meta, "games": games}
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"写出 {OUT_PATH.relative_to(ROOT)}")
    print(f"  标题：{meta['title']}")
    print(f"  发布 {meta['date_published']} / 更新 {meta['date_modified']}")
    print(f"  百度网盘 {meta['baidu_url']}（提取码 {meta['baidu_code']}）")
    print(f"  OneDrive {meta['onedrive_url']}")
    for g in games:
        print(f"  [{g['appid']}] {g['name_cn']} | 目录={g['netdisk_dir']} | "
              f"Steam目录={g['steam_dir']} | STEP包={len(g['step_packages'])}")


if __name__ == "__main__":
    main()
