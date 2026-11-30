#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""f257 首页新帖差集 + 匿名抓取正文：提取 APPID、下载链接、登录墙状态。"""
import json, pathlib, re, html, time, urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
PROJECT = ROOT.parent
PAGE = ROOT / "keylol_f257_p1_latest.html"
OUT = ROOT / "keylol_new_probe.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
GLOBAL = {"4622110", "5164110"}
APPID_RE = re.compile(r"steampowered\.com/app/(\d+)")
STEAM_STATIC = re.compile(r"steamstatic\.com/steam/apps/(\d+)")
STEAM_PROTO = re.compile(r"steam://(?:run|install)/(\d+)")
NETDISK = re.compile(r"pan\.baidu\.com|yun\.baidu\.com|aliyundrive|pan\.quark\.cn|"
                     r"cloud\.189\.cn|ctfile\.com|545c\.com|474b\.com|\.rar\b|\.7z\b|\.zip\b|"
                     r"attachment\.php\?aid=|kdocs\.cn|drive\.google\.com|mega\.nz|onedrive|1drv\.ms|"
                     r"codebay\.in|ali213|gamersky|kuai\.xunlei\.com|verycd\.com|115\.com|lanzou|"
                     r"pan\.xunlei\.com|dl\.nedmay\.com|mediafire|uploaded\.net|catbox\.moe|workupload|pixeldrain|"
                     r"github\.com", re.I)
DEAD = re.compile(r"该主题不存在|帖子不存在|指定的主题不存在|主题已被删除|您访问的页面不存在|该帖已被屏蔽|内容已被删除", re.I)
FULLGAME = re.compile(r"(完整游戏|游戏完整版|完整版游戏|免安装完整|学习版|硬盘版|游戏本体|未加密版|破解版)", re.I)
NON_PATCH = re.compile(r"补丁管理器|汇总贴|汇总帖|索引|招募|求汉化|悬赏|站点公告|版规|新人报到|汉化心得|AI游戏汉化skill", re.I)


def strip(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def clean_title(t):
    t = re.sub(r"^\s*(【[^】]*】|\[[^\]]*\])\s*", "", t)
    m = re.search(r"《([^》]+)》", t)
    if m:
        return m.group(1).strip()
    t = re.sub(r"\s*(AI)?(简体|繁体)?(中文|汉化|汉化补丁|补丁|简中|繁中|绿色版|完整版).*$", "", t)
    t = re.sub(r"\s*v?\d+(\.\d+)*.*$", "", t)
    return t.strip(" -—《》[]【】") or t.strip()


def known_tids():
    known = set()
    old = json.loads((ROOT / "keylol_forum.json").read_text(encoding="utf-8"))
    for r in old.get("threads", []):
        known.add(str(r["tid"]))
    for fn in ("keylol_forum_added_tids.json", "keylol_raw.json", "keylol_forum_links.json"):
        p = ROOT / fn
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, list):
            for r in d:
                if isinstance(r, dict) and r.get("tid"):
                    known.add(str(r["tid"]))
        elif isinstance(d, dict):
            known.update(str(x) for x in d.get("tids", []))
    # 当前配置（含其他 agent 新增）
    for d in (PROJECT / "config", PROJECT / "dist" / "config"):
        for f in d.glob("*.json"):
            try:
                s = f.read_text(encoding="utf-8")
            except Exception:
                continue
            if "keylol" not in s:
                continue
            try:
                c = json.loads(s)
            except Exception:
                continue
            for p in c.get("patches", []):
                m = re.search(r"keylol\.com/t(\d+)-", str(p.get("url", "")))
                if m:
                    known.add(m.group(1))
                m = re.match(r"keylol-(\d+)$", str(p.get("id", "")))
                if m:
                    known.add(m.group(1))
    return known


def probe(t):
    tid = t["tid"]
    url = f"https://keylol.com/t{tid}-1-1"
    for a in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            h = op.open(req, timeout=35).read().decode("utf-8", "replace")
            break
        except Exception as e:
            if a == 2:
                return dict(t, status="error", error=str(e)[:120])
            time.sleep(1.2 * (a + 1))
    tm = re.search(r"<title>(.*?)</title>", h, re.S | re.I)
    title = strip(tm.group(1)) if tm else ""
    title = re.sub(r"\s*-\s*华语汉化.*$", "", title)
    title = re.sub(r"\s+-\s+其乐 Keylol.*$", "", title)
    has_post = 'id="postmessage_' in h
    dead_m = DEAD.search(h)
    # 严格登录墙：提示信息页 + 无正文 + 权限提示
    wall = False
    if not has_post and (title == "提示信息" or "您需要先登录才能继续本操作" in h or "阅读权限高于" in h or "抱歉，本帖要求阅读权限" in h):
        wall = True
    bodies = re.findall(r'id="postmessage_\d+"(.*?)(?=id="postmessage_\d+"|\Z)', h, re.S)
    dl = []
    for b in bodies[:4]:
        for u in re.findall(r'(?:href|value)=["\'](https?://[^"\']+)', b):
            u = html.unescape(u)
            if NETDISK.search(u):
                dl.append(u)
        for u in re.findall(r"(?:href|value)=[\"'](attachment\.php\?aid=\d+)", b):
            dl.append(u)
    dl = list(dict.fromkeys(dl))
    ids = APPID_RE.findall(h) + STEAM_STATIC.findall(h) + STEAM_PROTO.findall(h)
    ids = [x for x in ids if x.isdigit() and int(x) >= 10]
    real = next((x for x in ids if x not in GLOBAL), "")
    return dict(t, status="dead" if dead_m else ("login_wall" if wall else ("alive" if has_post else "unknown")),
                page_title=title, posts=len(bodies), downloads=dl[:10],
                appid=real, appid_candidates=list(dict.fromkeys(ids))[:8],
                fullgame_hint=bool(FULLGAME.search(title)), detected_title=title)


def main():
    import keylol_forum_parse as KP
    rows = KP.parse(PAGE.read_text(encoding="utf-8"))
    known = known_tids()
    new = [r for r in rows if r["tid"] not in known]
    tasks = [r for r in new if r.get("type") == "汉化补丁" and not NON_PATCH.search(r["title"])]
    print("page rows", len(rows), "new", len(new), "tasks", len(tasks), flush=True)
    print("skipped", [(r["tid"], r["type"], r["title"][:40]) for r in new if r not in tasks], flush=True)
    results = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(probe, t): t for t in tasks}
        for f in as_completed(futs):
            results.append(f.result())
    results.sort(key=lambda x: x["tid"], reverse=True)
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("STATUS", Counter(r["status"] for r in results))
    print("with appid", sum(1 for r in results if r.get("appid")),
          "with dl", sum(1 for r in results if r.get("downloads")), flush=True)
    for r in results:
        print(r["tid"], r["status"], r.get("appid", ""), r.get("downloads", [])[:1],
              clean_title(r["title"])[:50], flush=True)


if __name__ == "__main__":
    main()
