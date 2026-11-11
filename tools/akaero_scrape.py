#!/usr/bin/env python3
"""抓取 akaeroCore 官方补丁页，解析为结构化 JSON。

站点是 Next.js 服务端渲染：每个 <article class="patch-card"> 是一款游戏，
头图路径 /media/steam/<APPID>/ 里直接带着真实 Steam APPID，无需反查。
每个卡片同时给出简体中文 / 繁體中文 / English / 日本語 / 한국어 补丁直链，
以及一个「简体中文（百度）」网盘备用；<dialog> 里是该作的安装说明。

同时抓取 zh-CN / zh-TW / en 三个语言版本：游戏列表相同，用于拿到简、繁、英
三种显示名并交叉核对下载链接。输出 tools/akaero_raw.json。
"""
from __future__ import annotations

import html as html_lib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGES = HERE / "akaero_pages"
PAGES.mkdir(exist_ok=True)
OUT = HERE / "akaero_raw.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
LOCALES = {
    "cn": "https://www.akaerocore.com/zh-cn/patches",
    "tw": "https://www.akaerocore.com/zh-TW/patches",
    "en": "https://www.akaerocore.com/en/patches",
}
# 本地已抓好的页面（离线复用，避免重复请求）
SEED = {
    "cn": HERE / "akaero_index.html",
    "tw": HERE / "akaero_zhtw.html",
    "en": HERE / "akaero_en.html",
}

LABELS = {
    "简体中文": "sc", "簡體中文": "sc",
    "繁體中文": "tc", "繁体中文": "tc",
    "简体中文（百度）": "baidu", "簡體中文（百度）": "baidu",
    "简体中文(百度)": "baidu", "簡體中文(百度)": "baidu",
    "English": "en", "日本語": "ja", "한국어": "ko",
}


def fetch(locale: str) -> str:
    cached = PAGES / f"{locale}.html"
    if cached.exists() and cached.stat().st_size > 10_000:
        return cached.read_text(encoding="utf-8", errors="replace")
    seed = SEED.get(locale)
    if seed and seed.exists():
        text = seed.read_text(encoding="utf-8", errors="replace")
        cached.write_text(text, encoding="utf-8")
        return text
    url = LOCALES[locale]
    cmd = ["curl", "-sS", "-L", "--compressed", "--max-time", "45", "-A", UA,
           "-o", str(cached), url]
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        cmd[1:1] = ["-x", proxy]
    r = subprocess.run(cmd, capture_output=True, timeout=55)
    if not cached.exists() or cached.stat().st_size < 10_000:
        raise RuntimeError(f"{locale} 抓取失败: rc={r.returncode} {r.stderr[:200]!r}")
    return cached.read_text(encoding="utf-8", errors="replace")


def strip_tags(text: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def parse_cards(page: str) -> list[dict]:
    cards = re.findall(r'<article class="patch-card">(.*?)</article>', page, re.S)
    out = []
    for card in cards:
        appid_m = re.search(r"/media/steam/(\d+)/", card)
        title_m = re.search(r"<h2>(.*?)</h2>", card, re.S)
        dev_m = re.search(r'<p class="dev">(.*?)</p>', card, re.S)
        if not (appid_m and title_m):
            continue
        links: dict[str, str] = {}
        for url, label in re.findall(
            r'<a class="dl-btn" href="([^"]+)"[^>]*>.*?</span>([^<]+)</a>', card, re.S
        ):
            key = LABELS.get(strip_tags(label))
            if key:
                links.setdefault(key, html_lib.unescape(url))
        out.append({
            "appid": appid_m.group(1),
            "title": strip_tags(title_m.group(1)),
            "developer": strip_tags(dev_m.group(1)) if dev_m else "",
            "links": links,
        })
    return out


def parse_dialogs(page: str) -> list[dict]:
    dialogs = re.findall(r"<dialog[^>]*>(.*?)</dialog>", page, re.S)
    out = []
    for d in dialogs:
        lines = [l.strip() for l in
                 html_lib.unescape(re.sub(r"<[^>]+>", "\n", d)).split("\n") if l.strip()]
        upd = next((l for l in lines if re.fullmatch(r"20\d\d[.\-/]\d{1,2}[.\-/]\d{1,2}", l)), "")
        try:
            start = lines.index("安装步骤")
        except ValueError:
            start = 0
        steps = [l for l in lines[start + 1:start + 12]
                 if not l.startswith("※") and l not in ("注意事项", "如何找到文件夹？")]
        joined = "\n".join(lines)
        # 官方教程分两类：包内安装向导（需手动运行 exe） / 解压后整体覆盖（可直装）
        if "全部复制" in joined or "全部複製" in joined:
            mode = "overwrite"
        elif re.search(r"\.exe", joined, re.I) and ("点击" in joined or "安裝" in joined
                                                     or "安装程序" in joined):
            mode = "wizard"
        else:
            mode = "unknown"
        out.append({"update_date": upd, "install_mode": mode, "steps": steps})
    return out


def main() -> None:
    pages = {}
    for loc in LOCALES:
        pages[loc] = fetch(loc)
        print(f"[{loc}] {len(pages[loc])} bytes", flush=True)

    cn = parse_cards(pages["cn"])
    tw = parse_cards(pages["tw"])
    en = parse_cards(pages["en"])
    dialogs = parse_dialogs(pages["cn"])
    print(f"parsed: cn={len(cn)} tw={len(tw)} en={len(en)} dialogs={len(dialogs)}")

    tw_by_id = {c["appid"]: c for c in tw}
    en_by_id = {c["appid"]: c for c in en}
    games = []
    for idx, c in enumerate(cn):
        d = dialogs[idx] if idx < len(dialogs) else {"update_date": "", "install_mode": "unknown", "steps": []}
        t = tw_by_id.get(c["appid"], {})
        e = en_by_id.get(c["appid"], {})
        games.append({
            "appid": c["appid"],
            "title_cn": c["title"],
            "title_tw": t.get("title", c["title"]),
            "title_en": e.get("title", c["title"]),
            "developer": c["developer"],
            "links": c["links"],
            "links_tw": t.get("links", {}),
            "update_date": d["update_date"],
            "install_mode": d["install_mode"],
            "install_steps": d["steps"],
            "source": LOCALES["cn"],
            "install_notes_url": LOCALES["cn"],
        })
        diff = [k for k in ("sc", "tc", "baidu")
                if c["links"].get(k) and t.get("links", {}).get(k)
                and c["links"][k] != t["links"][k]]
        if diff:
            print(f"  [warn] {c['appid']} 简繁页面链接不一致: {diff}", file=sys.stderr)

    OUT.write_text(json.dumps(games, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"TOTAL: {len(games)} games -> {OUT}")


if __name__ == "__main__":
    main()
