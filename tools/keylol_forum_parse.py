#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解析 Keylol f257 版块列表页：抽取主题 tid / 标题 / 类型 / 时间。"""
import re, pathlib, html, sys, json

ROOT = pathlib.Path(__file__).resolve().parent
PAGES = ROOT / "keylol_pages"

TBODY_RE = re.compile(r'<tbody id="normalthread_(\d+)">(.*?)</tbody>', re.S)
A_RE = re.compile(r'<a[^>]*href="(t\d+-1-1)"[^>]*>(.*?)</a>', re.S | re.I)
TYPE_RE = re.compile(r'filter=typeid.*?typeid=\d+["\']>([^<]+)</a>')
TIME_RE = re.compile(r'title="(20\d\d-\d\d-\d\d [^"]+)"')


def strip(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def parse(s):
    out = []
    for m in TBODY_RE.finditer(s):
        tid = m.group(1)
        body = m.group(2)
        # 标题：class=xst 或第一个 t<tid> 链接的文字
        tm = re.search(r'<a[^>]*href="t' + tid + r'-1-\d+"[^>]*class="[^"]*\bxst\b[^"]*"[^>]*>(.*?)</a>', body, re.S | re.I)
        if not tm:
            tm = re.search(r'<a[^>]*href="t' + tid + r'-1-\d+"[^>]*>(.*?)</a>', body, re.S | re.I)
        title = strip(tm.group(1)) if tm else ""
        typem = TYPE_RE.search(body)
        typ = typem.group(1) if typem else ""
        timem = TIME_RE.search(body)
        t = timem.group(1) if timem else ""
        out.append({"tid": tid, "title": title, "type": typ, "time": t,
                    "url": f"https://keylol.com/t{tid}-1-1"})
    return out


def main():
    all_rows = {}
    pages = sorted(PAGES.glob("f257_p*.html"))
    for f in pages:
        s = f.read_text(encoding="utf-8", errors="replace")
        rows = parse(s)
        for r in rows:
            all_rows[r["tid"]] = r
        print(f.name, len(rows))
    data = sorted(all_rows.values(), key=lambda x: x["time"], reverse=True)
    (ROOT / "keylol_forum.json").write_text(
        json.dumps({"total": len(data), "threads": data}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print("total unique threads", len(data))
    from collections import Counter
    print("types", Counter(r["type"] for r in data).most_common())


if __name__ == "__main__":
    main()
