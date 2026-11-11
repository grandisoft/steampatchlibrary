"""为 patch.moe 清单匹配 Steam APPID（一次性抓取脚本，用完即删）。

多轮扫描：Steam 接口时断时续，所以每轮只给每条一次机会（短超时），
某轮完全无进展就歇一会儿再来，抓住可用窗口快速扫完。
结果写入 .workbuddy/_pm_appids.json，可反复运行续跑。
"""
from __future__ import annotations

import io
import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAMES = ROOT / ".workbuddy" / "_pm_games.json"
CACHE = ROOT / ".workbuddy" / "_pm_appids.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).replace("\u2019", "'").replace("\u2018", "'")
    s = s.replace("\u201c", '"').replace("\u201d", '"').lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def variants(title: str) -> list[str]:
    out = [title]
    for pat in (r"\s*[:：~～]\s*.+$", r"\s+-\s+.+$", r"\s+[—–]+\s*.+$"):
        cut = re.sub(pat, "", title).strip()
        if cut and cut not in out:
            out.append(cut)
    # 有些标题带副标题括注
    bare = re.sub(r"\s*\(.*?\)\s*", " ", title).strip()
    if bare and bare not in out:
        out.append(bare)
    return out


def try_search(term: str):
    url = ("https://store.steampowered.com/api/storesearch/?term="
           + urllib.parse.quote(term) + "&l=english&cc=us")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=7) as r:
            return json.loads(r.read().decode("utf-8", "ignore")).get("items", [])
    except Exception:  # noqa: BLE001
        return None


def resolve(title: str):
    """返回 (status, appid, steam_name, candidates)。"""
    seen = []
    for term in variants(title):
        items = try_search(term)
        if items is None:
            continue                       # 这一轮网络不通，留给下一轮
        seen = items
        want = norm(title)
        exact = [i for i in items if norm(i.get("name", "")) == want]
        if len(exact) == 1:
            return "ok", exact[0]["id"], exact[0]["name"], []
        # 放宽：归一化后互为前缀（标题截断/副标题差异）
        loose = [i for i in items if norm(i.get("name", "")).startswith(want[:24]) and len(want) >= 8]
        if len(loose) == 1:
            return "ok", loose[0]["id"], loose[0]["name"], []
    if not seen:
        return "network-fail", None, None, []
    return ("ambiguous" if seen else "no-match"), None, None, [(i["id"], i["name"]) for i in seen[:6]]


def main() -> int:
    titles = [g["title"] for g in json.loads(io.open(GAMES, encoding="utf-8").read())]
    cache = json.loads(io.open(CACHE, encoding="utf-8").read()) if CACHE.exists() else {}
    deadline = time.time() + 45 * 60
    round_no = 0

    while time.time() < deadline:
        round_no += 1
        todo = [t for t in titles
                if cache.get(t, {}).get("status") in (None, "network-fail")]
        if not todo:
            break
        print(f"\n=== 第 {round_no} 轮，待查 {len(todo)} 条 ===", flush=True)
        progress = 0
        with ThreadPoolExecutor(max_workers=8) as pool:
            for title, res in zip(todo, pool.map(resolve, todo)):
                status, appid, sname, cands = res
                if status == "network-fail":
                    continue                      # 不写缓存，下一轮再来
                cache[title] = {"status": status, "appid": appid, "steam_name": sname,
                                "candidates": cands}
                progress += 1
                print(f"  {status:9} {appid or '-':>9}  {title[:50]}", flush=True)
                io.open(CACHE, "w", encoding="utf-8").write(
                    json.dumps(cache, ensure_ascii=False, indent=1))
        print(f"本轮完成 {progress} 条", flush=True)
        if progress == 0:
            time.sleep(5)

    ok = sum(1 for t in titles if cache.get(t, {}).get("appid"))
    print(f"\n结束：{ok}/{len(titles)} 已确定 APPID", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
