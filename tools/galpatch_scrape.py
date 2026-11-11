"""解析 galpatch-collection.pages.dev 的 Galgame 汉化补丁列表页。

页面是 MkDocs Material 生成的一张静态表格，六列：
    JPN Name / CHS Name / Production / Link / Group / Description
Link 一律是 archive.org/details/<item> 详情页（不是补丁直链）。

用法：
    python tools/galpatch_scrape.py            # 解析已保存的快照
    python tools/galpatch_scrape.py --fetch    # 先重新抓取页面再解析
输出：tools/galpatch_raw.json（生成脚本与校验脚本共用的结构化快照）
"""
from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE_URL = "https://galpatch-collection.pages.dev/galgame-patch-collections/"
SNAPSHOT = ROOT / "tools" / "galpatch_collection.html"
OUT = ROOT / "tools" / "galpatch_raw.json"

_TBODY = re.compile(r"<tbody>(.*?)</tbody>", re.S)
_TR = re.compile(r"<tr>(.*?)</tr>", re.S)
_TD = re.compile(r"<td>(.*?)</td>", re.S)
_TAG = re.compile(r"<[^>]+>")
_HREF = re.compile(r'href="([^"]+)"')
_KEY = re.compile(r"[^0-9a-z]+")


def clean(raw: str) -> str:
    """去掉标签、还原 HTML 实体、压平空白。"""
    text = _TAG.sub("", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def slug(name: str) -> str:
    """从 archive.org 条目名生成稳定的补丁 id 片段。"""
    return _KEY.sub("-", name.lower()).strip("-")


def parse(text: str) -> list[dict]:
    body = _TBODY.search(text)
    if body is None:
        raise ValueError("页面里找不到 <tbody>，结构可能变了")
    games: list[dict] = []
    for row in _TR.findall(body.group(1)):
        cells = _TD.findall(row)
        if len(cells) != 6:
            continue
        jpn, chs, production, link, group, note = (clean(c) for c in cells)
        if not chs or not link:
            continue
        m = _HREF.search(cells[3])
        url = html.unescape(m.group(1)) if m else link
        item = url.rstrip("/").rsplit("/", 1)[-1]
        games.append({
            "jpn": jpn,
            "chs": chs,
            "production": production,
            "url": url,
            "item": item,
            "group": group,
            "note": note,
            "slug": slug(item),
        })
    return games


def fetch() -> str:
    print(f"抓取 {PAGE_URL}")
    proc = subprocess.run(
        ["curl", "-sS", "-L", "--max-time", "60", "-o", str(SNAPSHOT),
         "-w", "HTTP=%{http_code} SIZE=%{size_download}", PAGE_URL],
        capture_output=True, text=True, check=False,
    )
    print("   ", proc.stdout.strip(), proc.stderr.strip())
    if proc.returncode != 0 or "HTTP=200" not in proc.stdout:
        raise SystemExit("抓取失败，请检查网络/代理后重试")
    return SNAPSHOT.read_text(encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="解析 Galgame 汉化补丁列表")
    ap.add_argument("--fetch", action="store_true", help="重新抓取页面")
    args = ap.parse_args()

    text = fetch() if args.fetch else SNAPSHOT.read_text(encoding="utf-8")
    games = parse(text)
    if not games:
        raise SystemExit("一行都没解析出来，请检查页面结构")
    # 同一 archive.org 条目出现两次则说明解析有问题
    seen: set[str] = set()
    for g in games:
        if g["item"] in seen:
            raise SystemExit(f"重复条目：{g['item']}")
        seen.add(g["item"])

    data = {
        "source": PAGE_URL,
        "snapshot": str(SNAPSHOT.relative_to(ROOT)).replace("\\", "/"),
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "uploads": "https://archive.org/details/@vn_patch?tab=uploads",
        "count": len(games),
        "games": games,
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"解析 {len(games)} 款游戏 -> {OUT}")
    for i, g in enumerate(games, 1):
        print(f"  {i:2d}. {g['chs']}  [{g['item']}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
