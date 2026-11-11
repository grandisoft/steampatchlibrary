#!/usr/bin/env python3
# 抓取 kagurafan.com 第 2~24 页的 R18 补丁，解析为结构化 JSON。
# 不依赖 Steam：仅解析站点自身的下载链接与元数据。
import html as html_lib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
CACHE = HERE / "kagura_pages"
CACHE.mkdir(exist_ok=True)
BASE = "https://kagurafan.com/page/{}/"
OUT = HERE / "kagura_raw.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
MIN_ARTICLES = 5  # 每页 10 篇；主体收全后即使连接未关闭也认为可用


def fetch(page: int) -> str | None:
    cached = CACHE / f"p{page}.html"
    if cached.exists():
        text = cached.read_text(encoding="utf-8", errors="replace")
        if text.count("<article") >= MIN_ARTICLES:
            return text
    url = BASE.format(page)
    # 该沙箱里 Python urllib 不使用系统代理（一直读超时），改走 curl 直接写文件。
    # kagurafan 服务器发完主体后不主动断连，curl 会等到 --max-time 超时，
    # 但此时文件里已有完整页面主体，按 <article 数量判定即可采用。
    for attempt in range(3):
        try:
            r = subprocess.run(
                ["curl", "-sS", "--compressed", "--max-time", "20", "-A", UA,
                 "-o", str(cached), url],
                capture_output=True, timeout=25,
            )
            text = cached.read_text(encoding="utf-8", errors="replace") if cached.exists() else ""
            if text.count("<article") >= MIN_ARTICLES:
                return text
            print(f"  retry {attempt+1} page{page}: rc={r.returncode} "
                  f"articles={text.count('<article')} {r.stderr[:100]!r}",
                  file=sys.stderr, flush=True)
        except Exception as exc:  # noqa
            print(f"  retry {attempt+1} page{page}: {exc}", file=sys.stderr, flush=True)
        time.sleep(1 + attempt)
    return None


def classify_links(block: str):
    hrefs = re.findall(r'href="(https?://[^"]+)"', block)
    primary = None
    alts = []
    google = None
    others = []  # 百度/微云等
    install_notes = None
    for u in hrefs:
        host = urlparse(u).netloc.lower()
        if "kagurafan.com" in host and "补丁安装说明" in unquote(u):
            install_notes = u
            continue
        if "kaguraserver.com" in host:
            if primary is None:
                primary = u
            else:
                alts.append(u)
        elif "kagurachan.com" in host or "kaguragamespatch.com" in host:
            alts.append(u)
        elif "drive.google.com" in host:
            google = u
        elif any(k in host for k in ("pan.baidu.com", "weiyun", "cloud.189", "mega.nz", "mediafire")):
            others.append(u)
    # 去重备用并按域名稳定排序
    seen = set()
    alts_uniq = []
    for a in alts:
        if a not in seen:
            seen.add(a)
            alts_uniq.append(a)
    return primary, alts_uniq, google, others, install_notes


def parse_block(block: str):
    m = re.search(r'entry-title[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
    if not m:
        return None
    post_url = m.group(1)
    title = html_lib.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
    if not title:
        return None
    primary, alts, google, others, install_notes = classify_links(block)

    # 有些帖子把 kagurachan.com 当「载点1」，没有 kaguraserver.com 主址。
    # 统一约定：主址 = 第一个神乐直链，其余神乐镜像进 alts。
    if not primary and alts:
        primary = alts.pop(0)

    # 版本：优先显式「补丁包 vX.XX」/「补丁vX」；其次从主地址文件名取 vX.XX
    version = ""
    vm = re.search(r"补丁包?\s*v?(\d+(?:\.\d+)?)", block)
    if vm:
        version = vm.group(1)
    if not version and primary:
        fm = re.search(r"[vV](\d+(?:\.\d+)?)", unquote(primary).split("/")[-1])
        if fm:
            version = fm.group(1)

    # 体积
    size_text = ""
    sm = re.search(r"(\d+(?:\.\d+)?)\s*(GB|MB|Mb|gb|mb)", block)
    if sm:
        size_text = f"{sm.group(1)}{sm.group(2).upper()}"

    # 类型：主地址文件名后缀
    ptype = "installer"
    if primary:
        fn = unquote(primary).split("?")[0].lower()
        if fn.endswith(".zip"):
            ptype = "archive"
        elif fn.endswith(".exe"):
            ptype = "installer"
    elif google:
        ptype = "archive"

    # 英文名：优先主地址 /patch/ 下的目录名；否则从文件名推断
    title_en = ""
    if primary:
        parts = [p for p in unquote(primary).split("/") if p]
        # .../patch/<English>/<file>
        try:
            idx = parts.index("patch")
            title_en = parts[idx + 1].replace("%20", " ").strip()
        except (ValueError, IndexError):
            title_en = unquote(primary).split("/")[-1].split("?")[0]
            title_en = re.sub(r"\s*CN\s*Patch.*$", "", title_en, flags=re.I)
            title_en = re.sub(r"\.(exe|zip)$", "", title_en, flags=re.I)

    return {
        "title_cn": title,
        "title_en": title_en,
        "version": version,
        "size_text": size_text,
        "type": ptype,
        "primary": primary,
        "alts": alts,
        "google": google,
        "others": others,
        "install_notes": install_notes,
        "post_url": post_url,
    }


def main():
    all_games = []
    seen_titles = set()
    for page in range(2, 25):
        html = fetch(page)
        if not html:
            print(f"PAGE {page}: FETCH FAILED", file=sys.stderr)
            continue
        blocks = re.split(r"<article", html)[1:]
        count = 0
        for b in blocks:
            g = parse_block(b)
            if not g:
                continue
            if g["title_cn"] in seen_titles:
                continue
            seen_titles.add(g["title_cn"])
            g["page"] = page
            all_games.append(g)
            count += 1
        print(f"PAGE {page}: {count} games", flush=True)
    OUT.write_text(json.dumps(all_games, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"TOTAL: {len(all_games)} games -> {OUT}")


if __name__ == "__main__":
    main()
