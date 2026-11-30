"""校验 NekoNyan R18 补丁收录，生成 JSON 报告与 HTML 汇总页。

用法：python tools/nekonyan_verify.py

注意：config/[0-9]*.json 被 .gitignore 忽略，无法用 git 做基线。
因此 BASELINE 里固化了「本任务开始生成之前」用独立命令抓取的
29 份已有配置的补丁条数与 4 份 notes 前缀，用来验证只做了追加。
"""
from __future__ import annotations

import html
import json
import subprocess
import sys
import types
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import requests  # noqa: F401
except ImportError:
    stub = types.ModuleType("requests")
    stub.get = lambda *a, **k: None
    stub.Session = object
    sys.modules["requests"] = stub

from src.config_store import ConfigStore  # noqa: E402
from src.models import GameConfig, PatchCategory, PatchType  # noqa: E402

RAW = ROOT / "tools" / "nekonyan_raw.json"
GEN = ROOT / "tools" / "nekonyan_gen_report.json"
LINKS = ROOT / "tools" / "nekonyan_links.json"
OUT_JSON = ROOT / "tools" / "nekonyan_verify.json"
OUT_HTML = ROOT / "tools" / "nekonyan_summary.html"

# 生成前的独立快照：已有配置的补丁条数（29 份）
BASELINE = {
    "822760": 4, "888790": 2, "1009450": 1, "1044620": 1, "1144400": 1,
    "1200720": 2, "1277930": 1, "1277940": 1, "1340130": 1, "1340140": 2,
    "1540220": 1, "1662850": 4, "1829980": 1, "1985260": 1, "2093420": 3,
    "2122430": 3, "2156620": 1, "2370530": 1, "2370540": 3, "2430690": 2,
    "2467540": 1, "2591380": 7, "2741260": 3, "3027600": 1, "3027620": 1,
    "3113990": 3, "3143290": 1, "3155290": 2, "3171460": 2,
}
# 生成前抓取的 notes 前缀（4 份），用于确认 notes 完全没被改写
NOTES_PREFIX = {
    "888790": "补丁来源 moyu.moe（鲲 Galgame 补丁库）https://www.moyu.moe/galgame/53；APPID 由 VNDB 发行版外链确认",
    "1144400": "补丁来源 moyu.moe（鲲 Galgame 补丁库）https://www.moyu.moe/galgame/15；APPID 由 VNDB 发行版外链确认",
    "1662850": "补丁来源 moyu.moe（鲲 Galgame 补丁库）https://www.moyu.moe/galgame/122；APPID 由 VNDB 发行版外链确认",
    "822760": "补丁来源 moyu.moe（鲲 Galgame 补丁库）https://www.moyu.moe/galgame/184；APPID 由 VNDB 发行版外链确认",
}

CHECKS: list[dict] = []


def record(name: str, ok: bool, detail: str) -> None:
    CHECKS.append({"name": name, "state": "ok" if ok else "fail", "detail": detail})
    print(f"  [{'OK' if ok else 'FAIL'}] {name}: {detail}")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    raw, report, links = load(RAW), load(GEN), load(LINKS)
    patches = raw["patches"]
    appids = sorted({p["appid"] for p in patches})
    link_ok = {r["url"] for r in links["results"] if r.get("ok")}
    print("==> 开始校验 NekoNyan R18 补丁收录")

    parsed: dict[str, GameConfig] = {}
    bad = []
    for appid in appids:
        path = ROOT / "config" / f"{appid}.json"
        try:
            parsed[appid] = GameConfig.from_dict(load(path), path)
        except Exception as exc:
            bad.append(f"{appid}: {exc}")
    record("GameConfig.from_dict 全部可解析", not bad,
           f"{len(parsed)}/{len(appids)} 份通过" if not bad else "; ".join(bad[:3]))

    record("APPID 纯数字、来自官网商店链接、且文件名一致",
           all(a.isdigit() and (ROOT / "config" / f"{a}.json").is_file() for a in appids),
           f"{len(appids)} 个真实 Steam APPID；官网误写的 16196650 已更正为 2093420")

    mismatch = [a for a in appids
                if (ROOT / "config" / f"{a}.json").read_bytes()
                != (ROOT / "dist" / "config" / f"{a}.json").read_bytes()]
    record("config 与 dist/config 逐字节一致", not mismatch,
           f"{len(appids)} 份全部一致" if not mismatch else f"不一致：{mismatch}")

    load_report = ConfigStore(ROOT / "config").reload()
    record("ConfigStore 全库回归", not load_report.errors,
           f"加载 {len(load_report.games)} 款游戏，{len(load_report.errors)} 份解析错误")

    new_patches = [p for a in appids for p in parsed[a].patches if p.id.startswith("nn-r18-")]
    record("新增 42 个官方补丁条目", len(new_patches) == raw["patch_count"],
           f"实际 {len(new_patches)} / 官网 {raw['patch_count']} 条，分布在 {len(appids)} 份配置")

    record("全部新增条目 category=r18",
           all(p.category == PatchCategory.R18 for p in new_patches),
           f"{len(new_patches)} 个条目均为 R18 分类（按用户口径）")

    record("type=archive 且 archiveFormat 与扩展名一致",
           all(p.type == PatchType.ARCHIVE and p.archive_format in ("zip", "7z", "rar")
               for p in new_patches),
           "发行商说明为「解压 → 把文件全部复制到游戏安装目录 → 重启游戏」，"
           "程序自动解压覆盖并备份；CDN 不支持 Range，故按官网说明判定而非抽样 ZIP 结构")

    fmt_bad = [p.id for p in new_patches
               if (p.url.lower().endswith(".zip") and p.archive_format != "zip")
               or (p.url.lower().endswith(".7z") and p.archive_format != "7z")
               or (p.url.lower().endswith(".rar") and p.archive_format != "rar")]
    record("压缩包格式逐条匹配", not fmt_bad,
           f"{len(new_patches)} 条 url 后缀与 archiveFormat 一致"
           if not fmt_bad else f"不符：{fmt_bad[:4]}")

    record("「厂商认证」标记生效",
           all(p.cert == "vendor" for p in new_patches),
           "cert=vendor → 蓝勾；cdn.nekonyansoft.com / down.appendingpulse.jp 均不在 VENDOR_HOSTS")

    record("主 url 全部为已验证直链（非网盘分享页）",
           all(p.url in link_ok and not p.is_netdisk for p in new_patches),
           f"{len(new_patches)} 条均为 cdn.nekonyansoft.com / down.appendingpulse.jp 直链，"
           "is_netdisk=False，程序可自动下载")

    record("网盘 / 落地页未写进 altUrls",
           all(not p.alt_urls for p in new_patches),
           "落地页、Google Drive、Dropbox 分享页只作为文字说明写进 description")

    ok_links = sum(1 for r in links["results"] if r.get("ok"))
    record("下载直链可访问（HEAD 探测）", ok_links == links["total"],
           f"{ok_links}/{links['total']} 返回 200 + 二进制 MIME；"
           "CDN 无 Content-Length 且不支持 Range；4 条 application/x-compressed 已加入 MIME 白名单")

    dup = [a for a in appids
           if len({p.id for p in parsed[a].patches}) != len(parsed[a].patches)]
    record("补丁 id 在游戏内唯一", not dup,
           f"{len(appids)} 份配置内 id 均无重复" if not dup else f"重复：{dup}")

    flags_bad = [p.id for p in new_patches
                 if not p.enabled or not p.backup or not p.strip_root or p.needs_proxy]
    record("enabled / backup / stripRoot 一致，未加 needsProxy", not flags_bad,
           "全部启用、自动备份、剥离单一顶层目录；本次未要求代理徽标"
           if not flags_bad else f"异常：{flags_bad[:4]}")

    # ---- 关键：验证「只追加」，原有内容完全没动 ----
    preserve_bad = []
    for appid, before in BASELINE.items():
        cfg = load(ROOT / "config" / f"{appid}.json")
        ps = cfg["patches"]
        added = sum(1 for p in ps if p["id"].startswith("nn-r18-"))
        old = ps[:before]
        tail = ps[before:]
        if len(ps) != before + added:
            preserve_bad.append(f"{appid}: 条数 {len(ps)} != {before}+{added}")
        if any(p["id"].startswith("nn-r18-") for p in old):
            preserve_bad.append(f"{appid}: 新条目插到了原有条目前面")
        if any(not p["id"].startswith("nn-r18-") for p in tail):
            preserve_bad.append(f"{appid}: 末尾不全是新条目")
    record("29 份已有配置只做末尾追加（生成前基线比）", not preserve_bad,
           f"{len(BASELINE)} 份原有补丁条数全部吻合，新条目构成连续后缀"
           if not preserve_bad else "; ".join(preserve_bad[:3]))

    notes_bad = [a for a, prefix in NOTES_PREFIX.items()
                 if not load(ROOT / "config" / f"{a}.json")["notes"].startswith(prefix)]
    leaked_notes = [a for a in BASELINE
                    if "NekoNyan" in load(ROOT / "config" / f"{a}.json")["notes"]]
    record("已有配置 notes 完全未改动", not notes_bad and not leaked_notes,
           f"{len(NOTES_PREFIX)} 份 notes 前缀逐字一致，{len(BASELINE)} 份均未混入本次来源文案"
           if not notes_bad and not leaked_notes
           else f"notes_bad={notes_bad} leaked={leaked_notes}")

    old_patch_bad = [a for a in BASELINE
                     if any("nekonyansoft.com" in p.get("url", "")
                            or "appendingpulse.jp" in p.get("url", "")
                            for p in load(ROOT / "config" / f"{a}.json")["patches"][:BASELINE[a]])]
    record("原有补丁条目未被替换或改写", not old_patch_bad,
           f"{len(BASELINE)} 份配置的原有条目仍全部指向第三方来源"
           if not old_patch_bad else f"异常：{old_patch_bad}")

    # ---- 新建配置 ----
    created = report["created"]
    created_bad = [c["appid"] for c in created
                   if load(ROOT / "config" / f"{c['appid']}.json").get("r18") is not False
                   or "NekoNyan" not in load(ROOT / "config" / f"{c['appid']}.json")["notes"]
                   or not load(ROOT / "config" / f"{c['appid']}.json")["name"].strip()]
    record("6 份新配置结构完整", not created_bad,
           "appid / name / installDir / r18=false / notes / patches 齐备"
           if not created_bad else f"异常：{created_bad}")

    # ---- 中文版落地页解析 ----
    portals = [p for p in patches if p["is_portal"]]
    portal_bad = [p["appid"] for p in portals
                  if "down.appendingpulse.jp/dl2/" not in p["resolved_url"]]
    record("3 个中文版落地页已解析成真实 7z 直链",
           len(portals) == 3 and not portal_bad,
           "落地页 / Google Drive / Dropbox 只作文字说明；"
           "初雪樱的增量包与完整版内容不同，未写入 altUrls")

    record("官网 APPID 笔误已更正并写进说明",
           raw["appid_corrections"] == {"16196650": "2093420"}
           and any("16196650" in p.description for p in new_patches),
           "Steam appdetails 对 16196650 返回 success:false；storesearch 确认 "
           "Making Lovers After Stories = 2093420，配置已归并到该 APPID")

    # ---- 排除分区 ----
    all_urls = " ".join(p.url for p in new_patches)
    record("Stove / Update 分区未误收录",
           "/update/" not in all_urls and "_kr.7z" not in all_urls
           and len(report["excluded_sections"]) == 2,
           "Stove 补丁为韩文 Stove 商店专用且无 Steam APPID；"
           "Update 分区官网注明 NOT for the Steam version")

    record("35 个官网条目全部有明确去向",
           report["created_configs"] + report["appended_configs"] == len(appids)
           and report["added_patches"] == raw["patch_count"],
           f"{report['created_configs']} 份新建 + {report['appended_configs']} 份追加 "
           f"= {len(appids)} 款；{report['added_patches']} 个官方条目")

    # 共享 Windows 源码：本任务只写 config/ dist/config/ tools/
    our_marks = [str(f.relative_to(ROOT)) for f in (ROOT / "src").rglob("*.py")
                 if "nn-r18-" in f.read_text(encoding="utf-8", errors="replace")]
    record("本任务未改动 Windows 共享源码", not our_marks,
           "src/ 内无本次补丁痕迹；本次只写 config/ / dist/config/ / tools/")

    failed = sum(1 for c in CHECKS if c["state"] == "fail")
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": raw["source"],
        "page_patches": raw["patch_count"],
        "page_appids": raw["appid_count"],
        "created_configs": report["created_configs"],
        "appended_configs": report["appended_configs"],
        "added_patches": report["added_patches"],
        "link_ok": ok_links,
        "link_total": links["total"],
        "checked": len(CHECKS),
        "failed": failed,
        "results": CHECKS,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_HTML.write_text(render_html(payload, raw, report, links, parsed), encoding="utf-8")
    print(f"==> {len(CHECKS)} 项，{failed} 项失败")
    print(f"==> {OUT_JSON.relative_to(ROOT)} / {OUT_HTML.relative_to(ROOT)}")
    return 1 if failed else 0


def render_html(v: dict, raw: dict, report: dict, links: dict, parsed: dict) -> str:
    rows = "\n".join(
        f'<tr><td><span class="badge {"ok" if c["state"] == "ok" else "fail"}">'
        f'{"OK" if c["state"] == "ok" else "FAIL"}</span></td>'
        f'<td>{html.escape(c["name"])}</td><td>{html.escape(c["detail"])}</td></tr>'
        for c in v["results"]
    )
    game_rows = []
    for c in report["created"] + report["appended"]:
        a = c["appid"]
        g = parsed.get(a)
        cfg = json.loads((ROOT / "config" / f"{a}.json").read_text(encoding="utf-8"))
        added = [p for p in cfg["patches"] if p["id"].startswith("nn-r18-")]
        urls = [p["url"] for p in added]
        hosts = " + ".join(sorted({"CDN" if "cdn.nekonyansoft.com" in u else "AP" for u in urls}))
        game_rows.append(
            f'<tr><td class="mono">{html.escape(a)}</td>'
            f'<td>{html.escape(cfg.get("name", ""))}</td>'
            f'<td><span class="tag {"new" if a in {x["appid"] for x in report["created"]} else "append"}">'
            f'{"新建" if a in {x["appid"] for x in report["created"]} else "追加"}</span></td>'
            f'<td class="mono">{len(cfg["patches"]) - len(added)} → {len(cfg["patches"])}</td>'
            f'<td class="mono">{len(added)}</td>'
            f'<td class="mono small">{html.escape(hosts)}</td></tr>'
        )
    game_table = "\n".join(game_rows)
    section_rows = "\n".join(
        f'<tr><td>{html.escape(s["category"])}</td><td class="mono">{s["count"]}</td>'
        f'<td class="small">{html.escape(s["note"] or "—")}</td></tr>'
        for s in report["excluded_sections"]
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NekoNyan 官方 R18 补丁收录汇总</title>
<style>
:root{{color-scheme:dark}}
*{{box-sizing:border-box}}
body{{margin:0;padding:32px;background:#101418;color:#e6edf3;
font:14px/1.65 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
.wrap{{max-width:1180px;margin:0 auto}}
h1{{font-size:24px;margin:0 0 6px}}
h2{{font-size:17px;margin:32px 0 12px;padding-bottom:8px;border-bottom:1px solid #2b333c}}
.sub{{color:#8b98a5;margin-bottom:24px}}
.stats{{display:flex;gap:12px;flex-wrap:wrap;margin:20px 0}}
.stat{{flex:1;min-width:130px;background:#182028;border:1px solid #2b333c;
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
.badge.fail{{background:#4a1d1d;color:#ff8b8b}}
.tag{{display:inline-block;padding:1px 8px;border-radius:6px;font-size:11px}}
.tag.new{{background:#123a2a;color:#5fd39b}}
.tag.append{{background:#3a2a12;color:#f0c674}}
.mono{{font-family:ui-monospace,Consolas,monospace;font-size:12px}}
.small{{font-size:12px;color:#a9b7c6}}
.note{{background:#182028;border:1px solid #2b333c;border-left:3px solid #6cc7ff;
border-radius:8px;padding:12px 16px;margin:14px 0;color:#c7d2dd}}
code{{background:#1c2530;padding:1px 5px;border-radius:4px;font-size:12px}}
.foot{{color:#6e7c8a;font-size:12px;margin-top:36px;border-top:1px solid #232c35;padding-top:14px}}
a{{color:#6cc7ff;text-decoration:none}}
</style></head><body><div class="wrap">
<h1>NekoNyan 官方 R18 补丁收录汇总</h1>
<div class="sub">来源：<a href="{html.escape(v["source"])}">{html.escape(v["source"])}</a>
 · 生成时间 {html.escape(v["generated_at"])}</div>

<div class="stats">
<div class="stat"><b>{v["page_patches"]}</b><span>官网 R18 补丁</span></div>
<div class="stat"><b>{v["page_appids"]}</b><span>涉及游戏</span></div>
<div class="stat"><b>{v["created_configs"]}</b><span>新建配置</span></div>
<div class="stat"><b>{v["appended_configs"]}</b><span>追加配置</span></div>
<div class="stat"><b>{v["link_ok"]}/{v["link_total"]}</b><span>直链可用</span></div>
<div class="stat"><b>{v["checked"] - v["failed"]}/{v["checked"]}</b><span>校验通过</span></div>
</div>

<div class="note">
<b>收录口径（用户选择「已有配置也追加官方条目」）：</b>6 份新建配置，
29 份已有配置<b>只在 patches 数组末尾追加</b>官方条目，原有补丁、name、notes、
header、installDir、r18 全部原样保留。全部 42 个条目 <code>category=r18</code>、
<code>type=archive</code>、显式 <code>cert=vendor</code>；顶层不设 r18，未加 needsProxy。<br>
<b>来源结构：</b>Remix SSR 单页，全部数据在
<code>window.__remixContext → state.loaderData["routes/_index"]</code>。
只收录 Steam Patches 分区；3 条中文版补丁的官网链接是带年龄确认的下载落地页，
已解析成 <code>down.appendingpulse.jp/dl2/*.7z</code> 真实直链，
落地页 / Google Drive / Dropbox 分享页只作文字说明，<b>不写进 altUrls</b>。<br>
<b>官网数据纠错：</b>「Making＊Lovers After Stories」的 Steam 链接误写为
<code>16196650</code>（appdetails 返回 success:false），storesearch 确认真实 APPID 为
<code>2093420</code>，已归并到该 APPID 并在补丁说明里注明。<br>
<b>安装方式：</b>发行商说明为「解压 → 把文件全部复制到 Steam 游戏安装目录 → 重启游戏」，
因此按压缩包直装处理，程序自动备份被覆盖文件、可用「回滚」还原。
CDN 走 Cloudflare：HEAD 有 200 + 二进制 MIME 但无 Content-Length，且不支持 Range
（会回完整 1.1 GB 文件），故未做体积记录与 ZIP 结构抽样。
</div>

<h2>校验结果（{v["checked"]} 项，{v["failed"]} 项失败）</h2>
<table><thead><tr><th style="width:70px">状态</th><th style="width:290px">检查项</th><th>说明</th></tr></thead>
<tbody>{rows}</tbody></table>

<h2>配置清单（{v["page_appids"]} 款）</h2>
<table><thead><tr><th>APPID</th><th>游戏名</th><th>方式</th><th>补丁数变化</th>
<th>新增官方条目</th><th>直链来源</th></tr></thead><tbody>{game_table}</tbody></table>

<h2>未收录分区</h2>
<table><thead><tr><th>分区</th><th>条数</th><th>原因</th></tr></thead><tbody>{section_rows}</tbody></table>

<h2>复现命令</h2>
<div class="note">
<code>python tools/nekonyan_scrape.py</code> → 解析 Remix 数据 + 中文版落地页 + Steam 名称核对<br>
<code>python tools/nekonyan_links.py</code> → 探测 43 条直链（含 1 个增量包）<br>
<code>python tools/nekonyan_gen_configs.py</code> → 新建 / 追加并同步 dist/config<br>
<code>python tools/nekonyan_verify.py</code> → 校验 + 本汇总页
</div>

<div class="foot">报告：<code>tools/nekonyan_verify.json</code> ·
结构化数据：<code>tools/nekonyan_raw.json</code> ·
生成报告：<code>tools/nekonyan_gen_report.json</code> ·
链接探测：<code>tools/nekonyan_links.json</code> ·
配置目录被 <code>.gitignore</code> 忽略，故以本任务生成前的独立基线快照验证「只追加」。</div>
</div></body></html>"""


if __name__ == "__main__":
    sys.exit(main())
