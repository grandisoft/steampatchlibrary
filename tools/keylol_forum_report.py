#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 f257 版块「有效且未添加」资源清单报告（只出报告，不写配置）。"""
import json, pathlib, html, datetime, collections, re

# 明显非「单个补丁资源」的公告/汇总类主题
NON_PATCH = re.compile(r"补丁管理器|汇总贴|汇总帖|索引|招募|求汉化|悬赏|站点公告|版规|新人报到")

ROOT = pathlib.Path(__file__).resolve().parent
NEW = json.loads((ROOT / "keylol_forum_new.json").read_text(encoding="utf-8"))
LINKS = {r["tid"]: r for r in json.loads((ROOT / "keylol_forum_links.json").read_text(encoding="utf-8"))}
DL = {r["url"]: r for r in json.loads((ROOT / "keylol_forum_dlcheck.json").read_text(encoding="utf-8"))}


def dl_state(url):
    r = DL.get(url)
    if not r:
        return "未测"
    if r.get("http") in (404, 410):
        return "失效"
    return "可达"


def build():
    rows = []
    for t in NEW:
        tid = t["tid"]
        lk = LINKS.get(tid, {})
        st = lk.get("status", "")
        if st != "alive":
            continue
        dls = lk.get("downloads", [])
        states = [dl_state(u) for u in dls]
        # 有效性：帖子存活即有效；检测到下载链接时，只要有一条可达就标记
        any_ok = any(s == "可达" for s in states)
        all_dead = bool(dls) and all(s == "失效" for s in states)
        if NON_PATCH.search(t["title"]):
            verdict = "非补丁公告"
        elif all_dead:
            verdict = "下载链接失效"
        else:
            verdict = "可添加"
        rows.append({
            "tid": tid, "title": t["title"], "url": t["url"],
            "time": t.get("time", ""),
            "thread_title": lk.get("title", ""),
            "download_count": len(dls),
            "dl_ok": states.count("可达"),
            "dl_dead": states.count("失效"),
            "downloads": dls[:3],
            "verdict": verdict,
        })
    rows.sort(key=lambda x: (x["time"] or "", int(x["tid"])), reverse=True)
    return rows


def render(rows):
    add = [r for r in rows if r["verdict"] == "可添加"]
    dead = [r for r in rows if r["verdict"] != "可添加"]
    e = html.escape
    s = ["<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'><title>Keylol f257 未添加资源检测</title>",
         "<style>body{font-family:-apple-system,'Segoe UI',sans-serif;margin:24px;color:#222;background:#fff}",
         "h1{font-size:22px}h2{font-size:17px;margin-top:28px;border-bottom:2px solid #eee;padding-bottom:6px}",
         "table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid #ddd;padding:6px 9px;text-align:left}",
         "th{background:#f5f7fa}tr:nth-child(even){background:#fafbfc}",
         ".small{color:#888;font-size:12px}a{color:#06c;text-decoration:none}</style></head><body>",
         "<h1>Keylol f257「华语汉化」版块 — 有效且未添加资源检测</h1>",
         f"<p class='small'>来源 https://keylol.com/f257-1 （全 168 页）｜生成 {datetime.datetime.now():%Y-%m-%d %H:%M} ｜ "
         f"未收录补丁主题 {len(rows)}，其中有效可添加 <b>{len(add)}</b>，下载失效 {len(dead)}</p>",
         f"<h2>可添加清单（{len(add)}）</h2>",
         "<table><tr><th>发布时间</th><th>标题</th><th>下载链接数</th><th>可达/失效</th><th>链接</th></tr>"]
    for r in add:
        s.append(f"<tr><td>{e(r['time'][:10])}</td><td>{e(r['title'][:80])}</td>"
                 f"<td>{r['download_count']}</td><td>{r['dl_ok']}/{r['dl_dead']}</td>"
                 f"<td><a href='{e(r['url'])}' target='_blank'>打开</a></td></tr>")
    s.append("</table>")
    s.append(f"<h2>下载链接失效（{len(dead)}）</h2>")
    s.append("<table><tr><th>标题</th><th>链接</th></tr>")
    for r in dead:
        s.append(f"<tr><td>{e(r['title'][:80])}</td><td><a href='{e(r['url'])}' target='_blank'>打开</a></td></tr>")
    s.append("</table></body></html>")
    return "\n".join(s)


def main():
    rows = build()
    add = sum(1 for r in rows if r["verdict"] == "可添加")
    (ROOT / "keylol_forum_report.json").write_text(
        json.dumps({"source": "https://keylol.com/f257-1", "total": len(rows),
                    "addable": add, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    (ROOT / "keylol_forum_summary.html").write_text(render(rows), encoding="utf-8")
    print("threads checked", len(NEW), "alive unadded", len(rows), "addable", add)


if __name__ == "__main__":
    main()
