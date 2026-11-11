#!/usr/bin/env python3
"""校验本轮生成的 akaeroCore 配置：加载规则、字段一致性、下载直链可达性。

产出：
  tools/akaero_verify_report.json  机器可读的校验结果
  tools/akaero_summary.html        可直接打开的结果汇总页
"""
from __future__ import annotations

import html
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from src.config_store import ConfigStore  # noqa: E402

RAW = HERE / "akaero_raw.json"
GEN = HERE / "akaero_gen_report.json"
OUT_JSON = HERE / "akaero_verify_report.json"
OUT_HTML = HERE / "akaero_summary.html"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")


def probe(url: str) -> dict:
    # 不用 -o /dev/null：Windows 原生 curl 在 Python 子进程里写 /dev/null 会报 (23)。
    # 改为把 HEAD 响应头留在 stdout 末尾用 -w 追加一行标记，再解析。
    cmd = ["curl", "-sS", "-I", "-L", "--max-time", "25", "-A", UA,
           "-w", "\n__RESULT__=%{http_code}|%{content_type}\n", url]
    if PROXY:
        cmd[1:1] = ["-x", PROXY]
    last = {"http": "", "content_type": "", "ok": False, "error": "no response"}
    for _attempt in range(2):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=32)
            text = r.stdout.decode("utf-8", "replace")
            marker = "__RESULT__="
            tail = text.rsplit(marker, 1)[-1].strip().splitlines()[0] if marker in text else ""
            parts = (tail.split("|") + ["", ""])[:2]
            code, ctype = parts[0], parts[1]
            last = {"http": code, "content_type": ctype,
                    "ok": code.startswith("2") and "text/html" not in ctype.lower()}
            if code.startswith("2"):
                return last
        except Exception as exc:  # noqa: BLE001
            last = {"http": "", "content_type": "", "ok": False, "error": str(exc)[:120]}
    return last


def main() -> None:
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    appids = [g["appid"] for g in raw]

    # 1) 用程序自身的加载器扫描整个 config/，确认没有解析错误
    loaded = ConfigStore(ROOT / "config").reload()
    by_id = {g.appid: g for g in loaded.games}
    scan = {
        "total_games": len(loaded.games),
        "errors": [{"file": p.name, "error": e} for p, e in loaded.errors],
        "new_games_loaded": [a for a in appids if a in by_id],
    }

    # 2) 逐份核对生成结果
    checks = []
    for g in raw:
        cfg_path = ROOT / "config" / f"{g['appid']}.json"
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        game = by_id.get(g["appid"])
        issues = []
        if data["appid"] != g["appid"]:
            issues.append("appid 与文件名不一致")
        if len(data["patches"]) != 2:
            issues.append("补丁条目数不是 2")
        ids = [p["id"] for p in data["patches"]]
        if len(set(ids)) != 2:
            issues.append("补丁 id 重复")
        for p, key in zip(data["patches"], ("sc", "tc")):
            if p["url"] != g["links"].get(key):
                issues.append(f"{key} 直链与官网不一致")
            if p["type"] not in ("archive", "installer"):
                issues.append(f"{key} type 非法")
            if p["category"] not in ("language", "r18", "other"):
                issues.append(f"{key} category 非法")
            if not p["url"].startswith("https://"):
                issues.append(f"{key} url 非 https")
        if data["patches"][0]["altUrls"] != ([g["links"]["baidu"]] if g["links"].get("baidu") else []):
            issues.append("简体备用地址不一致")
        if game is None:
            issues.append("程序加载器未读到该游戏")
        elif len(game.patches) != 2:
            issues.append("加载后补丁条目数异常")
        checks.append({"appid": g["appid"], "name": data["name"],
                       "ok": not issues, "issues": issues,
                       "types": [p["type"] for p in data["patches"]]})

    # 3) 官网直链探测（HEAD；部分 CDN 会拒绝 HEAD，如实记录）
    targets = [{"appid": g["appid"], "title": g["title_cn"], "lang": k,
                "url": g["links"][k]}
               for g in raw for k in ("sc", "tc") if g["links"].get(k)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda t: probe(t["url"]), targets))
    link_check = [{**t, **r} for t, r in zip(targets, results)]

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "config_scan": scan,
        "configs": checks,
        "link_check": link_check,
        "summary": {
            "games": len(raw), "patches": 2 * len(raw),
            "unique_direct_links": len({t["url"] for t in targets}),
            "links_ok": sum(1 for x in link_check if x["ok"]),
            "links_unverified": sum(1 for x in link_check if not x["ok"]),
            "configs_ok": sum(1 for c in checks if c["ok"]),
            "loader_errors": len(scan["errors"]),
        },
    }
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 4) 汇总页
    link_by_url = {x["url"]: x for x in link_check}
    rows = []
    for g, c in zip(raw, checks):
        cfg = json.loads((ROOT / "config" / f"{g['appid']}.json").read_text(encoding="utf-8"))

        def cell(key: str, label: str) -> str:
            p = next(p for p in cfg["patches"] if p["url"] == g["links"][key])
            u = g["links"][key]
            st = link_by_url.get(u, {})
            code = st.get("http") or "—"
            cls = "ok" if st.get("ok") else "warn"
            tag_cls = "sc" if key == "sc" else "tc"
            return (f'<div class="dl"><span class="tag {tag_cls}">{html.escape(label)}</span>'
                    f'<a href="{html.escape(u)}" target="_blank" title="{html.escape(u)}">'
                    f'{html.escape(u.rsplit("/", 1)[-1])}</a>'
                    f'<div class="meta">v{p["version"]} · {p["type"]} · '
                    f'HTTP <span class="tag {cls}">{code}</span></div></div>')

        status_cls = "ok" if c["ok"] else "warn"
        status_text = "通过" if c["ok"] else "异常"
        rows.append(
            "<tr>"
            f'<td class="id">{g["appid"]}</td>'
            f'<td><b>{html.escape(g["title_cn"])}</b><div class="meta">'
            f'{html.escape(g["title_tw"])}<br>{html.escape(g["title_en"])}</div></td>'
            f'<td>{html.escape(g["developer"])}</td>'
            f'<td>{"安装向导" if g["install_mode"] == "wizard" else "解压覆盖"}'
            f'<div class="meta">{html.escape(g["update_date"] or "未标注")}</div></td>'
            f'<td>{cell("sc", "简体")}{cell("tc", "繁體")}</td>'
            f'<td class="netdisk"><a href="{html.escape(g["links"].get("baidu", ""))}" '
            f'target="_blank">百度网盘</a><div class="meta">简体备用</div></td>'
            f'<td><span class="tag {status_cls}">{status_text}</span></td>'
            "</tr>"
        )

    s = report["summary"]
    page = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>akaeroCore 补丁配置汇总</title>
<style>
:root{{color-scheme:dark}}
*{{box-sizing:border-box}}
body{{margin:0;padding:32px;background:#0e1116;color:#e6e9ef;
 font:14px/1.65 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
.wrap{{max-width:1280px;margin:0 auto}}
h1{{font-size:24px;margin:0 0 6px;color:#fff}}
.sub{{color:#8b96a8;margin-bottom:24px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:24px}}
.card{{background:#171c26;border:1px solid #262d3b;border-radius:10px;padding:14px 20px;min-width:130px}}
.card b{{display:block;font-size:24px;color:#66c0f4;line-height:1.2}}
.card span{{color:#8b96a8;font-size:12px}}
table{{width:100%;border-collapse:collapse;background:#171c26;border:1px solid #262d3b;
 border-radius:10px;overflow:hidden}}
th{{background:#1d2430;color:#a9b4c6;text-align:left;font-size:12px;
 padding:11px 12px;border-bottom:1px solid #2a3242;white-space:nowrap}}
td{{padding:12px;border-bottom:1px solid #232a37;vertical-align:top}}
tr:last-child td{{border-bottom:0}}
tr:hover td{{background:#1b2230}}
.id{{font-family:Consolas,monospace;color:#8b96a8;white-space:nowrap}}
.meta{{color:#7f8b9e;font-size:12px;margin-top:3px}}
a{{color:#66c0f4;text-decoration:none;word-break:break-all}}
a:hover{{text-decoration:underline}}
.dl{{margin-bottom:10px}}
.dl:last-child{{margin-bottom:0}}
.dl a{{display:block;font-size:12px;max-width:320px}}
.tag{{display:inline-block;font-size:11px;padding:1px 7px;border-radius:5px;
 margin-right:6px;border:1px solid}}
.tag.ok{{color:#7ee0a8;border-color:#2b6045;background:#14291f}}
.tag.warn{{color:#f0c674;border-color:#685526;background:#2a2416}}
.tag.sc{{color:#9ecbff;border-color:#345274;background:#162534}}
.tag.tc{{color:#e0a8c8;border-color:#6b3a55;background:#2a1824}}
.note{{background:#171c26;border:1px solid #262d3b;border-radius:10px;
 padding:16px 22px;margin-top:24px}}
.note h2{{font-size:15px;margin:0 0 10px;color:#dce3ef}}
.note li{{margin:5px 0;color:#b4bfd0}}
code{{background:#222a38;padding:1px 5px;border-radius:4px;color:#c9d6e8}}
.netdisk a{{font-size:12px}}
</style></head><body><div class="wrap">
<h1>akaeroCore 官方补丁 · 配置生成汇总</h1>
<div class="sub">来源 <a href="https://www.akaerocore.com/zh-cn/patches" target="_blank">akaeroCore 补丁页</a>
（简中 / 繁中 / 英文三个语言版本交叉核对） · 生成于 {report["generated_at"]}</div>
<div class="cards">
<div class="card"><b>{s["games"]}</b><span>游戏 / 配置文件</span></div>
<div class="card"><b>{s["patches"]}</b><span>补丁条目（简 + 繁）</span></div>
<div class="card"><b>{s["unique_direct_links"]}</b><span>官网直链</span></div>
<div class="card"><b>{s["links_ok"]}/{len(link_check)}</b><span>直链探测通过</span></div>
<div class="card"><b>{s["configs_ok"]}/{len(checks)}</b><span>配置字段校验通过</span></div>
<div class="card"><b>{s["loader_errors"]}</b><span>整套配置加载错误</span></div>
</div>
<table><thead><tr>
<th>APPID</th><th>游戏名称（简 / 繁 / 英）</th><th>开发商</th><th>安装方式</th>
<th>简繁补丁直链</th><th>网盘备用</th><th>校验</th>
</tr></thead><tbody>{''.join(rows)}</tbody></table>
<div class="note"><h2>配置规则与注意事项</h2><ul>
<li>程序规定「一个 APPID 一份 <code>config/&lt;APPID&gt;.json</code>」，因此简体与繁體中文补丁作为
<b>两个互斥补丁条目</b>收在同一份配置里，安装时请只勾选其中一个。</li>
<li>APPID 取自官网头图路径 <code>/media/steam/&lt;APPID&gt;/</code>，与 Steam 商店一致，头图走默认 Steam CDN。</li>
<li><code>archive</code>：官网教程为「解压后全部覆盖」，程序自动解压、备份、可回滚；
<code>installer</code>：官网教程要求运行安装向导，程序只下载并弹窗，exe 可直接运行，
zip/rar/7z 包需在弹窗选「否」后到 <code>downloads/&lt;APPID&gt;/</code> 手动解压运行包内安装程序。</li>
<li>百度网盘备用只写入<b>简体</b>条目的 <code>altUrls</code> 末位；它不是直链，程序无法自动下载，
需手动下载后放入 <code>downloads/&lt;APPID&gt;/</code> 或填写 <code>localFile</code>。</li>
<li>《想要诉说的心意》官网简繁共用同一个补丁包，两个条目地址相同，任选其一即可。</li>
<li>安装前请把 Steam 游戏语言设为与补丁一致的语系；装错可用「验证游戏文件完整性」还原后重装。
Steam 版本更新后补丁可能失效，需重新下载最新版。</li>
<li>新建配置已同步到 <code>dist/config/</code>（exe 同级目录），可直接运行程序后点「重新扫描」。</li>
</ul></div></div></body></html>"""
    OUT_HTML.write_text(page, encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False))
    print(f"-> {OUT_JSON}\n-> {OUT_HTML}")


if __name__ == "__main__":
    main()
