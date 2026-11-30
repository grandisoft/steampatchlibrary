"""抓取 Eroge Japan 官方 R18 补丁列表 -> 结构化快照。

来源：https://erogejapan.com/zh-Hans/patch/ （Astro 静态站，简中版）
产物：
  tools/erogejapan_raw.json        结构化数据（18 款）
  tools/erogejapan_pages/*.html    详情页 / 游戏页原始快照

站点特点：
  * 列表页一次给出 18 张 ej-patch-card（前 12 张可见，其余靠前端分页，HTML 里都在）。
  * 详情页把下载镜像按 PC / Mac 分组，data-mirror 标出网盘类型；
    PC 组各镜像「内容均相同」，但都是网盘分享页而非直链。
  * 详情页 ej-patch-games 指向游戏页，游戏页 ej-store-pill 里有真实 Steam APPID。
"""
from __future__ import annotations

import html as html_lib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
PAGES = TOOLS / "erogejapan_pages"
LIST_HTML = TOOLS / "erogejapan_patch.html"
RAW_JSON = TOOLS / "erogejapan_raw.json"
SITE = "https://erogejapan.com"
LIST_URL = f"{SITE}/zh-Hans/patch/"


def run_curl(url: str, dest: Path) -> tuple[int, str]:
    """用 curl 直连抓页面（本机代理对 erogejapan.com 不稳定，直连可用）。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "curl", "-sS", "-L", "--compressed", "--noproxy", "*",
        "--max-time", "90", "--connect-timeout", "15",
        "-o", str(dest), "-w", "%{http_code}|%{content_type}", url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    out = (proc.stdout or "").strip().splitlines()
    status = out[-1] if out else f"000|curl rc={proc.returncode}"
    return proc.returncode, status


def fetch(url: str, dest: Path, retries: int = 3) -> str:
    for attempt in range(1, retries + 1):
        if dest.is_file() and dest.stat().st_size > 5000:
            return dest.read_text(encoding="utf-8", errors="replace")
        rc, status = run_curl(url, dest)
        code = status.split("|", 1)[0]
        print(f"  fetch[{attempt}] {code} {url}", flush=True)
        if code == "200" and dest.is_file() and dest.stat().st_size > 5000:
            return dest.read_text(encoding="utf-8", errors="replace")
    if dest.is_file():
        return dest.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(f"抓取失败：{url}")


def text_of(fragment: str) -> str:
    """去掉 script/style/svg/标签，返回压缩后的可读文本。"""
    frag = re.sub(r"<script.*?</script>", " ", fragment, flags=re.S | re.I)
    frag = re.sub(r"<style.*?</style>", " ", fragment, flags=re.S | re.I)
    frag = re.sub(r"<svg.*?</svg>", " ", fragment, flags=re.S | re.I)
    frag = re.sub(r"<[^>]+>", "\n", frag)
    lines = [html_lib.unescape(l).strip() for l in frag.splitlines()]
    return " ".join(l for l in lines if l)


def one_line(fragment: str) -> str:
    return re.sub(r"\s+", " ", text_of(fragment)).strip()


def parse_cards(list_html: str) -> list[dict]:
    cards: list[dict] = []
    for m in re.finditer(r'<a class="ej-patch-card"(.*?)</a>', list_html, re.S):
        block = m.group(1)
        href = re.search(r'href="([^"]+)"', block)
        game_key = re.search(r'data-game="([^"]+)"', block)
        title = re.search(r'<span class="ej-patch-game">(.*?)</span>', block, re.S)
        label = re.search(r'<span class="ej-patch-label">(.*?)</span>', block, re.S)
        version = re.search(r'<span class="ej-version" title="([^"]+)"', block)
        badge = re.search(r'<span class="ej-patch-badge[^"]*">(.*?)</span>', block, re.S)
        art = re.search(r'<img src="([^"]+)"', block)
        if not (href and game_key):
            continue
        cards.append({
            "slug": href.group(1).strip("/").split("/")[-1],
            "patch_path": href.group(1),
            "patch_url": SITE + href.group(1),
            "game_key": game_key.group(1),
            "card_name": one_line(title.group(1)) if title else "",
            "card_label": one_line(label.group(1)) if label else "",
            "card_version": (version.group(1).strip() if version else ""),
            "badge": one_line(badge.group(1)) if badge else "",
            "keyart": (SITE + art.group(1)) if art else "",
        })
    # 去重保持顺序
    seen: set[str] = set()
    out = []
    for c in cards:
        if c["slug"] not in seen:
            seen.add(c["slug"])
            out.append(c)
    return out


def parse_mirrors(file_block: str) -> list[dict]:
    out = []
    for m in re.finditer(r'<a class="ej-mirror"(.*?)</a>', file_block, re.S):
        block = m.group(1)
        href = re.search(r'href="([^"]+)"', block)
        mirror = re.search(r'data-mirror="([^"]+)"', block)
        name = re.search(r'<span class="ej-mirror-name">(.*?)</span>', block, re.S)
        no = re.search(r'<span class="ej-mirror-no">(.*?)</span>', block, re.S)
        # 部分百度网盘链接把提取码单独放在 ej-mirror-code 里，不拼在 URL 上
        code = re.search(r'<span class="ej-mirror-code">.*?<code>(.*?)</code>', block, re.S)
        if not href:
            continue
        out.append({
            "url": html_lib.unescape(href.group(1)),
            "mirror": mirror.group(1) if mirror else "",
            "name": one_line(name.group(1)) if name else "",
            "no": one_line(no.group(1)) if no else "",
            "code": one_line(code.group(1)) if code else "",
        })
    return out


def parse_detail(slug: str, page: str) -> dict:
    title = re.search(r'<h1 class="hd-section-title ej-patch-title">(.*?)</h1>', page, re.S)
    game_link = re.search(r'<p class="ej-patch-games">.*?href="([^"]+)"', page, re.S)
    version = re.search(r'<span class="ej-version">(.*?)</span>', page, re.S)
    date_raw = re.search(r'<span class="ej-download-meta">(.*?)</span>', page, re.S)
    date = one_line(date_raw.group(1)).removeprefix("发布日期").strip() if date_raw else ""
    note = re.search(r'<p class="ej-download-note">(.*?)</p>', page, re.S)
    warning = re.search(r'<p class="ej-warning-main">(.*?)</p>', page, re.S)
    warning_sub = re.search(r'<p class="ej-warning-sub">(.*?)</p>', page, re.S)

    files: dict[str, list[dict]] = {}
    for m in re.finditer(r'<div class="ej-file">(.*?)(?=<div class="ej-file">|</div>\s*</section>|\Z)',
                         page, re.S):
        block = m.group(1)
        head = re.search(r"<h3>(.*?)</h3>", block, re.S)
        key = one_line(head.group(1)) if head else "?"
        files[key] = parse_mirrors(block)

    # 安装方法：独立 section，取纯文本行
    steps: list[str] = []
    install_text = ""
    im = re.search(r'(安装方法|インストール方法|Installation)(.*?)(?=分享此补丁|返回 R18|</article>)',
                   page, re.S)
    if im:
        seg = im.group(2)
        seg = re.sub(r"<script.*?</script>", " ", seg, flags=re.S | re.I)
        seg = re.sub(r"<svg.*?</svg>", " ", seg, flags=re.S | re.I)
        for li in re.findall(r"<li[^>]*>(.*?)</li>", seg, re.S):
            t = one_line(li)
            if t:
                steps.append(t)
        install_text = one_line(seg)

    gog = re.search(r'href="(https://www\.gog\.com/[^"]+)"', page)
    external = list(dict.fromkeys(re.findall(r'href="(https?://[^"]+)"', page)))

    return {
        "slug": slug,
        "page_title": one_line(title.group(1)) if title else "",
        "game_path": game_link.group(1) if game_link else "",
        "game_url": SITE + game_link.group(1) if game_link else "",
        "version": one_line(version.group(1)) if version else "",
        "release_date": date,
        "steam_only": "ej-steam-only" in page,
        "download_note": one_line(note.group(1)) if note else "",
        "warning_main": one_line(warning.group(1)) if warning else "",
        "warning_sub": one_line(warning_sub.group(1)) if warning_sub else "",
        "files": files,
        "install_steps": steps,
        "install_text": install_text,
        "gog_url": html_lib.unescape(gog.group(1)) if gog else "",
        "external_links": [html_lib.unescape(u) for u in external],
    }


def parse_game(page: str) -> dict:
    title = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
    primary = re.search(
        r'<a class="ej-store-pill is-primary"[^>]*href="https://store\.steampowered\.com/app/(\d+)',
        page, re.S)
    appids = list(dict.fromkeys(re.findall(
        r'store\.steampowered\.com/app/(\d+)', page)))
    return {
        "game_title": one_line(title.group(1)) if title else "",
        "appid": primary.group(1) if primary else (appids[0] if appids else ""),
        "all_appids": appids,
    }


def main() -> None:
    PAGES.mkdir(parents=True, exist_ok=True)
    list_html = fetch(LIST_URL, LIST_HTML)
    cards = parse_cards(list_html)
    print(f"列表页解析出 {len(cards)} 张补丁卡片", flush=True)
    if not cards:
        raise RuntimeError("未解析到补丁卡片，请检查列表页结构")

    # 并行抓详情页 + 游戏页（低并发，避免限流）
    def grab(card: dict) -> tuple[dict, dict]:
        detail_path = PAGES / f"patch_{card['slug']}.html"
        detail = parse_detail(card["slug"], fetch(card["patch_url"], detail_path))
        game: dict = {"game_title": "", "appid": "", "all_appids": []}
        if detail["game_path"]:
            gp = PAGES / f"game_{card['slug']}.html"
            game = parse_game(fetch(detail["game_url"], gp))
        print(f"  ✓ {card['slug']:<32} {detail['version']:<14} "
              f"APPID={game['appid'] or '?':<10} "
              f"PC={len(detail['files'].get('PC', []))} "
              f"Mac={len(detail['files'].get('Mac', []))}", flush=True)
        return detail, game

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(grab, cards))

    games = []
    for card, (detail, game) in zip(cards, results):
        item = {**card, **detail, **game}
        games.append(item)

    payload = {
        "source": LIST_URL,
        "site": SITE,
        "count": len(games),
        "games": games,
    }
    RAW_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写出 {RAW_JSON.relative_to(ROOT)}（{len(games)} 款）", flush=True)
    missing = [g["slug"] for g in games if not g["appid"]]
    print(f"缺 APPID：{missing or '无'}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
