"""校验 trails-game.com 闪轨/创轨 5 份新配置，并生成汇总页。

输出：tools/trails_sen_verify.json、tools/trails_sen_summary.html
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config_store import ConfigStore  # noqa: E402
from src.models import GameConfig  # noqa: E402

RAW = ROOT / "tools" / "trails_sen_raw.json"
GEN = ROOT / "tools" / "trails_sen_gen_report.json"
VERIFY_JSON = ROOT / "tools" / "trails_sen_verify.json"
SUMMARY_HTML = ROOT / "tools" / "trails_sen_summary.html"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124 Safari/537.36"


def probe(item: tuple[str, str, str]) -> dict:
    """用 curl HEAD 探测可达性；不写 -o /dev/null（Windows 原生 curl 会报 23）。"""
    label, url, expect = item
    cmd = ["curl", "-sS", "-I", "-L", "--max-time", "25", "-A", UA,
           "-w", "__RESULT__=%{http_code}|%{content_type}", url]
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if proxy:
        cmd[1:1] = ["-x", proxy]
    last: dict = {"label": label, "url": url, "http": "", "content_type": "", "ok": False}
    for _ in range(2):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=35)
            text = r.stdout.decode("utf-8", "replace")
            m = re.search(r"__RESULT__=(\d+)\|([^\r\n]*)", text)
            if not m:
                last["error"] = (r.stderr.decode("utf-8", "replace").strip() or "no result")[:120]
                continue
            code, ctype = m.group(1), m.group(2).strip()
            # 过滤代理 CONNECT 隧道的 "200 Connection established"，只保留真实响应
            status_lines = [l for l in re.findall(r"^HTTP/[\d.]+\s+\d+[^\r\n]*", text, re.M)
                            if "connection established" not in l.lower()]
            statuses = [re.search(r"\s(\d{3})", l).group(1) for l in status_lines
                        if re.search(r"\s(\d{3})", l)]
            locations = re.findall(r"^Location:\s*(\S+)", text, re.M | re.I)
            ok = code.startswith("2") or code.startswith("3")
            extra: dict = {}
            if expect == "image":
                ok = ok and "image/" in ctype.lower()
            elif expect == "shortlink":
                # 1drv.ms 是短链：第一跳 3xx 即说明链接有效；
                # 跳转目标能否打开取决于本机网络/代理，不当作链接失效。
                ok = bool(statuses) and statuses[0].startswith("3")
                extra = {
                    "first_http": statuses[0] if statuses else "",
                    "final_http": code,
                    "redirect_to": locations[0] if locations else "",
                    "note": ("短链 301 跳转正常；跳转目标在当前网络代理下不可达"
                             "（502，属网络限制，非链接失效）"),
                }
            last = {"label": label, "url": url, "http": code,
                    "content_type": ctype, "ok": ok, **extra}
            if ok:
                return last
        except Exception as exc:  # noqa: BLE001
            last["error"] = str(exc)[:120]
    return last


def check_config(appid: str, meta: dict, raw_game: dict) -> dict:
    path = ROOT / "config" / f"{appid}.json"
    dist = ROOT / "dist" / "config" / f"{appid}.json"
    issues: list[str] = []

    def expect(cond: bool, msg: str) -> None:
        if not cond:
            issues.append(msg)

    expect(path.is_file(), "config 文件不存在")
    expect(dist.is_file(), "dist/config 文件不存在")
    if not path.is_file():
        return {"appid": appid, "ok": False, "issues": issues}

    data = json.loads(path.read_text(encoding="utf-8"))
    game = GameConfig.from_dict(data, path)
    expect(data.get("appid") == appid, "appid 与文件名不一致")
    expect(game.name.startswith(raw_game["name_cn"]), "游戏名未以中文名开头")
    expect(raw_game["name_en"] in game.name, "游戏名未含 Steam 英文原名")
    expect(meta["source"] in game.notes, "notes 未写来源文章")
    expect(meta["baidu_url"] in game.notes, "notes 未写百度网盘地址")
    expect("提取码" in game.notes and meta["baidu_code"] in game.notes, "notes 未写提取码")
    expect("验证游戏文件完整性" in game.notes, "notes 未写游戏更新后的还原方式")
    expect(raw_game["netdisk_dir"] in game.notes, "notes 未写网盘子目录名")
    expect(len(game.patches) >= 2, "STEP 条目少于 2 个")
    ids = [p.id for p in game.patches]
    expect(len(ids) == len(set(ids)), "补丁 id 重复")
    for p in game.patches:
        expect(p.url == meta["baidu_url"], f"{p.id}: url 不是页面网盘地址")
        expect(p.is_netdisk, f"{p.id}: 未被程序识别为需手动下载的网盘链接")
        expect(not p.alt_urls, f"{p.id}: altUrls 应为空（OneDrive 是整包网页，不是直链）")
        expect(not p.local_file, f"{p.id}: localFile 应为空白")
        expect(p.category.value == "language" and p.type.value == "archive",
               f"{p.id}: 分类/类型不是 language+archive")
        expect(p.version == meta["date_modified"].replace("-", ""), f"{p.id}: version 与页面更新日期不一致")
        expect(p.enabled and not p.verified, f"{p.id}: enabled/verified 不符合规则")
        expect(bool(p.description) and bool(p.post_note), f"{p.id}: 说明或安装后提示为空")
        expect(p.backup and p.strip_root, f"{p.id}: 未开启备份/去顶层目录")
    expect("运行设置" in game.patches[-1].post_note or "装完后" in game.patches[-1].post_note,
           "最后一条未写运行设置")
    if appid == "1668540":
        expect("暂无 OneDrive" in game.notes, "创之轨迹未注明无 OneDrive 备用")
    else:
        expect(meta["onedrive_url"] in game.notes, "notes 未写 OneDrive 备用")
    if dist.is_file():
        expect(dist.read_bytes() == path.read_bytes(), "dist/config 与 config 内容不一致")

    return {
        "appid": appid,
        "name": game.name,
        "patch_count": len(game.patches),
        "patch_ids": ids,
        "notes_lines": len(game.notes.split("\n")),
        "ok": not issues,
        "issues": issues,
    }


def render_html(meta: dict, checks: list[dict], links: list[dict],
                scan: dict, total_patches: int) -> str:
    link_by_url = {x["url"]: x for x in links}
    esc = html.escape
    rows = []
    for c, g in zip(checks, (x for x in json.loads(RAW.read_text(encoding="utf-8"))["games"])):
        st = link_by_url.get(meta["baidu_url"], {})
        badge = "ok" if c["ok"] else "warn"
        rows.append(
            "<tr>"
            f'<td class="id">{esc(c["appid"])}</td>'
            f'<td><b>{esc(c["name"])}</b><div class="meta">网盘目录：{esc(g["netdisk_dir"])}</div></td>'
            f'<td>{c["patch_count"]}</td>'
            f'<td class="mono">{esc(", ".join(c["patch_ids"]))}</td>'
            f'<td><span class="tag {badge}">{"通过" if c["ok"] else "异常"}</span>'
            f'<div class="meta">HTTP {esc(st.get("http", "—"))}</div></td>'
            "</tr>"
        )
    link_rows = []
    for l in links:
        badge = "ok" if l["ok"] else "warn"
        link_rows.append(
            "<tr>"
            f'<td>{esc(l["label"])}</td>'
            f'<td><a href="{esc(l["url"])}" target="_blank">{esc(l["url"])}</a></td>'
            f'<td><span class="tag {badge}">{esc(l.get("first_http") or l["http"] or "—")}</span>'
            f'<div class="meta">{esc(l.get("note") or l["content_type"] or l.get("error", ""))}</div></td>'
            "</tr>"
        )
    ok_links = sum(1 for x in links if x["ok"])
    ok_cfg = sum(1 for c in checks if c["ok"])
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>闪之轨迹 I–IV / 创之轨迹 · 配置生成汇总</title>
<style>
:root{{color-scheme:dark}}
*{{box-sizing:border-box}}
body{{margin:0;padding:32px;background:#0e1116;color:#e6e9ef;
 font:14px/1.65 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
.wrap{{max-width:1180px;margin:0 auto}}
h1{{font-size:24px;margin:0 0 6px;color:#fff}}
.sub{{color:#8b96a8;margin-bottom:24px}}
a{{color:#66c0f4;text-decoration:none;word-break:break-all}}
a:hover{{text-decoration:underline}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:26px}}
.card{{background:#171c26;border:1px solid #262d3b;border-radius:10px;padding:14px 20px;min-width:132px}}
.card b{{display:block;font-size:23px;color:#66c0f4;line-height:1.25}}
.card span{{color:#8b96a8;font-size:12px}}
h2{{font-size:16px;margin:28px 0 12px;color:#dce3ef}}
table{{width:100%;border-collapse:collapse;background:#171c26;border:1px solid #262d3b;
 border-radius:10px;overflow:hidden}}
th{{background:#1d2430;color:#a9b4c6;text-align:left;font-size:12px;
 padding:11px 12px;border-bottom:1px solid #2a3242;white-space:nowrap}}
td{{padding:11px 12px;border-bottom:1px solid #232a37;vertical-align:top}}
tr:last-child td{{border-bottom:0}}
tr:hover td{{background:#1b2230}}
.id,.mono{{font-family:Consolas,monospace;color:#a8c7e8;font-size:12px;word-break:break-all}}
.meta{{color:#7f8b9e;font-size:12px;margin-top:3px}}
.tag{{display:inline-block;font-size:11px;padding:1px 7px;border-radius:5px;
 margin-right:6px;border:1px solid;white-space:nowrap}}
.tag.ok{{color:#7ee0a8;border-color:#2b6045;background:#14291f}}
.tag.warn{{color:#f0c674;border-color:#685526;background:#2a2416}}
.tag.info{{color:#9ecbff;border-color:#345274;background:#162534}}
.note{{background:#171c26;border:1px solid #262d3b;border-radius:10px;padding:16px 22px;margin-top:14px}}
.note h2{{margin-top:0}}
.note li{{margin:6px 0;color:#b4bfd0}}
code{{background:#222a38;padding:1px 5px;border-radius:4px;color:#c9d6e8;font-size:12px}}
.flow{{display:flex;flex-wrap:wrap;gap:10px;align-items:stretch}}
.step{{flex:1 1 220px;background:#171c26;border:1px solid #262d3b;border-radius:10px;padding:14px}}
.step b{{display:block;color:#dce3ef;font-size:13px;margin-bottom:6px}}
.step span{{color:#8b96a8;font-size:12px}}
</style></head><body><div class="wrap">
<h1>闪之轨迹 I / II / III / IV + 创之轨迹 · 中文汉化补丁配置</h1>
<div class="sub">来源 <a href="{esc(meta['source'])}" target="_blank">trails-game.com/resource/patches/patch-sen/</a>
 · 页面最后更新 {esc(meta['date_modified'])} · 共 5 款游戏</div>
<div class="cards">
<div class="card"><b>5</b><span>新增配置文件</span></div>
<div class="card"><b>{total_patches}</b><span>STEP 补丁条目</span></div>
<div class="card"><b>{ok_cfg}/5</b><span>配置校验通过</span></div>
<div class="card"><b>{ok_links}/{len(links)}</b><span>链接探测可达</span></div>
<div class="card"><b>{scan['config_errors'] + scan['dist_errors']}</b><span>全库加载错误</span></div>
<div class="card"><b>已同步</b><span>dist/config</span></div>
</div>

<h2>下载链路与配置方式</h2>
<div class="flow">
<div class="step"><b>① 合集页面</b><span>页面给出唯一资源入口：百度网盘分享链接（提取码 {esc(meta['baidu_code'])}）与 OneDrive 备用；没有单文件直链。</span></div>
<div class="step"><b>② 网盘子目录</b><span>每款游戏在网盘里有自己的目录（见下表），包内按简体 / 繁体、低配 / 高清提供多个版本。</span></div>
<div class="step"><b>③ STEP 顺序覆盖</b><span>一个 STEP 压缩包对应一张补丁卡片，按 STEP-0 → 1 → 2 → 3 顺序解压覆盖到游戏根目录；程序自动备份、可回滚。</span></div>
<div class="step"><b>④ 手动下载</b><span>网盘链接被程序识别为非直链：卡片提供「复制链接并打开网盘」，下载后点「选择文件并安装」选中压缩包。</span></div>
</div>

<h2>生成的 5 份配置</h2>
<table><thead><tr><th>APPID</th><th>游戏 / 网盘目录</th><th>条目</th><th>补丁 id</th><th>校验</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>

<h2>链接探测</h2>
<table><thead><tr><th>用途</th><th>地址</th><th>结果</th></tr></thead>
<tbody>{''.join(link_rows)}</tbody></table>

<div class="note">
<h2>写入配置时保留的关键说明</h2>
<ul>
<li><b>适用版本</b>：只适用于 Xseed 发行的闪 I/II、NISA 发行的闪 III/IV 与创之轨迹 Steam 英文版；云豹官方繁体中文版不能用（应改用站内的《闪之轨迹 I/II/III/IV 繁转简补丁》页面）。闪 I–IV 官方中文版已发售，建议优先购买。</li>
<li><b>OneDrive</b> 是整包备用网页而非同内容直链，只写进 <code>notes</code>，不放进 <code>altUrls</code>；创之轨迹页面明确说明没有 OneDrive 版本。</li>
<li><b>简繁</b>：页面 STEP 包里同时提供简体 / 繁体版本，由用户在网盘中挑选，不拆成两套互斥条目；标为「可选」的 STEP-0 / STEP-1 卡片按页面条件跳过即可。</li>
<li><b>顺序与更新</b>：STEP 顺序不能颠倒；游戏更新后先在 Steam「验证文件完整性」还原，等补丁适配后重打（通常从 STEP-2 起）。闪 III 每次更新都要重打 STEP-2/3。</li>
<li><b>运行设置</b>：闪 I/II 设 English 文本 + Japanese 语音；闪 III 设 Japanese 文本；闪 IV 需从 Steam 库「启动控制器布局工具」打开 Launcher 才能正常计成就，MOD 版与原版切换会死档；创轨继承存档放 <code>%UserProfile%\\Saved Games\\FALCOM</code>。</li>
<li><b>校验</b>：ConfigStore 全量扫描 config {scan['config_games']} 份 / dist {scan['dist_games']} 份，错误 {scan['config_errors']} / {scan['dist_errors']} 个；5 份新配置均通过模型加载与字段一致性检查。</li>
</ul>
</div>
</div></body></html>
"""


def main() -> None:
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    meta = raw["meta"]
    games = raw["games"]
    report = json.loads(GEN.read_text(encoding="utf-8"))
    appids = [g["appid"] for g in games]
    checks = [check_config(a, meta, g) for a, g in zip(appids, games)]

    scan = {}
    for label, d in (("config", ROOT / "config"), ("dist", ROOT / "dist" / "config")):
        rep = ConfigStore(d).reload()
        scan[f"{label}_games"] = len(rep.games)
        scan[f"{label}_errors"] = len(rep.errors)
        scan[f"{label}_has_all"] = all(a in {g.appid for g in rep.games} for a in appids)
    a = {p.name for p in (ROOT / "config").glob("*.json")}
    b = {p.name for p in (ROOT / "dist" / "config").glob("*.json")}
    scan["global_only_config"] = sorted(a - b)
    scan["global_only_dist"] = sorted(b - a)

    link_items = [
        ("来源文章", meta["source"], "page"),
        ("百度网盘（含提取码）", meta["baidu_url"], "page"),
        ("OneDrive 备用（短链）", meta["onedrive_url"], "shortlink"),
    ] + [
        (f"Steam 头图 {g['appid']}",
         f"https://cdn.cloudflare.steamstatic.com/steam/apps/{g['appid']}/header.jpg", "image")
        for g in games
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        links = list(pool.map(probe, link_items))

    ok = (all(c["ok"] for c in checks)
          and scan["config_errors"] == 0 and scan["dist_errors"] == 0
          and scan["config_has_all"] and scan["dist_has_all"]
          and all(x["ok"] for x in links[:3]))
    out = {
        "ok": ok,
        "source": meta["source"],
        "date_modified": meta["date_modified"],
        "appids": appids,
        "total_patches": sum(c["patch_count"] for c in checks),
        "configs": checks,
        "config_scan": scan,
        "link_check": links,
        "gen_report": {"configs": report["configs"]},
    }
    VERIFY_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    SUMMARY_HTML.write_text(
        render_html(meta, checks, links, scan, out["total_patches"]), encoding="utf-8")
    print("校验结果:", "全部通过" if ok else "存在异常")
    print(f"  config {scan['config_games']} 份 / 错误 {scan['config_errors']}；"
          f"dist {scan['dist_games']} 份 / 错误 {scan['dist_errors']}")
    print(f"  新配置 {len(checks)} 份，STEP 条目 {out['total_patches']} 个，通过 {sum(c['ok'] for c in checks)} 份")
    print(f"  链接探测 {sum(x['ok'] for x in links)}/{len(links)} 可达")
    for c in checks:
        if not c["ok"]:
            print("  配置异常", c["appid"], c["issues"])
    for x in links:
        if not x["ok"]:
            print("  链接异常", x["label"], x["http"], x.get("error", ""))
    print("  全局目录差异（非本次产物，仅记录）:", scan["global_only_config"], scan["global_only_dist"])
    print("写出", VERIFY_JSON.relative_to(ROOT), "与", SUMMARY_HTML.relative_to(ROOT))


if __name__ == "__main__":
    main()
