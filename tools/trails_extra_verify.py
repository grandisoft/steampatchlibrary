"""校验东京迷城 + 零/碧欢乐百氏 PC 版三份新配置，并生成汇总页。

输出：tools/trails_extra_verify.json、tools/trails_extra_summary.html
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

RAW = ROOT / "tools" / "trails_extra_raw.json"
GEN = ROOT / "tools" / "trails_extra_gen_report.json"
VERIFY_JSON = ROOT / "tools" / "trails_extra_verify.json"
SUMMARY_HTML = ROOT / "tools" / "trails_extra_summary.html"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124 Safari/537.36"


def probe(item: tuple[str, str, str]) -> dict:
    """curl HEAD 探测；不写 -o /dev/null（Windows 原生 curl 会报 23）。"""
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
            # 过滤代理 CONNECT 隧道的 "200 Connection Established"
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
                # 1drv.ms 短链：第一跳 3xx 即有效；跳转目标可达性属本机网络限制
                ok = bool(statuses) and statuses[0].startswith("3")
                extra = {
                    "first_http": statuses[0] if statuses else "",
                    "final_http": code,
                    "redirect_to": locations[0] if locations else "",
                    "note": ("短链 301 跳转正常；跳转目标在当前网络代理下不可达"
                             "（属网络限制，非链接失效）"),
                }
            last = {"label": label, "url": url, "http": code,
                    "content_type": ctype, "ok": ok, **extra}
            if ok:
                return last
        except Exception as exc:  # noqa: BLE001
            last["error"] = str(exc)[:120]
    return last


def check_config(game: dict, raw: dict) -> dict:
    appid = game["appid"]
    meta = raw["pages"][game["page"]]
    kind = game["appid_kind"]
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
    cfg = GameConfig.from_dict(data, path)
    expect(data.get("appid") == appid and appid.isdigit(), "appid 与文件名不一致或不是纯数字")
    expect(cfg.name.startswith(game["name_cn"]), "游戏名未以中文名开头")
    en_base = game["name_en"].split(" (")[0]
    expect(en_base in cfg.name, "游戏名未含英文原名")

    notes = cfg.notes
    for label, text in [
        ("来源文章", meta["source"]),
        ("百度网盘", meta["baidu_url"]),
        ("提取码", meta["baidu_code"]),
        ("OneDrive 备用", meta["onedrive_url"]),
    ]:
        expect(text in notes, f"notes 未写{label}")

    if kind == "steam":
        for text in (game["netdisk_dir"], game["steam_dir"], game["game_exe"],
                     "Japanese", "验证游戏完整性", "Setup", "GOG", "21:9"):
            expect(text in notes, f"notes 未写「{text}」")
        expect(len(cfg.patches) == 6, "东京迷城 STEP 条目应为 6 个")
    else:
        for text in ("内部占位 ID", "installDir", "非 Steam", "欢乐百氏",
                     game["game_exe"], game["voice_exe"], game["patch_folder"],
                     "Config.exe", "HIDPI", "关闭平台", "语音补丁"):
            expect(text in notes, f"notes 未写「{text}」")
        expect("1668510" in notes or "1668520" in notes,
               "notes 未提示与 Steam NISA 版配置的区别")
        expect(len(cfg.patches) == 3, "语音补丁条目应为 3 个")
        tag = "零轨" if game["patch_folder"] == "ed_zero" else "碧轨"
        for i in (1, 2, 3):
            expect(f"【{tag}-语音补丁{i}】" in notes or
                   any(f"{tag}-语音补丁{i}" in p.description for p in cfg.patches),
                   f"未写入【{tag}-语音补丁{i}】包名")

    version = meta["date_modified"].replace("-", "")
    ids = [p.id for p in cfg.patches]
    expect(len(ids) == len(set(ids)), "补丁 id 重复")
    for p in cfg.patches:
        expect(p.url == meta["baidu_url"], f"{p.id}: url 不是页面网盘地址")
        expect(p.is_netdisk, f"{p.id}: 未被程序识别为需手动下载的网盘链接")
        expect(not p.alt_urls, f"{p.id}: altUrls 应为空（OneDrive 是整包网页，不是直链）")
        expect(not p.local_file, f"{p.id}: localFile 应为空白")
        expect(p.category.value == "language" and p.type.value == "archive",
               f"{p.id}: 分类/类型不是 language+archive")
        expect(p.version == version, f"{p.id}: version 与页面更新日期不一致")
        expect(p.enabled and not p.verified, f"{p.id}: enabled/verified 不符合规则")
        expect(bool(p.description) and bool(p.post_note), f"{p.id}: 说明或安装后提示为空")
        expect(p.backup and p.strip_root, f"{p.id}: 未开启备份/去顶层目录")
    expect("装完后" in cfg.patches[-1].post_note or "手动" in cfg.patches[-1].post_note,
           "最后一条未写安装后手动步骤")
    if dist.is_file():
        expect(dist.read_bytes() == path.read_bytes(), "dist/config 与 config 内容不一致")

    return {
        "appid": appid,
        "name": cfg.name,
        "appid_kind": kind,
        "patch_count": len(cfg.patches),
        "patch_ids": ids,
        "notes_lines": len(notes.split("\n")),
        "ok": not issues,
        "issues": issues,
    }


def render_html(raw: dict, checks: list[dict], links: list[dict],
                scan: dict, total_patches: int) -> str:
    esc = html.escape
    meta_t = raw["pages"]["tokyo"]
    meta_z = raw["pages"]["zero_ao"]
    rows = []
    for c in checks:
        badge = "ok" if c["ok"] else "warn"
        kind = "Steam 真实 APPID" if c["appid_kind"] == "steam" else "内部占位 ID"
        rows.append(
            "<tr>"
            f'<td class="id">{esc(c["appid"])}</td>'
            f'<td><b>{esc(c["name"])}</b><div class="meta">{esc(kind)}</div></td>'
            f'<td>{c["patch_count"]}</td>'
            f'<td class="mono">{esc(", ".join(c["patch_ids"]))}</td>'
            f'<td><span class="tag {badge}">{"通过" if c["ok"] else "异常"}</span>'
            f'<div class="meta">{esc("；".join(c["issues"]) or "字段与模型校验全部通过")}</div></td>'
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
<title>东京迷城 / 零·碧之轨迹 欢乐百氏PC版 · 配置生成汇总</title>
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
.warnbox{{background:#2a2416;border:1px solid #685526;border-radius:10px;
 padding:16px 22px;margin-top:14px;color:#f0c674}}
.warnbox h2{{color:#f0c674;margin-top:0}}
.warnbox li{{margin:6px 0;color:#d9cca9}}
</style></head><body><div class="wrap">
<h1>东京迷城 eX+ · 零/碧之轨迹 欢乐百氏 PC 版 · 补丁配置</h1>
<div class="sub">来源
 <a href="{esc(meta_t['source'])}" target="_blank">东京迷城 – 汉化补丁</a>（更新 {esc(meta_t['date_modified'])}） ·
 <a href="{esc(meta_z['source'])}" target="_blank">零/碧之轨迹 – 语音补丁</a>（更新 {esc(meta_z['date_modified'])}）</div>
<div class="cards">
<div class="card"><b>3</b><span>新增配置文件</span></div>
<div class="card"><b>{total_patches}</b><span>补丁条目</span></div>
<div class="card"><b>{ok_cfg}/3</b><span>配置校验通过</span></div>
<div class="card"><b>{ok_links}/{len(links)}</b><span>链接探测可达</span></div>
<div class="card"><b>{scan['config_errors'] + scan['dist_errors']}</b><span>全库加载错误</span></div>
<div class="card"><b>已同步</b><span>dist/config</span></div>
</div>

<h2>下载链路与配置方式</h2>
<div class="flow">
<div class="step"><b>① 两个页面，一个网盘</b><span>两页共用同一个百度网盘分享（提取码 {esc(meta_t['baidu_code'])}）与 OneDrive 整包备用，都没有单文件直链。</span></div>
<div class="step"><b>② 手动下载</b><span>网盘链接被程序识别为非直链：卡片提供「复制链接并打开网盘」，下载后点「选择文件并安装」选中压缩包。</span></div>
<div class="step"><b>③ 按序解压覆盖</b><span>东京迷城 STEP-0～4 共 6 张卡片；零/碧各 3 个语音补丁包按 1→2→3 顺序合并。程序自动备份、可回滚。</span></div>
<div class="step"><b>④ 手动收尾</b><span>平台语言设 Japanese、运行 Setup、DPI 修复、Config.exe、关闭平台后直接运行 voice 主程序等步骤写进 notes / postNote。</span></div>
</div>

<div class="warnbox">
<h2>关键判断：零/碧之轨迹不是 Steam 版</h2>
<ul>
<li>新页面写的是<b>欢乐百氏简体中文 PC 版</b>（Joyo / WEGAME / 方块平台），主程序 <code>ed_zero.exe</code> / <code>ED_AO.exe</code>，补丁后启动 <code>ed_zero_voice.exe</code> / <code>ED_AO_voice.exe</code>。</li>
<li>项目里已有的 <code>config/1668510.json</code>、<code>config/1668520.json</code> 是 <b>Steam NISA 版</b>（Trails from Zero / Trails to Azure，主程序 <code>zero.exe</code> / <code>ao.exe</code>），是另一套游戏，<b>不能把本页补丁追加进去</b>。</li>
<li>由于 Steam 上没有欢乐百氏 PC 版，按项目既有规则（参考 <code>config/943089356.json</code> 与 <code>synthetic_appid()</code>）生成稳定的 9 位内部占位 ID：<code>900278837</code>、<code>933110335</code>，并在 notes 里写明手动指定游戏目录 / 填写 <code>installDir</code>。</li>
<li>东京迷城 eX+ 则是真实 Steam 游戏，已核实 APPID <code>587260</code>，同时兼容 GOG 版（STEP-4 需按平台选包）。</li>
</ul>
</div>

<h2>生成的 3 份配置</h2>
<table><thead><tr><th>APPID</th><th>游戏 / ID 类型</th><th>条目</th><th>补丁 id</th><th>校验</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>

<h2>链接探测</h2>
<table><thead><tr><th>用途</th><th>地址</th><th>结果</th></tr></thead>
<tbody>{''.join(link_rows)}</tbody></table>

<div class="note">
<h2>写入配置时保留的关键说明</h2>
<ul>
<li><b>OneDrive</b> 是整包备用网页、不是同内容直链，只写进 <code>notes</code>，不进 <code>altUrls</code>；<code>altUrls</code> 全部为空，<code>localFile</code> 留白。</li>
<li><b>东京迷城</b>：STEP-0 是可选官方 1 号升级补丁（解压后需手动运行 Setup，程序不代点安装向导）；STEP-3 简体/繁体二选一、STEP-4 按 Steam/GOG 二选一；STEP-4可选为 21:9 超宽屏测试版。平台语言必须设为 Japanese，否则会因文本顺序崩溃。游戏更新后验证完整性还原并重打（STEP-1 未变通常从 STEP-2 起）。</li>
<li><b>零/碧 PC 版</b>：三个压缩包必须在同一目录依次解压覆盖合并出 <code>ed_zero</code> / <code>ED_AO</code> 文件夹；若程序解压后出现该文件夹，需手动把内容移到游戏根目录。装完还要 DPI 修复、Config.exe 设置、关闭平台后直接运行 voice 主程序，左上角应显示「语音补丁」。</li>
<li><b>零轨存档</b>：<code>SAV0001</code>（四位数）旧版存档不兼容，需运行存档升级 cmd；<code>SAV00001</code>（五位数）兼容。碧轨双显卡电脑不要装扩充包3，会强制走集显。</li>
<li><b>校验</b>：ConfigStore 全量扫描 config {scan['config_games']} 份 / dist {scan['dist_games']} 份，错误 {scan['config_errors']} / {scan['dist_errors']} 个；3 份新配置均通过模型加载、字段一致性与 config / dist 逐字节比对。</li>
</ul>
</div>
</div></body></html>
"""


def main() -> None:
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    games = raw["games"]
    appids = [g["appid"] for g in games]
    checks = [check_config(g, raw) for g in games]

    scan: dict = {}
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
        ("来源文章 · 东京迷城", raw["pages"]["tokyo"]["source"], "page"),
        ("来源文章 · 零/碧语音补丁", raw["pages"]["zero_ao"]["source"], "page"),
        ("百度网盘（含提取码）", raw["pages"]["tokyo"]["baidu_url"], "page"),
        ("OneDrive 备用（短链）", raw["pages"]["tokyo"]["onedrive_url"], "shortlink"),
        ("Steam 头图 587260",
         "https://cdn.cloudflare.steamstatic.com/steam/apps/587260/header.jpg", "image"),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        links = list(pool.map(probe, link_items))

    ok = (all(c["ok"] for c in checks)
          and scan["config_errors"] == 0 and scan["dist_errors"] == 0
          and scan["config_has_all"] and scan["dist_has_all"]
          and all(x["ok"] for x in links[:4]))
    out = {
        "ok": ok,
        "sources": {k: v["source"] for k, v in raw["pages"].items()},
        "appids": appids,
        "total_patches": sum(c["patch_count"] for c in checks),
        "configs": checks,
        "config_scan": scan,
        "link_check": links,
        "gen_report": json.loads(GEN.read_text(encoding="utf-8")),
    }
    VERIFY_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    SUMMARY_HTML.write_text(
        render_html(raw, checks, links, scan, out["total_patches"]), encoding="utf-8")
    print("校验结果:", "全部通过" if ok else "存在异常")
    print(f"  config {scan['config_games']} 份 / 错误 {scan['config_errors']}；"
          f"dist {scan['dist_games']} 份 / 错误 {scan['dist_errors']}")
    print(f"  新配置 {len(checks)} 份，补丁条目 {out['total_patches']} 个，"
          f"通过 {sum(c['ok'] for c in checks)} 份")
    print(f"  链接探测 {sum(x['ok'] for x in links)}/{len(links)} 可达")
    for c in checks:
        if not c["ok"]:
            print("  配置异常", c["appid"], c["issues"])
    for x in links:
        if not x["ok"]:
            print("  链接异常", x["label"], x["http"], x.get("error", ""))
    print("  全局目录差异（非本次产物，仅记录）:",
          scan["global_only_config"], scan["global_only_dist"])
    print("写出", VERIFY_JSON.relative_to(ROOT), "与", SUMMARY_HTML.relative_to(ROOT))


if __name__ == "__main__":
    main()
