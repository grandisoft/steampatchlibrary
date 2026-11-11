"""爬 moyu.moe（鲲 Galgame 补丁库）的 galgame 列表，落一份原始清单。

列表页是 Nuxt SSR，卡片里能直接读到：游戏 id（`/galgame/<id>`）、标题、
以及补丁类型徽标（汉化 / AI / 存档 / 破解 / 修正…）。**站点本身没有 Steam 信息**，
所以这里只负责把「有哪些条目、哪些带汉化」拿全，APPID 交给 `vndb_steam_map.py` 的结果去对。

用法：
    python tools/moyu_scrape.py                       # 默认走 127.0.0.1:61080 代理（该站直连极慢，单页 40s+）
    python tools/moyu_scrape.py --proxy ""            # 直连
    python tools/moyu_scrape.py --max-pages 400
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".workbuddy" / "_moyu_games.json"
BASE = "https://www.moyu.moe"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_CARD = '<div class="flex h-full flex-col">'
_TITLE = re.compile(r'<h2[^>]*>\s*<a href="/galgame/(\d+)"[^>]*>(.*?)</a>', re.S)
_CHIP = re.compile(r"<!--\[-->([^<>\[\]]{1,10})<!--\]-->")
_CHIP_WORDS = {"汉化", "AI", "存档", "破解", "润色", "修正", "魔改", "语音", "R18", "NSFW",
               "汉化AI", "AI存档", "AI破解"}


def make_session(proxy: str | None) -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    else:
        session.trust_env = False
    return session


def parse_cards(page_html: str) -> list[dict]:
    out: list[dict] = []
    for part in page_html.split(_CARD)[1:]:
        match = _TITLE.search(part)
        if not match:
            continue
        head = part[:match.start()]          # 封面 + 徽标区
        chips = [c.strip() for c in _CHIP.findall(head) if c.strip() in _CHIP_WORDS]
        title = html_lib.unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()
        out.append({
            "id": int(match.group(1)),
            "title": title,
            "chips": list(dict.fromkeys(chips)),
        })
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="爬 moyu.moe galgame 列表")
    parser.add_argument("--proxy", default="http://127.0.0.1:61080")
    parser.add_argument("--max-pages", type=int, default=400)
    parser.add_argument("--sleep", type=float, default=0.2)
    args = parser.parse_args()

    session = make_session(args.proxy or None)
    games: dict[int, dict] = {}
    batch = 4                      # 代理下并发 TLS 握手很慢，4 页刚刚好
    page = 1
    while page <= args.max_pages:
        pages = list(range(page, min(page + batch, args.max_pages + 1)))

        def grab(p: int) -> list[dict]:
            for _ in range(3):
                try:
                    resp = session.get(f"{BASE}/galgame?page={p}", timeout=45)
                    resp.raise_for_status()
                    return parse_cards(resp.text)
                except requests.RequestException:
                    time.sleep(1.5)
            return []

        with ThreadPoolExecutor(max_workers=batch) as pool:
            results = list(pool.map(grab, pages))
        fresh_total = 0
        for items in results:
            for g in items:
                if g["id"] not in games:
                    games[g["id"]] = g
                    fresh_total += 1
        print(f"第 {pages[0]}~{pages[-1]} 页：新增 {fresh_total}，累计 {len(games)}", flush=True)
        if fresh_total == 0:
            print(f"从第 {pages[0]} 页起没有新条目，结束", flush=True)
            break
        page += batch
        time.sleep(args.sleep)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(sorted(games.values(), key=lambda g: g["id"]),
                              ensure_ascii=False, indent=1), encoding="utf-8")
    counter = Counter()
    for g in games.values():
        counter.update(g["chips"])
    hanhua = sum(1 for g in games.values() if "汉化" in g["chips"])
    print(f"共 {len(games)} 条 → {OUT.relative_to(ROOT)}")
    print("徽标分布：", dict(counter.most_common()))
    print(f"带「汉化」徽标：{hanhua} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())
