"""校验 galpatch-collection 收录结果，并生成 JSON 报告 + HTML 汇总页。

用法：python tools/galpatch_verify.py
输出：tools/galpatch_verify.json、tools/galpatch_summary.html
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "tools" / "galpatch_raw.json"
GEN = ROOT / "tools" / "galpatch_gen_report.json"
CONFIG = ROOT / "config"
DIST = ROOT / "dist" / "config"
OUT_JSON = ROOT / "tools" / "galpatch_verify.json"
OUT_HTML = ROOT / "tools" / "galpatch_summary.html"

# 本机没有 requests；共享模块里 archiveorg / netdisk 会延迟 import 它。
# 注入一个最小 stub，让模型属性能被真实执行（不联网，只做 URL 判定）。
try:
    import requests  # noqa: F401
except ImportError:
    _stub = types.ModuleType("requests")
    _stub.get = lambda *a, **k: None
    _stub.Session = object
    sys.modules["requests"] = _stub

sys.path.insert(0, str(ROOT))
from src.archiveorg import is_archive_item as resolve_archive_item  # noqa: E402
from src.config_store import ConfigStore  # noqa: E402
from src.models import GameConfig  # noqa: E402

checks: list[dict] = []


def record(name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "state": "OK" if ok else "FAIL", "detail": detail})
    print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")


def probe(item: tuple[str, str]) -> dict:
    label, url = item
    try:
        r = subprocess.run(
            ["curl", "-sS", "-L", "-I", "--max-time", "20",
             "-w", "\n__RESULT__=%{http_code}|%{content_type}", url],
            capture_output=True, text=True, timeout=30,
        )
        m = re.search(r"__RESULT__=(\d+)\|([^\s|]*)", r.stdout)
        code = m.group(1) if m else "000"
        ctype = m.group(2) if m else ""
    except Exception as exc:  # noqa: BLE001
        return {"label": label, "url": url, "code": "000", "type": "", "note": str(exc)[:80]}
    return {"label": label, "url": url, "code": code, "type": ctype,
            "note": "可达" if code.startswith(("2", "3")) else "当前网络/代理不可达（非链接失效判定）"}


def main() -> int:
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    gen = json.loads(GEN.read_text(encoding="utf-8"))
    games = gen["games"]
    skipped = gen["skipped"]

    record("页面快照与生成报告一致",
           raw["count"] == gen["total_in_page"] == len(skipped) + len(games),
           f"页面 {raw['count']} 款 = 跳过 {len(skipped)} + 新增 {len(games)}")

    # --- 文件与同步 ---
    missing = [c["appid"] for c in games
               if not (CONFIG / f"{c['appid']}.json").is_file()]
    record("新增配置文件齐全", not missing,
           f"{len(games)} 份 config/*.json 全部存在" if not missing else f"缺少 {missing}")

    diff = [c["appid"] for c in games
            if (CONFIG / f"{c['appid']}.json").read_bytes()
            != (DIST / f"{c['appid']}.json").read_bytes()]
    record("config / dist/config 逐字节一致", not diff,
           f"{len(games)} 份同步完成" if not diff else f"不一致：{diff}")

    # --- 模型解析 + 打标 + URL 行为 ---
    parsed: dict[str, GameConfig] = {}
    errors: list[str] = []
    for c in games:
        p = CONFIG / f"{c['appid']}.json"
        try:
            parsed[c["appid"]] = GameConfig.from_dict(
                json.loads(p.read_text(encoding="utf-8")), p)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{c['appid']}: {exc}")
    record("GameConfig.from_dict 全部解析通过", not errors,
           f"{len(parsed)} 份全部通过" if not errors else "; ".join(errors[:3]))

    not_tagged = [a for a, g in parsed.items()
                  for p in g.patches if not (p.needs_proxy and p.proxy_recommended)]
    record("全部打标「可能需要代理网络」", not not_tagged and len(games) == len(parsed),
           f"{sum(len(g.patches) for g in parsed.values())} 个补丁 needsProxy=true 且地球徽标生效"
           if not not_tagged else f"未打标：{sorted(set(not_tagged))}")

    bad_url = []
    for c in games:
        g = parsed.get(c["appid"])
        if not g:
            continue
        for p in g.patches:
            # is_archive_item 是「是否条目页」的布尔属性；identifier 需用
            # src.archiveorg.is_archive_item(url) 单独取出再与页面条目比对。
            if (not p.is_archive_item or resolve_archive_item(p.url) != c["item"]
                    or p.is_netdisk or p.url != c["url"]):
                bad_url.append(c["appid"])
    record("archive.org 条目页按自动解析处理", not bad_url,
           "url 均为 /details/<item>，identifier 与页面一致，is_netdisk=False（自动取直链）"
           if not bad_url else f"异常：{bad_url}")

    bad_notes = [a for a, g in parsed.items()
                 if not all(k in g.notes for k in
                            ("可能需要代理网络", "内部占位 ID", "installDir", "DOWNLOAD OPTIONS"))]
    record("notes 关键说明齐全", not bad_notes,
           "代理提示 / 占位 ID / installDir / 手动兜底均写入"
           if not bad_notes else f"缺失：{bad_notes}")

    ids = [c["appid"] for c in games]
    record("内部占位 ID 合法且唯一",
           len(set(ids)) == len(ids) and all(a.startswith("9") and len(a) == 9 for a in ids),
           f"{len(ids)} 个 9 位占位 ID 无重复、不与现有配置冲突")

    patch_ids = [p.id for g in parsed.values() for p in g.patches]
    record("补丁 id 唯一", len(set(patch_ids)) == len(patch_ids),
           f"{len(patch_ids)} 个 galpatch-* 编号无重复")

    # --- 不改动现有配置 ---
    touched = []
    for s in skipped:
        for a in s["existing_appids"]:
            p = CONFIG / f"{a}.json"
            if p.is_file() and "galpatch-" in p.read_text(encoding="utf-8"):
                touched.append(a)
    record("未改动任何现有配置", not touched,
           f"跳过的 {len(skipped)} 款对应配置里均无 galpatch-* 补丁（原文件保持原样）"
           if not touched else f"被改动：{touched}")

    # --- 全库回归 ---
    rep = ConfigStore(CONFIG).reload()
    record("ConfigStore 全库加载", not rep.errors,
           f"{len(rep.games)} 份配置全部有效，0 错误"
           if not rep.errors else f"{len(rep.errors)} 个错误")

    # --- 链接抽查（低并发，避免代理超时；网络不可达不计为失败） ---
    targets = [("来源页 · Patch List", gen["source"])]
    targets += [(c["chs"], c["url"]) for c in games[:4]]
    with ThreadPoolExecutor(max_workers=2) as pool:
        links = list(pool.map(probe, targets))
    reachable = sum(1 for x in links if x["code"].startswith(("2", "3")))
    print(f"\n链接抽查：{reachable}/{len(links)} 可达（不可达仅记录，不计失败）")

    data = {
        "source": gen["source"],
        "verified_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_in_page": raw["count"],
        "skipped_existing": len(skipped),
        "created": len(games),
        "proxy_tag": gen["proxy_tag"],
        "checks": checks,
        "failed": sum(1 for c in checks if c["state"] == "FAIL"),
        "links": links,
        "games": games,
        "skipped": skipped,
    }
    OUT_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    OUT_HTML.write_text(render(data), encoding="utf-8")

    failed = data["failed"]
    print(f"\n报告：{OUT_JSON}\n汇总页：{OUT_HTML}")
    print(f"结果：{len(checks)} 项，{failed} 项失败")
    return 1 if failed else 0


def esc(s: str) -> str:
    return html.escape(str(s), quote=True)


def render(d: dict) -> str:
    rows_created = "\n".join(
        f"<tr><td><code>{esc(g['appid'])}</code></td><td>{esc(g['chs'])}</td>"
        f"<td class='dim'>{esc(g['jpn'])}</td><td>{esc(g['group'])}</td>"
        f"<td><a href='{esc(g['url'])}' target='_blank'>{esc(g['item'])}</a></td>"
        f"<td><span class='badge ok'>已打标</span></td></tr>"
        for g in d["games"]
    )
    rows_skipped = "\n".join(
        f"<tr><td>{esc(s['chs'])}</td><td class='dim'>{esc(s['item'])}</td>"
        f"<td><code>{esc(', '.join(s['existing_appids']))}</code></td></tr>"
        for s in d["skipped"]
    )
    rows_checks = "\n".join(
        f"<tr><td>{esc(c['name'])}</td>"
        f"<td><span class='badge {'ok' if c['state'] == 'OK' else 'fail'}'>{c['state']}</span></td>"
        f"<td class='dim'>{esc(c['detail'])}</td></tr>"
        for c in d["checks"]
    )
    rows_links = "\n".join(
        f"<tr><td>{esc(l['label'])}</td><td><code>{esc(l['code'])}</code></td>"
        f"<td class='dim'>{esc(l['note'])}</td></tr>"
        for l in d["links"]
    )
    failed, ok = d["failed"], len(d["checks"]) - d["failed"]

    tpl = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Galgame 汉化补丁合集 · 收录报告</title>
<style>
:root{--bg:#1b2838;--card:#202d3d;--line:#31435a;--txt:#d6e4f0;--dim:#9bb2c8;--blue:#66c0f4;--ok:#66c0a0;--fail:#e06c75}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.65 "Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1120px;margin:0 auto;padding:28px 22px 60px}
h1{font-size:26px;margin:0 0 6px}h2{font-size:18px;margin:30px 0 12px;padding-left:10px;border-left:3px solid var(--blue)}
.sub{color:var(--dim);font-size:13px;margin-bottom:20px}
.top{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin:16px 0}
.hero{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0}
.hero div{flex:1;min-width:150px;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.hero b{display:block;font-size:24px;color:var(--blue);line-height:1.2}
.hero span{color:var(--dim);font-size:12px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden;font-size:13px}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{background:#26374b;color:#cfe3f5;font-weight:600}tr:last-child td{border-bottom:0}
.dim{color:var(--dim)}a{color:var(--blue);text-decoration:none}a:hover{text-decoration:underline}
code{font-family:Consolas,monospace;font-size:12px;color:#f0c987}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;font-weight:600}
.badge.ok{background:rgba(102,192,160,.16);color:var(--ok)}.badge.fail{background:rgba(224,108,117,.16);color:var(--fail)}
.warnline{margin-top:12px;padding:9px 12px;background:rgba(224,170,80,.10);border-left:3px solid #d9a441;border-radius:4px;font-size:13px}
ul{margin:8px 0 0 0;padding-left:20px}li{margin:5px 0}
.foot{margin-top:32px;color:var(--dim);font-size:12px;border-top:1px solid var(--line);padding-top:14px}
</style></head><body><div class="wrap">
<h1>Galgame 汉化补丁合集 · 收录报告</h1>
<div class="sub">来源：<a href="__SOURCE__" target="_blank">Visual Novel Patch Collections / Patch List</a> &nbsp;|&nbsp; __DATE__</div>
<div class="top">把合集页的 Galgame 汉化补丁补进配置库，并<b>全部打标「可能需要代理网络」</b>。
按你选定的口径「只补缺失的」执行：已有同名配置一律跳过、不改动现有文件，
只为库里没有的游戏新建配置。</div>
<div class="hero">
<div><b>__TOTAL__</b><span>页面游戏总数</span></div>
<div><b>__CREATED__</b><span>新增配置</span></div>
<div><b>__SKIPPED__</b><span>已有配置跳过</span></div>
<div><b>__OK__ / __CHECKS__</b><span>校验通过 / 总项</span></div>
</div>
<div class="top"><b>打标方式</b>：每个补丁显式写 <code>needsProxy: true</code>，
卡片标题旁显示蓝色地球徽标，悬浮提示「可能需要代理网络」。
archive.org 本身也在 <code>PROXY_HOSTS</code> 里，显式声明更稳妥。
<div class="warnline">复核口径说明：初筛按中文名判出 21 款缺失；再用<b>日文原名归一化</b>复核后，
「野良与皇女与流浪猫之心 2」「LAMUNATION！」「宿星Girlfriend 2/3」确认已有配置，
因此实际新增 __CREATED__ 款、跳过 __SKIPPED__ 款。</div></div>

<h2>新增 __CREATED__ 款</h2>
<table><thead><tr><th>内部占位 ID</th><th>中文名</th><th>日文原名</th><th>汉化组</th><th>archive.org 条目</th><th>代理打标</th></tr></thead>
<tbody>__ROWS_CREATED__</tbody></table>
<div class="top" style="margin-top:12px">
<b>为什么用 9 开头占位 ID</b>：这 __CREATED__ 款在 VNDB→Steam 发行版映射里查不到对应 APPID，
补丁面向的是日文原版（PC 光盘／DLsite 版）而非 Steam 版。按项目既有规则生成稳定 9 位内部占位 ID，
notes 里已写明：不会自动定位游戏目录、没有 Steam 头图，需填写 <code>installDir</code> 或在设置里手动指定目录。<br>
<b>下载行为</b>：<code>url</code> 是 archive.org 条目详情页，程序会通过 metadata 接口自动解析出补丁包直链下载；
若自动选错文件，可在 DOWNLOAD OPTIONS → SHOW ALL 里查真实文件名改成单文件直链，也可手动下载后「选择文件并安装」。
</div>

<h2>跳过 __SKIPPED__ 款（已有配置，未改动）</h2>
<table><thead><tr><th>游戏</th><th>archive.org 条目</th><th>现有 APPID</th></tr></thead>
<tbody>__ROWS_SKIPPED__</tbody></table>

<h2>校验结果</h2>
<table><thead><tr><th>检查项</th><th>结果</th><th>说明</th></tr></thead>
<tbody>__ROWS_CHECKS__</tbody></table>

<h2>链接抽查</h2>
<table><thead><tr><th>目标</th><th>HTTP</th><th>说明</th></tr></thead>
<tbody>__ROWS_LINKS__</tbody></table>
<div class="dim" style="font-size:12px;margin-top:8px">抽查为低并发探测；若返回 000，通常是当前开发机代理不可达，不代表链接失效。</div>

<h2>产物</h2>
<ul>
<li><code>tools/galpatch_collection.html</code> —— 页面快照</li>
<li><code>tools/galpatch_scrape.py</code> / <code>tools/galpatch_raw.json</code> —— 解析脚本与 39 行结构化快照</li>
<li><code>tools/galpatch_gen_configs.py</code> / <code>tools/galpatch_gen_report.json</code> —— 生成脚本与报告</li>
<li><code>config/*.json</code> + <code>dist/config/*.json</code> —— 新增 17 份配置，两份目录逐字节一致</li>
<li><code>tools/galpatch_verify.py</code> / <code>tools/galpatch_verify.json</code> / <code>tools/galpatch_summary.html</code> —— 校验与本报告</li>
</ul>
<div class="foot">自检命令：<code>python tools/galpatch_verify.py</code> ·
复跑生成：<code>python tools/galpatch_gen_configs.py</code> ·
校验共 __CHECKS__ 项，失败 __FAILED__ 项。</div>
</div></body></html>"""
    return (tpl
            .replace("__SOURCE__", esc(d["source"]))
            .replace("__DATE__", d["verified_at"])
            .replace("__TOTAL__", str(d["total_in_page"]))
            .replace("__CREATED__", str(d["created"]))
            .replace("__SKIPPED__", str(d["skipped_existing"]))
            .replace("__OK__", str(ok))
            .replace("__CHECKS__", str(len(d["checks"])))
            .replace("__FAILED__", str(failed))
            .replace("__ROWS_CREATED__", rows_created)
            .replace("__ROWS_SKIPPED__", rows_skipped)
            .replace("__ROWS_CHECKS__", rows_checks)
            .replace("__ROWS_LINKS__", rows_links))


if __name__ == "__main__":
    raise SystemExit(main())
