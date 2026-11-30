#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成登录受限清理的 HTML 汇总。"""
import html
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
CLEAN = json.loads((ROOT / "keylol_forum_login_cleanup_report.json").read_text(encoding="utf-8"))
PROBE = json.loads((ROOT / "keylol_forum_login_probe.json").read_text(encoding="utf-8"))
VERIFY = json.loads((ROOT / "keylol_forum_login_verify.json").read_text(encoding="utf-8"))
DETAIL = {x["tid"]: x for x in json.loads((ROOT / "keylol_forum_detail.json").read_text(encoding="utf-8"))}
OUT = ROOT / "keylol_forum_login_summary.html"

e = html.escape
open_n = sum(1 for x in PROBE if x.get("status") == "open")
blocked_n = sum(1 for x in PROBE if x.get("status") == "blocked")
unknown_n = sum(1 for x in PROBE if x.get("status") == "unknown")


def thread_title(x):
    return DETAIL.get(x["tid"], {}).get("title") or x["title"]


def rows(items, cols):
    out = []
    for x in items:
        out.append("<tr>" + "".join(f"<td>{e(str(c(x)))}</td>" for c in cols) + "</tr>")
    return "\n".join(out)


replaced_rows = rows(
    CLEAN["replaced"],
    [lambda x: x["tid"], thread_title, lambda x: x["url"],
     lambda x: len(x["alt_urls"])],
)
removed_rows = rows(
    CLEAN["removed"],
    [lambda x: x["tid"], thread_title, lambda x: len(x["extracted"])],
)

deleted = [p for p in CLEAN.get("deleted_configs", []) if p.startswith("config/")]
deleted_text = "<br>".join(e(p) for p in deleted) or "无"

doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>Keylol f257 登录受限条目清理报告</title>
<style>
body {{ font-family: "Microsoft YaHei", system-ui, sans-serif; margin: 32px; color: #1f2329; background: #fff; }}
h1 {{ font-size: 22px; margin-bottom: 8px; }}
h2 {{ font-size: 17px; margin-top: 28px; }}
.meta {{ color: #646a73; margin-bottom: 20px; }}
.cards {{ display: flex; gap: 14px; flex-wrap: wrap; margin: 18px 0; }}
.card {{ border: 1px solid #dcdfe6; border-radius: 8px; padding: 14px 18px; min-width: 130px; }}
.card b {{ display: block; font-size: 26px; margin-bottom: 4px; }}
.card span {{ color: #646a73; font-size: 13px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
th, td {{ border: 1px solid #e5e6eb; padding: 7px 9px; text-align: left; vertical-align: top; word-break: break-all; }}
th {{ background: #f5f6f7; }}
.ok {{ color: #1a7f37; font-weight: 600; }}
.note {{ background: #fff8e6; border: 1px solid #ffe0a3; border-radius: 6px; padding: 12px; margin: 16px 0; }}
</style>
</head>
<body>
<h1>Keylol f257 登录受限条目清理报告</h1>
<div class="meta">匿名扫描本批 754 个 Keylol 帖子，按「真实权限墙」口径处理；通用 UI 文案「请先登录」不算访问受限。</div>
<div class="cards">
  <div class="card"><b>{len(PROBE)}</b><span>扫描帖子</span></div>
  <div class="card"><b>{open_n}</b><span>可匿名访问</span></div>
  <div class="card"><b>{blocked_n}</b><span>权限墙拦截</span></div>
  <div class="card"><b>{unknown_n}</b><span>状态未知</span></div>
  <div class="card"><b>{len(CLEAN['replaced'])}</b><span>改用资源链接</span></div>
  <div class="card"><b>{len(CLEAN['removed'])}</b><span>无资源链接移除</span></div>
</div>
<p>复核结果：<span class="ok">{VERIFY['checked']} 项检查，{VERIFY['failed']} 项失败</span>；当前配置数 {VERIFY['config_total']}，本批剩余补丁 {VERIFY['batch_patches_remaining']} 条。</p>

<div class="note">
  判定说明：只有页面标题为「提示信息」、匿名状态下无 postmessage 正文且明确提示「本帖要求阅读权限高于…」才判定为权限墙。
  仅显示「浏览本版块需要…」但正文可见的帖子未做处理。状态未知的 tid 353482 未命中登录墙，保持原样。
  有 2 条蓝奏云分享页虽未被程序登记为手动下载源，仍按你的口径保留并替换了链接，配置说明里写了手动下载提示。
  清空后的配置已直接删除（config 与 dist/config 各一份，共 16 个文件）；删除前曾因另一个 agent 并发操作被恢复，确认其停止占用后已重新删除并复核。
</div>

<h2>改用资源链接的条目（{len(CLEAN['replaced'])}）</h2>
<table><thead><tr><th>TID</th><th>原标题</th><th>新资源链接</th><th>备用链接数</th></tr></thead>
<tbody>{replaced_rows}</tbody></table>

<h2>因无资源链接而移除的条目（{len(CLEAN['removed'])}）</h2>
<table><thead><tr><th>TID</th><th>原标题</th><th>抓到的链接数</th></tr></thead>
<tbody>{removed_rows}</tbody></table>

<h2>因清空而删除的游戏配置（{len(deleted)}）</h2>
<p>{deleted_text}</p>
</body>
</html>
"""
OUT.write_text(doc, encoding="utf-8")
print(OUT)
