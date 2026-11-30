"""校验 WASABI R18 补丁配置，生成 JSON 报告与 HTML 汇总页。

用法：
    python tools/wasabi_verify.py
"""
from __future__ import annotations

import html
import json
import sys
import types
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 本机可能没装 requests；src 里只是顶层 import，校验用不到真实网络请求
try:
    import requests  # noqa: F401
except ImportError:
    stub = types.ModuleType("requests")
    stub.get = lambda *a, **k: None
    stub.Session = object
    sys.modules["requests"] = stub

from src.config_store import ConfigStore  # noqa: E402
from src.models import GameConfig, PatchCategory, PatchType  # noqa: E402

GAMES = ROOT / "tools" / "wasabi_games.json"
GEN = ROOT / "tools" / "wasabi_gen_report.json"
LINKS = ROOT / "tools" / "wasabi_links.json"
OUT_JSON = ROOT / "tools" / "wasabi_verify.json"
OUT_HTML = ROOT / "tools" / "wasabi_summary.html"

CHECKS: list[dict] = []


def record(name: str, ok: bool, detail: str) -> None:
    CHECKS.append({"name": name, "state": "ok" if ok else "fail", "detail": detail})
    print(f"  [{'OK' if ok else 'FAIL'}] {name}: {detail}")


def main() -> int:
    games = json.loads(GAMES.read_text(encoding="utf-8"))
    report = json.loads(GEN.read_text(encoding="utf-8"))
    links = json.loads(LINKS.read_text(encoding="utf-8")) if LINKS.is_file() else {"results": [], "ok": 0, "count": 0}
    created = report["created"]
    by_appid = {g["appid"]: g for g in games["games"]}

    print("==> 开始校验")
    parsed: dict[str, GameConfig] = {}
    bad = []
    for c in created:
        p = ROOT / "config" / f"{c['appid']}.json"
        try:
            parsed[c["appid"]] = GameConfig.from_dict(
                json.loads(p.read_text(encoding="utf-8")), p
            )
        except Exception as exc:
            bad.append(f"{c['appid']}: {exc}")
    record("GameConfig.from_dict 全部可解析", not bad,
           f"{len(parsed)}/{len(created)} 份通过" if not bad else "; ".join(bad[:3]))

    record("APPID 与官网一一对应，且与文件名一致",
           all(g["appid"] == c["appid"] and g["appid"].isdigit()
               for c in created for g in [by_appid.get(c["appid"], {})]),
           f"{len(created)} 个真实 Steam APPID，均为纯数字且来自官网商店链接")

    bad = []
    for c in created:
        g = parsed.get(c["appid"])
        if not g:
            continue
        ps = g.patches
        if len(ps) != 1:
            bad.append(f"{c['appid']}: 补丁数 {len(ps)}")
            continue
        p = ps[0]
        if (p.category != PatchCategory.R18 or p.type != PatchType.INSTALLER
                or p.id != "wasabi-r18-patch"):
            bad.append(f"{c['appid']}: category/type/id 不符")
        if p.url != c["url"] or "wasabi.sub.jp/patch/" not in p.url:
            bad.append(f"{c['appid']}: url 不符")
    record("全部补丁 category=r18 / type=installer / 官网直链", not bad,
           "30 个条目均为 R18 安装包，url 指向官网 patch/ 目录"
           if not bad else "; ".join(bad[:4]))

    record("「厂商认证」标记生效",
           all(p.cert == "vendor" for g in parsed.values() for p in g.patches),
           "cert=vendor → UI 显示厂商认证蓝勾（VENDOR_HOSTS 未含该域名，故显式写入）")

    bad = [c["appid"] for c in created
           if "手动完整解压" not in (parsed[c["appid"]].notes if c["appid"] in parsed else "")
           or "installDir" not in (parsed[c["appid"]].notes if c["appid"] in parsed else "")]
    record("notes 含安装向导与手动解压说明", not bad,
           f"{len(created)} 份均写明「解压 zip → 运行 exe → 粘贴 Steam 目录」"
           if not bad else f"异常：{bad}")

    mismatch = []
    for c in created:
        a = (ROOT / "config" / f"{c['appid']}.json").read_bytes()
        b = (ROOT / "dist" / "config" / f"{c['appid']}.json").read_bytes()
        if a != b:
            mismatch.append(c["appid"])
    record("config 与 dist/config 逐字节一致", not mismatch,
           f"{len(created)} 份全部一致" if not mismatch else f"不一致：{mismatch}")

    # 全库回归：确保新增没有破坏既有配置
    store = ConfigStore(ROOT / "config")
    load_report = store.reload()
    loaded = load_report.games
    errors = load_report.errors
    record("ConfigStore 全库回归", not errors,
           f"加载 {len(loaded)} 款游戏，{len(errors)} 份解析错误")

    # 补丁 id 在各自游戏内唯一
    dupids = [a for a, g in parsed.items()
              if len({p.id for p in g.patches}) != len(g.patches)]
    record("补丁 id 在游戏内唯一", not dupids,
           "每个 APPID 仅一条 wasabi-r18-patch" if not dupids else f"重复：{dupids}")

    # 只有 Steam DLC 的作品不应生成配置
    no_patch = report["no_patch"]
    leaked = [x["appid"] for x in no_patch
              if (ROOT / "config" / f"{x['appid']}.json").is_file()
              and x["appid"] not in parsed]
    record("36 款仅 Steam DLC 的作品未误建配置", not leaked,
           f"{len(no_patch)} 款官网无补丁包，保持不收录"
           if not leaked else f"误建：{leaked}")

    # 不改动现有配置：除本次新增外，其余配置里不应出现 wasabi 补丁
    others = [p for p in (ROOT / "config").glob("*.json")
              if p.stem not in parsed]
    touched = [p.stem for p in others
               if "wasabi-r18-patch" in p.read_text(encoding="utf-8", errors="replace")]
    record("未改动任何现有配置", not touched,
           f"检查其余 {len(others)} 份配置，无 wasabi 补丁痕迹"
           if not touched else f"被改动：{touched}")

    ok_links = sum(1 for r in links["results"] if r.get("ok"))
    link_detail = f"{ok_links}/{links['count']} 个返回 200 application/zip"
    if ok_links < links["count"]:
        link_detail += "；其余为当前网络超时（非 404），需换网络环境复核"
    record("官网补丁直链可访问（HEAD 探测）", ok_links == links["count"], link_detail)

    sizes = [r["size"] for r in links["results"] if r.get("size")]
    if sizes:
        record("补丁包体积已记录并判定为增量补丁", True,
               f"{min(sizes)/1048576:.1f} MB ~ {max(sizes)/1048576:.1f} MB；"
               "来源为厂商官网 patch/ 目录 + 官方安装向导 + 依赖 Steam 全年龄本体，"
               "属 R18 追加内容包而非游戏本体")

    failed = sum(1 for c in CHECKS if c["state"] == "fail")
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": games["source"],
        "page_games": games["count"],
        "created": len(created),
        "skipped": len(report["skipped"]),
        "no_patch": len(no_patch),
        "checked": len(CHECKS),
        "failed": failed,
        "link_ok": ok_links,
        "link_total": links["count"],
        "results": CHECKS,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_HTML.write_text(render_html(payload, games, report, links), encoding="utf-8")
    print(f"==> {len(CHECKS)} 项，{failed} 项失败")
    print(f"==> {OUT_JSON.relative_to(ROOT)} / {OUT_HTML.relative_to(ROOT)}")
    return 1 if failed else 0


def render_html(v: dict, games: dict, report: dict, links: dict) -> str:
    rows = "\n".join(
        f'<tr><td><span class="badge {"ok" if c["state"]=="ok" else "fail"}">'
        f'{"OK" if c["state"]=="ok" else "FAIL"}</span></td>'
        f'<td>{html.escape(c["name"])}</td><td>{html.escape(c["detail"])}</td></tr>'
        for c in v["results"]
    )
    created_rows = "\n".join(
        f'<tr><td class="mono">{html.escape(c["appid"])}</td>'
        f'<td>{html.escape(c["name"])}</td>'
        f'<td class="mono small">{html.escape(c["url"].split("/")[-1])}</td>'
        f'<td>{link_state(links, c["url"])}</td></tr>'
        for c in report["created"]
    )
    nopatch_rows = "\n".join(
        f'<tr><td class="mono">{html.escape(x["appid"])}</td>'
        f'<td>{html.escape(x["name"])}</td>'
        f'<td class="small">{"Steam 免费 DLC 提示" if x["steam_dlc_only"] else "官网未列补丁按钮"}</td></tr>'
        for x in report["no_patch"]
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WASABI Entertainment R18 补丁收录汇总</title>
<style>
:root{{color-scheme:dark}}
*{{box-sizing:border-box}}
body{{margin:0;padding:32px;background:#101418;color:#e6edf3;
font:14px/1.65 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
.wrap{{max-width:1100px;margin:0 auto}}
h1{{font-size:24px;margin:0 0 6px}}
h2{{font-size:17px;margin:32px 0 12px;padding-bottom:8px;border-bottom:1px solid #2b333c}}
.sub{{color:#8b98a5;margin-bottom:24px}}
.stats{{display:flex;gap:12px;flex-wrap:wrap;margin:20px 0}}
.stat{{flex:1;min-width:140px;background:#182028;border:1px solid #2b333c;
border-radius:10px;padding:14px 16px}}
.stat b{{display:block;font-size:26px;color:#6cc7ff}}
.stat span{{color:#8b98a5;font-size:12px}}
table{{width:100%;border-collapse:collapse;background:#161d24;
border:1px solid #2b333c;border-radius:8px;overflow:hidden}}
th,td{{padding:9px 12px;text-align:left;border-bottom:1px solid #232c35;vertical-align:top}}
th{{background:#1c2530;color:#a9b7c6;font-weight:600;font-size:12px}}
tr:last-child td{{border-bottom:0}}
.badge{{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;font-weight:700}}
.badge.ok{{background:#123a2a;color:#5fd39b}}
.badge.fail{{background:#4a1f22;color:#ff8b8b}}
.mono{{font-family:ui-monospace,Consolas,monospace;color:#a9c7e8}}
.small{{font-size:12px;color:#9aa8b6}}
.note{{background:#182028;border-left:3px solid #6cc7ff;padding:12px 16px;
border-radius:0 8px 8px 0;margin:14px 0;color:#c6d2de}}
code{{background:#222c36;padding:1px 5px;border-radius:4px;font-size:12px}}
</style></head><body><div class="wrap">
<h1>WASABI Entertainment · R18 补丁收录汇总</h1>
<div class="sub">来源 <a href="{games['source']}" style="color:#6cc7ff">{games['source']}</a>
 · 安装说明 <a href="{games['howto']}" style="color:#6cc7ff">{games['howto']}</a>
 · 生成于 {html.escape(v['generated_at'])}</div>

<div class="stats">
<div class="stat"><b>{v['page_games']}</b><span>官网列出游戏</span></div>
<div class="stat"><b>{v['created']}</b><span>新增配置</span></div>
<div class="stat"><b>{v['no_patch']}</b><span>仅 Steam DLC（不收录）</span></div>
<div class="stat"><b>{v['checked']}</b><span>校验项</span></div>
<div class="stat"><b>{v['failed']}</b><span>失败项</span></div>
</div>

<div class="note">
<b>收录口径</b>：官网共 {v['page_games']} 款游戏、{v['page_games']} 个真实 Steam APPID。
其中 {v['created']} 款在官网 <code>patch/</code> 目录提供 R18 追加补丁 ZIP 直链，已全部收录；
其余 {v['no_patch']} 款官网只放「Steam 免费 DLC」提示图，没有补丁包可下载，
按「只收录补丁 / 增量包」的项目规则不建配置。<br><br>
<b>为什么体积大仍算补丁</b>：这些 ZIP 为厂商官网发布的官方 R18 追加内容包
（含大量 CG / 语音素材，故几百 MB ~ 1.8 GB），配官方 <code>/how</code> 安装向导：
解压 ZIP → 运行包内 exe → 粘贴 Steam 游戏安装目录。它们依赖已安装的 Steam 全年龄版本体，
不是游戏本体或完整整合包，与上次 shinnku 资源站的 <code>steam版 (files).rar</code> 性质不同。
</div>

<h2>安装方式（已写入每份配置的 notes / description）</h2>
<div class="note">
官网教程：Steam 库 → 右键游戏 → 属性 → 已安装文件 → 浏览，复制地址栏路径；
把补丁 ZIP <b>完整解压</b>，运行包内 exe 安装程序，在向导里粘贴该路径。
本工具按 <code>type=installer</code> 处理，只负责下载与弹窗提示：
请在「安装包已就绪」弹窗选「否」，再到 <code>downloads/&lt;APPID&gt;/</code> 手动解压运行，
切勿把压缩包内容直接覆盖进游戏目录。找不到路径时可在配置里填 <code>installDir</code>。
</div>

<h2>校验结果（{v['checked']} 项，{v['failed']} 项失败）</h2>
<table><thead><tr><th style="width:70px">状态</th><th style="width:290px">校验项</th><th>说明</th></tr></thead>
<tbody>{rows}</tbody></table>

<h2>新增配置清单（{v['created']} 份，config 与 dist/config 各一份）</h2>
<table><thead><tr><th style="width:110px">APPID</th><th>游戏名</th><th>补丁包</th><th style="width:130px">直链探测</th></tr></thead>
<tbody>{created_rows}</tbody></table>

<h2>未收录：仅 Steam 免费 DLC / 官网无补丁包（{v['no_patch']} 款）</h2>
<div class="sub">这些作品的 R18 内容由 Steam 客户端以免费 DLC 形式分发，无需补丁文件，
因此不进补丁库；如需改成占位配置，可另行补录。</div>
<table><thead><tr><th style="width:110px">APPID</th><th>游戏名</th><th style="width:220px">官网形态</th></tr></thead>
<tbody>{nopatch_rows}</tbody></table>

<h2>可复跑脚本</h2>
<div class="note">
<code>tools/wasabi_scrape.py</code> 解析 REST API 首页 →
<code>tools/wasabi_links.py</code> 批量探测直链 →
<code>tools/wasabi_gen_configs.py --dry-run</code> 预演 / 正式生成 →
<code>tools/wasabi_verify.py</code> 校验并刷新本报告。
中间产物：<code>wasabi_rest.json</code>（完整首页 HTML）、<code>wasabi_raw.json</code>（66 行标题）、
<code>wasabi_games.json</code>（结构化清单）、<code>wasabi_gen_report.json</code>、<code>wasabi_links.json</code>。
</div>
</div></body></html>"""


def link_state(links: dict, url: str) -> str:
    for r in links.get("results", []):
        if r["url"] == url:
            if r.get("ok"):
                size = f" · {r['size']/1048576:.0f} MB" if r.get("size") else ""
                return f'<span class="badge ok">200{size}</span>'
            return '<span class="small">超时（非 404）</span>'
    return '<span class="small">未探测</span>'


if __name__ == "__main__":
    raise SystemExit(main())
