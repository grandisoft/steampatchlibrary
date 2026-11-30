#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取 Keylol「华语汉化板块 汇总」帖全部页面并保存快照。

Cookie 通过 tools/keylol_cookie.txt 读取（该文件为临时凭据，用后即弃，不入交付物）。
"""
import sys, re, json, pathlib, urllib.request, urllib.parse, html, time

ROOT = pathlib.Path(__file__).resolve().parent
PAGES = ROOT / "keylol_pages"
COOKIE_FILE = ROOT / "keylol_cookie.txt"
TID = "675265"
BASE = "https://keylol.com/t{}-{}-1"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")


def load_cookie():
    return COOKIE_FILE.read_text(encoding="utf-8").strip()


def fetch(url):
    req = urllib.request.Request(url, headers={"Cookie": load_cookie(), "User-Agent": UA})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return op.open(req, timeout=60).read().decode("utf-8", "replace")


def strip_tags(s):
    s = re.sub(r"<script.*?</script>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<style.*?</style>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", "\n", s)
    return html.unescape(s)


def main():
    pages = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    PAGES.mkdir(exist_ok=True)
    for p in range(1, pages + 1):
        url = BASE.format(TID, p)
        h = fetch(url)
        out = PAGES / f"thread_p{p}.html"
        out.write_text(h, encoding="utf-8")
        wall = "抱歉，本帖要求阅读权限" in h
        posts = re.findall(r'id="postmessage_(\d+)"', h)
        print(f"p{p}: len={len(h)} wall={wall} posts={len(posts)} -> {out.name}")
        time.sleep(0.5)


if __name__ == "__main__":
    main()
