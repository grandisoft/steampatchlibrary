#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""匿名探测 f257 批次 Keylol 帖子是否真的需要登录/权限才能访问。

判定要点：
- 只认真实拦截页：精确提示语 + 缺少 postmessage 正文，或明确的阅读权限提示。
- 通用 UI 文案「请先登录」单独出现不算登录墙。
"""
import argparse
import html as htmlmod
import json
import pathlib
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
TIDS = json.loads((ROOT / "keylol_forum_added_tids.json").read_text(encoding="utf-8"))
OUT = ROOT / "keylol_forum_login_probe.json"
DUMP = ROOT / "keylol_forum_login_html"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")

TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S | re.I)
POST_RE = re.compile(r'id="postmessage_(\d+)"')

# 明确拦截语：出现这些且没有正文，才是真正的匿名访问受限
EXACT_LOGIN = re.compile(
    r"您需要先登录才能继续本操作|"
    r"请先登录再访问|"
    r"登录后才能继续浏览|"
    r"您没有权限浏览该主题|"
    r"抱歉，您没有权限", re.I)
PERMISSION = re.compile(
    r"抱歉，本帖要求阅读权限高于|"
    r"阅读权限高于\s*\d+|"
    r"该主题仅限|"
    r"本版块需要", re.I)
DEAD = re.compile(
    r"该主题不存在|帖子不存在|指定的主题不存在|主题已被删除|"
    r"您访问的页面不存在|该帖已被屏蔽|内容已被删除", re.I)
# 通用站点 UI 里到处都有，单独出现不能算
GENERIC_LOGIN = re.compile(r"请先登录|登录后|立即登录|登录/注册", re.I)


def clean_title(s):
    s = htmlmod.unescape(s or "")
    s = re.sub(r"\s*-\s*华语汉化.*$", "", s)
    s = re.sub(r"\s+-\s+其乐 Keylol.*$", "", s)
    return s.strip()


def classify(meta):
    """用元数据判定；「浏览本版块需要…」但有正文的页面不算访问受限。"""
    has_post = bool(meta.get("has_post"))
    title = meta.get("title", "")
    perm = meta.get("permission_hint", "")
    exact = meta.get("exact_login", "")
    dead = meta.get("dead_hint", "")
    if dead and not has_post:
        return "blocked", "dead"
    if perm and (not has_post or title == "提示信息" or "阅读权限高于" in perm):
        return "blocked", "permission"
    if exact and not has_post:
        return "blocked", "login"
    return ("open" if has_post else "unknown"), ""


def probe(tid, retries=2, dump=False):
    url = f"https://keylol.com/t{tid}-1-1"
    h = ""
    err = ""
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            h = op.open(req, timeout=35).read().decode("utf-8", "replace")
            err = ""
            break
        except Exception as e:
            err = str(e)[:180]
            if attempt == retries:
                return {"tid": tid, "url": url, "status": "error", "error": err}
            time.sleep(1.0 * (attempt + 1))

    m = TITLE_RE.search(h)
    title = clean_title(m.group(1) if m else "")
    post_ids = POST_RE.findall(h)
    exact = EXACT_LOGIN.search(h)
    perm = PERMISSION.search(h)
    dead = DEAD.search(h)
    generic = GENERIC_LOGIN.search(h)
    has_post = bool(post_ids)

    status, kind = classify({
        "has_post": has_post, "title": title,
        "permission_hint": perm.group(0) if perm else "",
        "exact_login": exact.group(0) if exact else "",
        "dead_hint": dead.group(0) if dead else "",
    })

    r = {
        "tid": tid,
        "url": url,
        "status": status,
        "blocked_kind": kind,
        "title": title[:200],
        "has_post": has_post,
        "post_count": len(post_ids),
        "exact_login": exact.group(0) if exact else "",
        "permission_hint": perm.group(0) if perm else "",
        "dead_hint": dead.group(0) if dead else "",
        "generic_login_hint": generic.group(0) if generic else "",
        "html_len": len(h),
    }
    if dump:
        DUMP.mkdir(exist_ok=True)
        (DUMP / f"{tid}.html").write_text(h, encoding="utf-8")
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--reclassify", action="store_true",
                    help="只用已缓存的元数据重新套用判定规则，不重新抓页面")
    args = ap.parse_args()

    tids = args.only or TIDS
    if args.limit:
        tids = tids[:args.limit]

    results = {}
    if OUT.exists():
        try:
            results = {str(r["tid"]): r for r in json.loads(OUT.read_text(encoding="utf-8"))}
        except Exception:
            results = {}
    if args.reclassify:
        for r in results.values():
            r["status"], r["blocked_kind"] = classify(r)
        OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
        from collections import Counter
        vals = [results[str(t)] for t in tids if str(t) in results]
        print("STATUS", Counter(r.get("status") for r in vals), flush=True)
        print("KIND", Counter(r.get("blocked_kind") for r in vals), flush=True)
        return

    todo = [t for t in tids if args.refresh or str(t) not in results or results[str(t)].get("status") == "error"]
    print(f"total={len(tids)} todo={len(todo)} cached={len(results)}", flush=True)

    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(probe, str(t), 2, args.dump): str(t) for t in todo}
        for fut in as_completed(futs):
            r = fut.result()
            results[r["tid"]] = r
            done += 1
            if done % 50 == 0:
                OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  {done}/{len(todo)}", flush=True)

    OUT.write_text(json.dumps(list(results.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    vals = [results[str(t)] for t in tids if str(t) in results]
    from collections import Counter
    print("STATUS", Counter(r.get("status") for r in vals), flush=True)
    print("KIND", Counter(r.get("blocked_kind") for r in vals), flush=True)
    for r in vals[:20]:
        mark = "BLOCK" if r.get("status") == "blocked" else "OPEN  "
        print(f"{mark} {r['tid']:>8} post={r.get('has_post')} "
              f"kind={r.get('blocked_kind') or '-':10} {r.get('title', '')[:60]}", flush=True)
    if args.dump:
        print(f"html dumped to {DUMP}", flush=True)


if __name__ == "__main__":
    main()
