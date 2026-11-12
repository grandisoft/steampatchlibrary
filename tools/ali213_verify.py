#!/usr/bin/env python3
"""校验本轮游侠汉化补丁配置：结构、唯一性、直链可用性，并生成摘要。

用法：
    python tools/ali213_verify.py --no-network       # 只做静态校验
    python tools/ali213_verify.py                    # 加直链 Range 探测
输出 tools/ali213_verify.json 与 tools/ali213_summary.html
"""
from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MATCHED = ROOT / "build_cache" / "ali213" / "matched.json"
REPORT = ROOT / "tools" / "ali213_gen_report.json"
OUT = ROOT / "tools" / "ali213_verify.json"
SUMMARY = ROOT / "tools" / "ali213_summary.html"
PROBE = ROOT / "build_cache" / "ali213" / "probe.json"
CONFIG = ROOT / "config"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
MAGICS = (b"PK\x03\x04", b"Rar!", b"7z\xbc\xaf\x27\x1c")


def probe(url: str) -> dict:
    try:
        r = subprocess.run(
            ["curl", "-sS", "-L", "--max-time", "8", "-r", "0-7",
             "-A", UA, "-w", "\n__CODE__%{http_code}\n__TYPE__%{content_type}", url],
            capture_output=True, timeout=12,
        )
    except subprocess.TimeoutExpired:
        return {"code": -1, "ctype": "timeout", "magic_ok": False, "head": ""}
    out = r.stdout
    body, _, meta = out.partition(b"\n__CODE__")
    code = re.search(rb"(\d{3})", meta)
    ctype = re.search(rb"__TYPE__([^\n]+)", meta)
    return {
        "code": int(code.group(1)) if code else (r.returncode if r.returncode else 0),
        "ctype": ctype.group(1).decode("ascii", "replace") if ctype else "",
        "magic_ok": body[:8].startswith(MAGICS),
        "head": body[:8].hex(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-network", action="store_true")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--preflight", action="store_true",
                    help="生成配置前先探测全部直链，结果写入 build_cache/ali213/probe.json")
    args = ap.parse_args()

    matched = json.loads(MATCHED.read_text(encoding="utf-8"))["items"]

    if args.preflight:
        urls = sorted({m["url"] for m in matched})
        out: dict[str, dict] = {}
        if PROBE.exists():
            try:
                out = json.loads(PROBE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                out = {}
        todo = [u for u in urls if u not in out]
        print(f"预检 {len(urls)} 个直链（已有 {len(out)}，待查 {len(todo)}）…", flush=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            for i, (u, p) in enumerate(zip(todo, pool.map(probe, todo)), 1):
                out[u] = p
                if i % 200 == 0:
                    PROBE.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
                    print(f"  已探测 {i}/{len(todo)}", flush=True)
        PROBE.parent.mkdir(parents=True, exist_ok=True)
        PROBE.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
        ok = sum(1 for p in out.values()
                 if p.get("code") in (200, 206) and p.get("magic_ok"))
        print(f"可用 {ok}/{len(out)}，已写 {PROBE}", flush=True)
        return 0
    gen = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    touched = {x["appid"] for x in (gen.get("created_list", []) + gen.get("appended_list", []))}
    # 仅校验本次真正生成/追加的配置；被直链预检或排除规则跳过的条目不计入错误。
    skipped_appids = {x.get("appid") for x in gen.get("skipped_list", [])}

    errors: list[str] = []
    seen_urls: dict[str, str] = {}
    rows: list[dict] = []

    for m in matched:
        appid, url, pid = m["appid"], m["url"], m["id"]
        if appid in skipped_appids:
            continue
        if appid not in touched:
            continue
        path = CONFIG / f"{appid}.json"
        if not path.exists():
            errors.append(f"{appid}: 配置文件不存在")
            continue
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"{appid}: JSON 无效 {exc}")
            continue
        if str(cfg.get("appid")) != appid:
            errors.append(f"{appid}: appid 字段与文件名不一致")
        patch = next((x for x in cfg.get("patches", []) if x.get("id") == f"ali213-{pid}"), None)
        if not patch:
            errors.append(f"{appid}: 缺少补丁 ali213-{pid}")
            continue
        for key, val in (("type", "archive"), ("category", "language"),
                         ("archiveFormat", "auto"), ("stripRoot", True),
                         ("backup", True), ("enabled", True)):
            if patch.get(key) != val:
                errors.append(f"{appid}: {key} 应为 {val!r}，实际 {patch.get(key)!r}")
        if patch.get("url") != url:
            errors.append(f"{appid}: url 与匹配结果不一致")
        if url in seen_urls:
            errors.append(f"{appid}: 直链与 {seen_urls[url]} 重复")
        seen_urls[url] = appid
        rows.append({"appid": appid, "id": pid, "name": cfg.get("name"),
                     "title": m["title"], "url": url, "page": m.get("page_url", ""),
                     "created": appid in touched and appid in
                     {x["appid"] for x in gen.get("created_list", [])},
                     "matched_by": m.get("matched_by", "")})

    probes: dict[str, dict] = {}
    if PROBE.exists() and not args.no_network:
        try:
            probes = json.loads(PROBE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            probes = {}
    if not args.no_network:
        missing = [r["url"] for r in rows if r["url"] not in probes]
        if missing:
            with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
                for u, p in zip(missing, pool.map(probe, missing)):
                    probes[u] = p
        for r in rows:
            p = probes.get(r["url"], {})
            r["probe"] = p
            if p.get("code") not in (200, 206):
                errors.append(f"{r['appid']}: 直链 HTTP {p.get('code')}")
            elif not p.get("magic_ok"):
                errors.append(f"{r['appid']}: 直链不是压缩包（head={p.get('head')}）")

    result = {
        "verified_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "https://patch.ali213.net/hanhua/",
        "checked": len(rows),
        "created": sum(1 for r in rows if r["created"]),
        "appended": sum(1 for r in rows if not r["created"]),
        "network_checked": not args.no_network,
        "errors": errors,
        "ok": not errors,
        "rows": rows,
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    tr = "\n".join(
        "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in [
            r["appid"], r["name"], r["title"], "新建" if r["created"] else "追加",
            r["matched_by"], (r.get("probe") or {}).get("code", "-"),
            "OK" if (r.get("probe") or {}).get("magic_ok") else "-",
            f'<a href="{html.escape(r["url"])}">直链</a>',
        ]) + "</tr>" for r in rows)
    SUMMARY.write_text(
        "<!doctype html><meta charset='utf-8'><title>游侠汉化补丁收录校验</title>"
        "<style>body{font:14px/1.6 system-ui;margin:32px;background:#f7f8fa;color:#1b1f24}"
        "table{border-collapse:collapse;width:100%;background:#fff}td,th{border:1px solid #dde1e6;padding:6px 8px}"
        "th{background:#eef1f5}h1{font-size:20px}</style>"
        f"<h1>游侠网汉化补丁收录 · 校验报告</h1>"
        f"<p>来源：patch.ali213.net/hanhua/ ｜ 校验 {len(rows)} 条（新建 {sum(1 for r in rows if r['created'])} / "
        f"追加 {sum(1 for r in rows if not r['created'])}）｜ "
        f"直链探测 {'已做' if not args.no_network else '跳过'} ｜ 错误 {len(errors)} 项</p>"
        f"<p style='color:{'#1a7f37' if not errors else '#c0392b'}'>"
        f"{'全部通过' if not errors else '<br>'.join(html.escape(e) for e in errors)}</p>"
        "<table><tr><th>APPID</th><th>游戏</th><th>补丁</th><th>方式</th><th>匹配依据</th>"
        "<th>HTTP</th><th>包体</th><th>直链</th></tr>" + tr + "</table>",
        encoding="utf-8")
    print(f"校验 {len(rows)} 条，错误 {len(errors)} 项 → {OUT}")
    for e in errors[:20]:
        print("  !", e)
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
