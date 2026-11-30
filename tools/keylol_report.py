#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汇总 Keylol 汇总帖的资源分析：有效 / 重复 / 无下载 / 完整包 / 无 APPID。

生成：
  tools/keylol_report.json  结构化清单
  tools/keylol_summary.html 可浏览的汇总页
"""
import json, pathlib, re, html, datetime

ROOT = pathlib.Path(__file__).resolve().parent
RAW = json.loads((ROOT / "keylol_raw.json").read_text(encoding="utf-8"))
LINKS = {r["tid"]: r for r in json.loads((ROOT / "keylol_links.json").read_text(encoding="utf-8"))}
_app_path = ROOT / "keylol_appids.json"
APPS = ({r["appid"]: r for r in json.loads(_app_path.read_text(encoding="utf-8"))}
        if _app_path.exists() else {})
ENTRIES = RAW["entries_data"]

# 现有库
existing_appids = {p.stem for p in (ROOT.parent / "config").glob("[0-9]*.json")}
existing_tids = set()
for f in (ROOT.parent / "config").glob("[0-9]*.json"):
    try:
        c = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        continue
    for p in c.get("patches", []):
        m = re.search(r"keylol\.com/t(\d+)-", p.get("url", ""))
        if m:
            existing_tids.add(m.group(1))


def build():
    """与 keylol_gen_configs.py 的 select() 完全一致的筛选口径。"""
    import re as _re
    DL = {r["url"]: r for r in json.loads((ROOT / "keylol_dlcheck.json").read_text(encoding="utf-8"))}
    # 用生成前的基线判断「已收录同帖」，避免读到生成后的配置
    BASE = json.loads((ROOT / "keylol_baseline.json").read_text(encoding="utf-8"))
    base_tids = set()
    for appid in BASE:
        f = ROOT.parent / "config" / f"{appid}.json"
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        # 只取基线时期的补丁数量，排除本次新增的条目
        n = BASE.get(appid, {}).get("patches", 0)
        for p in c.get("patches", [])[:n]:
            m = _re.search(r"keylol\.com/t(\d+)-", p.get("url", ""))
            if m:
                base_tids.add(m.group(1))

    def norm(u):
        return _re.sub(r"(https?://)(?:[a-z0-9-]+\.)?(?:545c|474b)\.com",
                       r"\1url93.ctfile.com", u, flags=_re.I)

    def dlok(u):
        r = DL.get(norm(u))
        if not r:
            return None
        return r.get("http") not in (404, 410)

    rows = []
    seen_tid = set()
    for e in ENTRIES:
        tid = e.get("tid", "")
        lk = LINKS.get(tid, {})
        appid = e.get("appid", "")
        ap = APPS.get(appid, {})
        reasons = []
        if tid in seen_tid:
            reasons.append("帖内重复")
        seen_tid.add(tid)
        if tid in base_tids:
            reasons.append("已收录同帖")
        if not appid:
            reasons.append("无APPID")
        if lk.get("status") == "dead":
            reasons.append("帖子失效")
        if lk.get("status") in ("unknown", "error"):
            reasons.append("探测异常")
        dls = lk.get("downloads", [])
        if dls and all(dlok(u) is False for u in dls):
            reasons.append("下载链接失效")
        if lk.get("fullgame_hint"):
            reasons.append("疑似完整包")
        verdict = "可添加" if not reasons else "排除"
        rows.append({
            "name": e["name"], "appid": appid, "tid": tid,
            "appid_zh": ap.get("zh", ""), "appid_valid": ap.get("valid", False),
            "thread_url": e["thread_url"],
            "thread_title": lk.get("title", ""),
            "thread_status": lk.get("status", ""),
            "downloads": lk.get("download_count", 0),
            "download_sample": (lk.get("downloads") or [])[:2],
            "fullgame_hint": lk.get("fullgame_hint", False),
            "verdict": verdict, "reasons": reasons,
        })
    return rows


def esc(s):
    return html.escape(str(s or ""))


def render_html(rows):
    addable = [r for r in rows if r["verdict"] == "可添加"]
    from collections import Counter
    rc = Counter(r2 for r in rows for r2 in r["reasons"])
    css = """<style>
body{font-family:-apple-system,"Segoe UI",sans-serif;margin:24px;color:#222;background:#fff}
h1{font-size:22px} h2{font-size:17px;margin-top:28px;border-bottom:2px solid #eee;padding-bottom:6px}
table{border-collapse:collapse;width:100%;font-size:13px} th,td{border:1px solid #ddd;padding:6px 9px;text-align:left;vertical-align:top}
th{background:#f5f7fa} tr:nth-child(even){background:#fafbfc}
.ok{color:#067d17;font-weight:600} .no{color:#b00}
.tag{display:inline-block;background:#eef2f7;border-radius:4px;padding:1px 6px;margin:1px;font-size:11px;color:#555}
.small{color:#888;font-size:12px} a{color:#06c;text-decoration:none}
</style>"""
    parts = ["<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'><title>Keylol 汇总帖资源分析</title>", css, "</head><body>"]
    parts.append("<h1>Keylol「华语汉化板块 汇总」资源分析</h1>")
    parts.append(f"<p class='small'>来源：https://keylol.com/t675265-1-1 ｜ 生成：{datetime.datetime.now():%Y-%m-%d %H:%M} ｜ "
                 f"共解析 {len(rows)} 条，可添加 <b>{len(addable)}</b> 条</p>")
    parts.append("<h2>排除原因统计</h2><table><tr><th>原因</th><th>条数</th></tr>")
    for k, v in rc.most_common():
        parts.append(f"<tr><td>{esc(k)}</td><td>{v}</td></tr>")
    parts.append("</table>")

    parts.append(f"<h2>可添加清单（{len(addable)}）</h2>")
    parts.append("<table><tr><th>游戏名 / Steam 名</th><th>APPID</th><th>帖子</th><th>下载数</th><th>链接</th></tr>")
    for r in addable:
        nm = esc(r["appid_zh"] or r["name"])
        parts.append(f"<tr><td>{nm}</td><td>{esc(r['appid'])}</td>"
                     f"<td>{esc(r['thread_title'][:70])}</td><td>{r['downloads']}</td>"
                     f"<td><a href='{esc(r['thread_url'])}' target='_blank'>打开</a></td></tr>")
    parts.append("</table>")

    excluded = [r for r in rows if r["verdict"] != "可添加"]
    parts.append(f"<h2>排除清单（{len(excluded)}）</h2>")
    parts.append("<table><tr><th>游戏名</th><th>APPID</th><th>原因</th><th>链接</th></tr>")
    for r in excluded[:600]:
        tags = "".join(f"<span class='tag'>{esc(x)}</span>" for x in r["reasons"])
        parts.append(f"<tr><td>{esc(r['name'][:45])}</td><td>{esc(r['appid'])}</td>"
                     f"<td>{tags}</td><td><a href='{esc(r['thread_url'])}' target='_blank'>打开</a></td></tr>")
    if len(excluded) > 600:
        parts.append(f"<tr><td colspan='4'>…另有 {len(excluded)-600} 条，见 JSON</td></tr>")
    parts.append("</table></body></html>")
    return "\n".join(parts)


def main():
    rows = build()
    (ROOT / "keylol_report.json").write_text(
        json.dumps({"source": "https://keylol.com/t675265-1-1",
                    "total": len(rows),
                    "addable": sum(r["verdict"] == "可添加" for r in rows),
                    "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    (ROOT / "keylol_summary.html").write_text(render_html(rows), encoding="utf-8")
    from collections import Counter
    print("total", len(rows), "addable", sum(r["verdict"] == "可添加" for r in rows))
    print("reasons", Counter(x for r in rows for x in r["reasons"]).most_common())
    print("wrote keylol_report.json / keylol_summary.html")


if __name__ == "__main__":
    main()
