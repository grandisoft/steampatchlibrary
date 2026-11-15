#!/usr/bin/env python3
# 抓取 otaku-plan.net：游戏列表（5 页）+ 每款游戏详情页的 PATCH 下载链接。
# 站点自身在每款详情页给出 https://store.steampowered.com/app/<APPID>/ 购买链接，
# 因此 URL 里的数字就是真实 Steam APPID，无需再靠标题反查。
# 产物：tools/otaku_raw.json（收录脚本 otaku_gen_configs.py 的输入）。
import html as html_lib
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE = ROOT / "build_cache" / "otaku_pages"
CACHE.mkdir(parents=True, exist_ok=True)
RAW = HERE / "otaku_raw.json"
BASE = "https://otaku-plan.net"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
PAGES = 5
COOKIES = CACHE / "otaku_cookies.txt"


def fetch(url: str, dest: Path, min_len: int = 20000,
          cookie_jar: Path | None = None, save_cookies: bool = False,
          marker: str | None = None) -> str:
    """带缓存与重试的 GET；站点偶发返回 16K 的半截详情页（无补丁区块），
    因此详情页除长度外还要求出现 hero-artwork 标记，否则一律重试。"""
    def usable(text: str) -> bool:
        return len(text) >= min_len and (marker is None or marker in text)

    if dest.exists() and not save_cookies:
        text = dest.read_text(encoding="utf-8", errors="replace")
        if usable(text):
            return text
    text = ""
    for attempt in range(3):
        cmd = ["curl", "-sSL", "--compressed", "--max-time", "25", "-A", UA]
        if save_cookies and cookie_jar:
            cmd += ["-c", str(cookie_jar)]
        if cookie_jar and cookie_jar.exists():
            cmd += ["-b", str(cookie_jar)]
        cmd += ["-o", str(dest), url]
        try:
            subprocess.run(cmd, capture_output=True, timeout=30, check=False)
        except Exception as exc:  # noqa: BLE001
            print(f"  retry {attempt + 1} {url}: {exc}", file=sys.stderr, flush=True)
        text = dest.read_text(encoding="utf-8", errors="replace") if dest.exists() else ""
        if usable(text):
            return text
        print(f"  retry {attempt + 1} {url}: len={len(text)}", file=sys.stderr, flush=True)
        time.sleep(1 + attempt)
    return text


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_index(text: str) -> dict[str, dict]:
    games: dict[str, dict] = {}
    pattern = (r'<a href="https://otaku-plan\.net/games/(\d+)"\s+'
               r'class="game-card-link">(.*?)</a>')
    for m in re.finditer(pattern, text, re.S):
        appid, block = m.group(1), m.group(2)
        tm = re.search(r'<h3 class="game-title">(.*?)</h3>', block, re.S)
        name = clean(tm.group(1)) if tm else ""
        status = "coming-soon" if "status-coming" in block else "released"
        if appid not in games or (not games[appid].get("name") and name):
            games[appid] = {"appid": appid, "name": name, "status": status}
    return games


def parse_detail(appid: str, text: str) -> dict:
    # 游戏名：主视觉图的 alt（列表页标题的可靠备份）
    name = ""
    nm = re.search(r'<div class="hero-artwork">.*?<img[^>]+alt="([^"]+)"', text, re.S)
    if nm:
        name = clean(nm.group(1))

    # 所有 links-section 区块；只收标题为 PATCH 的区块
    sections = []
    for block in re.split(r'<div class="links-section">', text)[1:]:
        hm = re.search(r'<h4 class="links-title">(.*?)</h4>', block, re.S)
        title = clean(hm.group(1)) if hm else ""
        lm = re.search(r'<div class="links-list">(.*?)</div>\s*</div>', block, re.S)
        links = []
        if lm:
            for am in re.finditer(
                r'<a\s+href="([^"]+)"\s+class="link-item"[^>]*>(.*?)</a>',
                lm.group(1), re.S,
            ):
                label = clean(re.sub(r"<img[^>]*>", "", am.group(2)))
                links.append({
                    "url": html_lib.unescape(am.group(1)),
                    "label": label.upper(),
                })
        sections.append({"title": title, "links": links})

    patches = [ln for sec in sections
               if "PATCH" in sec["title"].upper() for ln in sec["links"]]
    steam = sorted(set(re.findall(
        r'https://store\.steampowered\.com/app/(\d+)', text)))
    return {
        "appid": appid,
        "detail_name": name,
        "sections": [{"title": s["title"], "count": len(s["links"])} for s in sections],
        "patches": patches,
        "steam_appids": steam,
        "page_url": f"{BASE}/games/{appid}",
    }


def main() -> None:
    index: dict[str, dict] = {}
    for p in range(1, PAGES + 1):
        text = fetch(f"{BASE}/?page={p}", CACHE / f"p{p}.html")
        found = parse_index(text)
        for appid, info in found.items():
            index.setdefault(appid, info)
        print(f"page {p}: {len(found)} cards, total {len(index)}", flush=True)

    # 站点自带简体中文版：切换语言后重抓 5 页，拿官方中文游戏名。
    fetch(f"{BASE}/language/zh", CACHE / "lang_zh.html", min_len=1000,
          cookie_jar=COOKIES, save_cookies=True)
    zh_names: dict[str, str] = {}
    for p in range(1, PAGES + 1):
        text = fetch(f"{BASE}/?page={p}", CACHE / f"zh_p{p}.html",
                     cookie_jar=COOKIES)
        for appid, info in parse_index(text).items():
            if info.get("name"):
                zh_names[appid] = info["name"]
    print(f"zh names: {len(zh_names)}", flush=True)

    results: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {
            pool.submit(
                fetch, f"{BASE}/games/{appid}", CACHE / f"g{appid}.html",
                45000, None, False, "hero-artwork"
            ): appid for appid in sorted(index, key=int)
        }
        for fut in as_completed(futures):
            appid = futures[fut]
            text = fut.result()
            if not text:
                print(f"  FAILED {appid}", file=sys.stderr, flush=True)
                continue
            results[appid] = {**index[appid], **parse_detail(appid, text),
                              "name_zh": zh_names.get(appid, "")}

    out = [results[k] for k in sorted(results, key=int)]
    RAW.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    with_patch = [g for g in out if g["patches"]]
    no_patch = [g for g in out if not g["patches"]]
    mismatched = [g for g in out if g["steam_appids"]
                  and g["appid"] not in g["steam_appids"]]
    print(f"TOTAL={len(out)} with_patch={len(with_patch)} "
          f"no_patch={len(no_patch)} appid_mismatch={len(mismatched)}")
    print(f"raw -> {RAW}")
    if mismatched:
        print("MISMATCH:", [g["appid"] for g in mismatched], file=sys.stderr)
    from collections import Counter
    print("patch hosts:",
          Counter(ln["label"] for g in with_patch for ln in g["patches"]))
    print("no_patch ids:", [g["appid"] for g in no_patch])


if __name__ == "__main__":
    main()
