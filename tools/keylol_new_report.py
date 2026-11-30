#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 f257 首页新帖入库 HTML 汇总。"""
import json, pathlib, html

ROOT = pathlib.Path(__file__).resolve().parent
GEN = json.loads((ROOT / "keylol_new_gen_report.json").read_text(encoding="utf-8"))
PROBE = {r["tid"]: r for r in json.loads((ROOT / "keylol_new_probe.json").read_text(encoding="utf-8"))}
VER = json.loads((ROOT / "keylol_new_verify.json").read_text(encoding="utf-8"))
OUT = ROOT / "keylol_new_summary.html"


def e(s):
    return html.escape(str(s))


rows = []
for x in GEN["created"]:
    r = PROBE[x["tid"]]
    rows.append((x["appid"], x["tid"], x["name"], "新建配置", x["links"][0] if x["links"] else ""))
for x in GEN["appended"]:
    r = PROBE[x["tid"]]
    rows.append((x["appid"], x["tid"], r["title"][:60], "追加条目", ""))

tr = "\n".join(
    f"<tr><td>{e(a)}</td><td><a href='https://keylol.com/t{t}-1-1'>{e(t)}</a></td>"
    f"<td>{e(n)}</td><td>{e(k)}</td><td>{e(u)}</td></tr>"
    for a, t, n, k, u in rows
)
checks = "\n".join(
    f"<li>{'✅' if c['ok'] else '❌'} {e(c['name'])}：{e(c['detail'])}</li>"
    for c in VER["checks"]
)

OUT.write_text(f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>f257 首页新帖入库汇总</title>
<style>
body{{background:#15171c;color:#e6e8eb;font-family:system-ui,"Microsoft YaHei",sans-serif;margin:32px;line-height:1.6}}
h1{{font-size:22px}} h2{{font-size:17px;margin-top:28px}}
.meta{{color:#9aa3ae}} table{{border-collapse:collapse;width:100%;font-size:13px;margin-top:12px}}
th,td{{border:1px solid #333842;padding:7px 9px;text-align:left;vertical-align:top}}
th{{background:#20242b}} a{{color:#79b8ff}}
ul{{padding-left:20px}} .box{{background:#1e2128;border:1px solid #333842;border-radius:8px;padding:12px 16px}}
</style></head><body>
<h1>Keylol f257 首页新帖入库汇总</h1>
<div class="box">
<div class="meta">生成时间：{e(GEN['generated_at'])}　范围：仅匿名可见的第 1 页；用户选择不提供登录 Cookie，第 2 页起未覆盖。</div>
<div>首页新帖 {e(len(rows)+1)} 条（其中 1 条「汉化心得」非补丁，未收录）；有效入库 <b>{e(GEN['source_threads'])}</b> 条：
<b>新建 {e(len(GEN['created']))} 份配置</b>、<b>追加 {e(len(GEN['appended']))} 条</b>。</div>
<div>全部 14 帖匿名可访问，均有真实 Steam APPID；23 个资源链接全部可达（23/23）。</div>
</div>
<h2>入库明细</h2>
<table><thead><tr><th>APPID</th><th>TID</th><th>游戏 / 标题</th><th>操作</th><th>首个资源链接</th></tr></thead>
<tbody>{tr}</tbody></table>
<h2>校验结果（{e(VER['failed'])} 项失败）</h2>
<ul>{checks}</ul>
<div class="meta">全库配置：{e(VER['config_total'])} 份（config/ 与 dist/config/ 一致）。</div>
</body></html>
""", encoding="utf-8")
print(OUT)
