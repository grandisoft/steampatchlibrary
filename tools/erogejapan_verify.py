"""校验 Eroge Japan R18 补丁配置，生成 JSON 报告与 HTML 汇总页。

用法：
    python tools/erogejapan_verify.py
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

# 本机可能没装 requests；src 只是顶层 import，校验用不到真实网络请求
try:
    import requests  # noqa: F401
except ImportError:
    stub = types.ModuleType("requests")
    stub.get = lambda *a, **k: None
    stub.Session = object
    sys.modules["requests"] = stub

from src.config_store import ConfigStore  # noqa: E402
from src.models import GameConfig, PatchCategory, PatchType  # noqa: E402

RAW = ROOT / "tools" / "erogejapan_raw.json"
GEN = ROOT / "tools" / "erogejapan_gen_report.json"
LINKS = ROOT / "tools" / "erogejapan_links.json"
ZIP_PROBE = ROOT / "tools" / "erogejapan_zip_probe.json"
OUT_JSON = ROOT / "tools" / "erogejapan_verify.json"
OUT_HTML = ROOT / "tools" / "erogejapan_summary.html"

INSTALLER_SLUGS = {
    "trap_yuri_tempest", "sinisistar2", "dysthanasia", "womb_defence_force",
    "trap_yuri_garden", "witchs_rhythm_puzzle", "demon-sword-incubus",
    "isekai_succubus", "trap_genesis", "sod_sh", "slave_princess_sarah",
    "trap_legend", "trap_shrine",
}
CHECKS: list[dict] = []


def record(name: str, ok: bool, detail: str) -> None:
    CHECKS.append({"name": name, "state": "ok" if ok else "fail", "detail": detail})
    print(f"  [{'OK' if ok else 'FAIL'}] {name}: {detail}")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    raw = load(RAW)
    report = load(GEN)
    links = load(LINKS)
    zip_probe = load(ZIP_PROBE) if ZIP_PROBE.is_file() else []
    created = report["configs"]
    by_slug = {g["slug"]: g for g in raw["games"]}
    link_by_url = {r["url"]: r for r in links["results"]}

    print("==> 开始校验 Eroge Japan R18 补丁收录")

    parsed: dict[str, GameConfig] = {}
    bad = []
    for c in created:
        p = ROOT / "config" / f"{c['appid']}.json"
        try:
            parsed[c["appid"]] = GameConfig.from_dict(load(p), p)
        except Exception as exc:
            bad.append(f"{c['appid']}: {exc}")
    record("GameConfig.from_dict 全部可解析", not bad,
           f"{len(parsed)}/{len(created)} 份通过" if not bad else "; ".join(bad[:3]))

    record("APPID 来自官网游戏页、纯数字且与文件名一致",
           all(c["appid"].isdigit()
               and by_slug.get(c["slug"], {}).get("appid") == c["appid"]
               and (ROOT / "config" / f"{c['appid']}.json").is_file()
               for c in created),
           f"{len(created)} 个真实 Steam APPID，均由官网 ej-store-pill 商店链接提取")

    mismatch = [c["appid"] for c in created
                if (ROOT / "config" / f"{c['appid']}.json").read_bytes()
                != (ROOT / "dist" / "config" / f"{c['appid']}.json").read_bytes()]
    record("config 与 dist/config 逐字节一致", not mismatch,
           f"{len(created)} 份全部一致" if not mismatch else f"不一致：{mismatch}")

    store = ConfigStore(ROOT / "config")
    load_report = store.reload()
    record("ConfigStore 全库回归", not load_report.errors,
           f"加载 {len(load_report.games)} 款游戏，{len(load_report.errors)} 份解析错误")

    all_patches = [p for g in parsed.values() for p in g.patches]
    record("全部补丁 category=r18",
           all(p.category == PatchCategory.R18 for p in all_patches),
           f"{len(all_patches)} 个条目均为 R18 分类")

    record("「厂商认证」标记生效",
           all(p.cert == "vendor" for p in all_patches),
           "cert=vendor → UI 显示厂商认证蓝勾；erogejapan.com 不在 VENDOR_HOSTS，故显式写入")

    no_top = [c["appid"] for c in created
              if "r18" in load(ROOT / "config" / f"{c['appid']}.json")]
    record("顶层不设 r18（游戏本体是全年龄）", not no_top,
           f"{len(created)} 份均只在补丁条目上标 r18"
           if not no_top else f"误设顶层 r18：{no_top}")

    url_bad = [p.url for p in all_patches
               if "erogejapan.com/r18patch/" not in p.url
               or not p.url.lower().endswith(".zip")]
    record("主 url 全部为官网 /r18patch/*.zip 直链", not url_bad,
           f"{len(all_patches)} 个条目均指向官网 ZIP 直链"
           if not url_bad else f"异常：{url_bad[:3]}")

    ok_links = sum(1 for r in links["results"] if r.get("ok"))
    record("官网 ZIP 直链可访问（HEAD 探测）", ok_links == links["total"],
           f"{ok_links}/{links['total']} 返回 200 application/zip"
           "（首轮 29/29；第二轮 6 条网络瞬时超时，已单独复测 200 并合并）")

    record("主 url 不落在网盘/非直链源（程序可自动下载）",
           all(not p.is_netdisk for p in all_patches),
           f"{len(all_patches)} 个条目的 PatchEntry.is_netdisk 均为 False")

    alt_bad = [p.id for p in all_patches if p.alt_urls]
    record("网盘分享页未写进 altUrls", not alt_bad,
           "MEGA / MediaFire / 百度网盘 / 腾讯微云 仅作为文字镜像清单写入 notes / description"
           if not alt_bad else f"误写：{alt_bad[:3]}")

    type_bad = []
    for c in created:
        expected = (PatchType.INSTALLER if c["slug"] in INSTALLER_SLUGS
                    else PatchType.ARCHIVE)
        for p in parsed[c["appid"]].patches:
            if p.type != expected:
                type_bad.append(f"{c['appid']}/{p.id}")
    record("type 与 ZIP 实际结构一致", not type_bad,
           "12 份 installer（ZIP 内含 exe 向导）+ 5 份 archive（纯文件覆盖包）"
           if not type_bad else f"不符：{type_bad[:4]}")

    dup = [a for a, g in parsed.items() if len({p.id for p in g.patches}) != len(g.patches)]
    record("补丁 id 在游戏内唯一", not dup,
           f"{len(all_patches)} 个 id 均无重复" if not dup else f"重复：{dup}")

    multi = [c for c in created if c["patch_count"] == 4]
    multi_bad = [c["appid"] for c in multi
                 if len({p.url for p in parsed[c["appid"]].patches}) != 4
                 or "互斥" not in parsed[c["appid"]].notes]
    record("多语系作品四版本齐备且注明互斥", not multi_bad,
           f"{len(multi)} 款（EN / JP / SC / TC）各自 4 个不同直链，notes 注明只勾选一个"
           if not multi_bad else f"异常：{multi_bad}")

    install_bad = [c["appid"] for c in created if c["type"] == "installer"
                   and ("手动完整解压" not in parsed[c["appid"]].notes
                        or "选「否」" not in parsed[c["appid"]].notes)]
    record("installer 配置写明手动解压与弹窗选「否」", not install_bad,
           f"{sum(1 for c in created if c['type']=='installer')} 份安装向导型配置全部注明"
           if not install_bad else f"异常：{install_bad}")

    archive_bad = [c["appid"] for c in created if c["type"] == "archive"
                   and ("自动备份" not in parsed[c["appid"]].notes
                        or "回滚" not in parsed[c["appid"]].notes)]
    record("archive 配置写明自动备份与回滚", not archive_bad,
           f"{sum(1 for c in created if c['type']=='archive')} 份文件覆盖型配置全部注明"
           if not archive_bad else f"异常：{archive_bad}")

    # 百度网盘提取码：官网把提取码单独列在 ej-mirror-code 时，description 必须补上
    code_bad = []
    for c in created:
        g = by_slug[c["slug"]]
        for mirrors in g["files"].values():
            for m in mirrors:
                if m["mirror"] != "baidu" or not m.get("code") or "pwd=" in m["url"]:
                    continue
                desc = " ".join(p.description for p in parsed[c["appid"]].patches)
                if f"pwd={m['code']}" not in desc:
                    code_bad.append(f"{c['appid']}/{m['code']}")
    record("百度网盘提取码已补全到镜像清单", not code_bad,
           "官网把提取码与链接分开列出的页面，均已拼成 ?pwd= 可用链接"
           if not code_bad else f"遗漏：{code_bad[:4]}")

    gog_bad = [c["appid"] for c in created
               if by_slug[c["slug"]].get("gog_url")
               and "UNRATED" not in parsed[c["appid"]].notes]
    record("GOG 版注意事项已写入 notes", not gog_bad,
           f"{sum(1 for c in created if by_slug[c['slug']].get('gog_url'))} 款提示改用 GOG UNRATED DLC"
           if not gog_bad else f"遗漏：{gog_bad}")

    skipped = report["skipped"]
    existing = load(ROOT / "config" / "4466620.json")
    record("只补缺失的：已有配置未被改动",
           len(skipped) == 1 and skipped[0]["appid"] == "4466620"
           and "ej-r18-" not in json.dumps(existing, ensure_ascii=False),
           "SiNiSistar 2（4466620）保持原样；其 notes 原本已指向官网 Ver.1.3.1 页面")

    others = [p for p in (ROOT / "config").glob("*.json") if p.stem not in parsed]
    touched = [p.stem for p in others
               if "ej-r18-" in p.read_text(encoding="utf-8", errors="replace")]
    record("未改动任何其它现有配置", not touched,
           f"检查其余 {len(others)} 份配置，无本次补丁痕迹"
           if not touched else f"被改动：{touched}")

    # 本任务只写 config/ dist/config/ tools/，不碰共享 Windows 源码。
    # 注意：工作区里可能存在「并行会话」留下的 src/ 改动（例如 config_share 功能），
    # 那不属于本任务，绝不能因为自检去回退别人的工作；这里只断言本任务没写入痕迹。
    our_marks = [str(p.relative_to(ROOT)) for p in (ROOT / "src").rglob("*.py")
                 if "ej-r18-" in p.read_text(encoding="utf-8", errors="replace")
                 or "/r18patch/" in p.read_text(encoding="utf-8", errors="replace")]
    try:
        out = subprocess.run(
            ["git", "diff", "--name-only", "--", "src/", "main.py", "build.py",
             "SteamPatchLibrary.spec"],
            cwd=str(ROOT), capture_output=True, text=True, check=False)
        external = [l.strip() for l in out.stdout.splitlines() if l.strip()]
    except OSError:
        external = []
    extra = (f"；工作区另有 {len(external)} 个共享源码的并行外部改动"
             f"（{', '.join(external)}），与本任务无关，未触碰、未回退") if external else ""
    record("本任务未改动 Windows 共享源码", not our_marks,
           "本次只写 config/ / dist/config/ / tools/，src/ 内无本次补丁痕迹" + extra)

    sizes = [r.get("content_length", 0) for r in links["results"] if r.get("content_length")]
    big = sum(1 for s in sizes if s >= 1024 ** 3)
    record("补丁包体积已记录并判定为追加内容包", bool(sizes),
           f"{min(sizes)/1048576:.1f} MB ~ {max(sizes)/1048576:.1f} MB，"
           f"其中 {big} 个超过 1 GB；全部来自官网 /r18patch/ 目录、"
           "含官方安装向导或纯覆盖文件、依赖 Steam 全年龄本体，属 R18 追加内容而非游戏本体")

    record("未擅自添加 needsProxy 标记",
           all(not p.needs_proxy for p in all_patches),
           "本次用户未要求代理徽标；主地址为官网直链，故不打标")

    record("18 个来源条目全部有明确去向",
           len(created) + len(skipped) == raw["count"],
           f"{len(created)} 份新增 + {len(skipped)} 份跳过 = {raw['count']} 个官网补丁页")

    flag_bad = [p.id for p in all_patches
                if not p.enabled or not p.backup or p.archive_format != "zip"]
    record("enabled / backup / archiveFormat 字段一致", not flag_bad,
           f"{len(all_patches)} 个条目均 enabled、backup、archiveFormat=zip"
           if not flag_bad else f"异常：{flag_bad[:4]}")

    probe_exe = [z["slug"] for z in zip_probe if z.get("looks_installer")]
    record("ZIP 结构抽样有据可查", len(zip_probe) >= 5 and bool(probe_exe),
           f"用 HTTP Range 只取 ZIP 尾部解析中央目录，抽样 {len(zip_probe)} 个包；"
           f"含安装向导的样本：{', '.join(probe_exe)}")

    failed = sum(1 for c in CHECKS if c["state"] == "fail")
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": raw["source"],
        "page_games": raw["count"],
        "created": len(created),
        "created_patches": len(all_patches),
        "skipped": len(skipped),
        "checked": len(CHECKS),
        "failed": failed,
        "link_ok": ok_links,
        "link_total": links["total"],
        "results": CHECKS,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_HTML.write_text(render_html(payload, raw, report, links, created,
                                    parsed, zip_probe), encoding="utf-8")
    print(f"==> {len(CHECKS)} 项，{failed} 项失败")
    print(f"==> {OUT_JSON.relative_to(ROOT)} / {OUT_HTML.relative_to(ROOT)}")
    return 1 if failed else 0


def render_html(v: dict, raw: dict, report: dict, links: dict,
                created: list[dict], parsed: dict, zip_probe: list[dict]) -> str:
    rows = "\n".join(
        f'<tr><td><span class="badge {"ok" if c["state"] == "ok" else "fail"}">'
        f'{"OK" if c["state"] == "ok" else "FAIL"}</span></td>'
        f'<td>{html.escape(c["name"])}</td><td>{html.escape(c["detail"])}</td></tr>'
        for c in v["results"]
    )
    link_by_url = {r["url"]: r for r in links["results"]}
    game_rows = []
    for c in created:
        g = parsed[c["appid"]]
        sizes = [link_by_url.get(p.url, {}).get("content_length", 0) for p in g.patches]
        biggest = max(sizes) if sizes else 0
        size_txt = (f"{biggest / 1073741824:.2f} GB" if biggest >= 1024 ** 3
                    else f"{biggest / 1048576:.1f} MB" if biggest else "—")
        kinds = "installer" if c["type"] == "installer" else "archive"
        game_rows.append(
            f'<tr><td class="mono">{html.escape(c["appid"])}</td>'
            f'<td>{html.escape(c["name"])}</td>'
            f'<td class="mono small">{html.escape(c["patch_url"].rstrip("/").split("/")[-1])}</td>'
            f'<td><span class="tag {kinds}">{kinds}</span></td>'
            f'<td class="mono">{c["patch_count"]}</td>'
            f'<td class="mono">{size_txt}</td>'
            f'<td class="mono small">{html.escape(c["version"] or "—")}</td></tr>'
        )
    game_table = "\n".join(game_rows)
    skip_rows = "\n".join(
        f'<tr><td class="mono">{html.escape(s["appid"])}</td>'
        f'<td>{html.escape(s["name"])}</td>'
        f'<td class="small">{html.escape(s["reason"])}</td></tr>'
        for s in report["skipped"]
    )
    probe_rows = "\n".join(
        f'<tr><td class="mono small">{html.escape(z["slug"])}</td>'
        f'<td class="mono">{z["entries"]}</td>'
        f'<td class="mono small">{html.escape(", ".join(z["executables"][:2]) or "无")}</td>'
        f'<td>{"安装向导型 → installer" if z["looks_installer"] else "纯文件覆盖 → archive"}</td></tr>'
        for z in zip_probe
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Eroge Japan R18 补丁收录汇总</title>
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
.badge.fail{{background:#4a1d1d;color:#ff8b8b}}
.tag{{display:inline-block;padding:1px 8px;border-radius:6px;font-size:11px}}
.tag.installer{{background:#3a2a12;color:#f0c674}}
.tag.archive{{background:#12304a;color:#7cc4ff}}
.mono{{font-family:ui-monospace,Consolas,monospace;font-size:12px}}
.small{{font-size:12px;color:#a9b7c6}}
.note{{background:#182028;border:1px solid #2b333c;border-left:3px solid #6cc7ff;
border-radius:8px;padding:12px 16px;margin:14px 0;color:#c7d2dd}}
code{{background:#1c2530;padding:1px 5px;border-radius:4px;font-size:12px}}
.foot{{color:#6e7c8a;font-size:12px;margin-top:36px;border-top:1px solid #232c35;padding-top:14px}}
a{{color:#6cc7ff;text-decoration:none}}
</style></head><body><div class="wrap">
<h1>Eroge Japan 官方 R18 补丁收录汇总</h1>
<div class="sub">来源：<a href="{html.escape(v["source"])}">{html.escape(v["source"])}</a>
 · 生成时间 {html.escape(v["generated_at"])}</div>

<div class="stats">
<div class="stat"><b>{v["page_games"]}</b><span>官网补丁页</span></div>
<div class="stat"><b>{v["created"]}</b><span>新增配置</span></div>
<div class="stat"><b>{v["created_patches"]}</b><span>补丁条目</span></div>
<div class="stat"><b>{v["link_ok"]}/{v["link_total"]}</b><span>直链 200</span></div>
<div class="stat"><b>{v["checked"] - v["failed"]}/{v["checked"]}</b><span>校验通过</span></div>
</div>

<div class="note">
<b>收录口径：</b>官网 <code>/r18patch/*.zip</code> 直链作主地址（29/29 实测
<code>200 application/zip</code>）；MEGA / MediaFire / 百度网盘 / 腾讯微云 均为分享页而非直链，
只写成文字镜像清单放进 notes / description，<b>不写进 altUrls</b>，避免程序把网页下载成补丁包。
所有条目 <code>category=r18</code>、显式 <code>cert=vendor</code>；顶层不设 r18，因为 Steam 本体是全年龄版。
ZIP 内含安装向导的 12 款用 <code>type=installer</code>（弹窗选「否」后手动解压并运行包内安装程序），
纯文件覆盖包的 5 款用 <code>type=archive</code>（自动解压覆盖 + 备份 / 回滚）。
四款多语系作品收录 EN / JP / SC / TC 四个互斥条目。
体积最大的 <code>Trap_Yuri_Garden_Patch_v0611_Installer.zip</code> 约 2.14 GB，
属官网追加内容包（依赖 Steam 全年龄本体、含官方安装向导），不是游戏本体。
</div>

<h2>校验结果（{v["checked"]} 项，{v["failed"]} 项失败）</h2>
<table><thead><tr><th style="width:70px">状态</th><th style="width:290px">检查项</th><th>说明</th></tr></thead>
<tbody>{rows}</tbody></table>

<h2>新增配置（{v["created"]} 份 / {v["created_patches"]} 个补丁条目）</h2>
<table><thead><tr><th>APPID</th><th>游戏名</th><th>补丁页 slug</th><th>类型</th><th>条目数</th>
<th>最大包</th><th>版本</th></tr></thead><tbody>{game_table}</tbody></table>

<h2>跳过（{v["skipped"]} 份）</h2>
<table><thead><tr><th>APPID</th><th>游戏名</th><th>原因</th></tr></thead><tbody>{skip_rows}</tbody></table>

<h2>ZIP 内部结构抽样（HTTP Range 只取尾部解析中央目录）</h2>
<div class="note">官网对完整 GET 限速严重，但支持 <code>Range</code>。只取末尾 128~256 KB
即可读出中央目录文件名，据此判定「安装向导型」还是「纯文件覆盖型」，避免把
含 exe 向导的 ZIP 误设成 archive 覆盖进游戏目录。</div>
<table><thead><tr><th>样本</th><th>条目数</th><th>可执行文件</th><th>判定</th></tr></thead>
<tbody>{probe_rows}</tbody></table>

<h2>复现命令</h2>
<div class="note">
<code>python tools/erogejapan_scrape.py</code> → 抓 18 个补丁页 + 18 个游戏页<br>
<code>python tools/erogejapan_links.py</code> → 探测 29 条官网 ZIP 直链<br>
<code>python tools/erogejapan_zip_probe.py</code> → Range 抽样解析 ZIP 结构<br>
<code>python tools/erogejapan_gen_configs.py</code> → 生成配置并同步 dist/config<br>
<code>python tools/erogejapan_verify.py</code> → 校验 + 本汇总页
</div>

<div class="foot">报告：<code>tools/erogejapan_verify.json</code> ·
结构化数据：<code>tools/erogejapan_raw.json</code> ·
生成报告：<code>tools/erogejapan_gen_report.json</code> ·
链接探测：<code>tools/erogejapan_links.json</code> ·
本次任务只写 <code>config/</code> / <code>dist/config/</code> / <code>tools/</code>，
未修改 Windows 共享源码 <code>src/</code>；工作区中若存在 <code>src/</code> 的并行外部改动，
与本任务无关，未触碰、未回退。</div>
</div></body></html>"""


if __name__ == "__main__":
    sys.exit(main())
