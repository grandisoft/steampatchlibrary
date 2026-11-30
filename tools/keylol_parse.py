#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解析 Keylol「华语汉化板块 汇总」帖快照：按表行抽取 游戏名 / Steam APPID / 帖子地址。"""
import re, json, pathlib, html

ROOT = pathlib.Path(__file__).resolve().parent
PAGES = ROOT / "keylol_pages"
OUT = ROOT / "keylol_raw.json"

POST_MARK = re.compile(r'id="postmessage_(\d+)"')
TR_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
A_RE = re.compile(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
APPID_RE = re.compile(r"steampowered\.com/app/(\d+)")
KETHREAD_RE = re.compile(r"keylol\.com/t(\d+)-\d+-\d+")


def strip_tags(s):
    s = re.sub(r"<script.*?</script>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def split_posts(s):
    """按 postmessage 标记切分，返回 [(postid, html_block)]，块延续到下一标记。"""
    ms = list(POST_MARK.finditer(s))
    out = []
    for k, m in enumerate(ms):
        end = ms[k + 1].start() if k + 1 < len(ms) else len(s)
        # 正文在 <td ...> 之后；向后找到 </td> 之前的第一个表格区即可，这里直接截取到下一标记
        start = m.end()
        out.append((m.group(1), s[start:end]))
    return out


def parse_row(tds):
    if len(tds) < 2:
        return None
    name_cell, url_cell = tds[0], tds[1]
    # 游戏名：优先取文字；APPID 从 name_cell 或整行的 steam 链接取
    name = strip_tags(name_cell)
    appids = APPID_RE.findall(name_cell) + APPID_RE.findall(url_cell)
    appid = appids[0] if appids else ""
    # 帖子地址（keylol thread）
    thread_ids = KETHREAD_RE.findall(url_cell) + KETHREAD_RE.findall(name_cell)
    # 也接受裸文本 URL
    url_txt = strip_tags(url_cell)
    if not thread_ids:
        thread_ids = re.findall(r"t(\d+)-\d+-\d+", url_txt)
    thread_url = f"https://keylol.com/t{thread_ids[0]}-1-1" if thread_ids else (url_txt[:200] if url_txt else "")
    # 其它下载直链（网盘/官网等）
    ext = []
    for a in A_RE.finditer(url_cell):
        u = html.unescape(a.group(1)).strip()
        if u.startswith(("http://", "https://")) and "keylol.com/t" not in u:
            ext.append(u)
    return {"name": name, "appid": appid, "thread_url": thread_url,
            "thread_ids": thread_ids, "ext_urls": ext, "raw": strip_tags(name_cell) + " || " + url_txt}


def main():
    entries = []
    posts_meta = []
    for p in range(1, 6):
        f = PAGES / f"thread_p{p}.html"
        if not f.exists():
            continue
        s = f.read_text(encoding="utf-8", errors="replace")
        for pid, block in split_posts(s):
            rows = []
            for tr in TR_RE.findall(block):
                tds = TD_RE.findall(tr)
                r = parse_row(tds)
                if r and r["name"] and r["thread_url"]:
                    r["page"] = p; r["postid"] = pid
                    rows.append(r)
            if rows:
                posts_meta.append({"page": p, "postid": pid, "rows": len(rows)})
                entries.extend(rows)

    # 去重：同 (appid 或 name, thread_url)
    seen = set(); uniq = []
    for e in entries:
        key = (e["appid"] or e["name"].lower(), e["thread_url"])
        if key in seen:
            continue
        seen.add(key); uniq.append(e)

    OUT.write_text(json.dumps({"thread": "https://keylol.com/t675265-1-1",
                               "title": "华语汉化板块 汇总",
                               "entries": len(uniq),
                               "posts_with_rows": posts_meta,
                               "entries_data": uniq}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("raw entries", len(entries), "unique", len(uniq))
    with_appid = [e for e in uniq if e["appid"]]
    print("with APPID", len(with_appid), "no APPID", len(uniq) - len(with_appid))
    print("--- posts with rows ---")
    for m in posts_meta: print("  ", m)
    print("--- sample 12 ---")
    for e in uniq[:12]:
        print(f'  appid={e["appid"]:<10} {e["name"][:38]:<40} {e["thread_url"]}')


if __name__ == "__main__":
    main()
