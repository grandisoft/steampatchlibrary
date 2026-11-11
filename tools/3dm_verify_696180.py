"""校验 3DM《灵弹魔女》配置：加载、字段、来源一致性、链接可达性、RAR 解压能力。

用法：python tools/3dm_verify_696180.py
输出：tools/3dm_696180_verify.json
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config_store import ConfigStore  # noqa: E402
from src.installer import _extract_to_temp  # noqa: E402
from src.sevenzip import find_7zip, version  # noqa: E402

APPID = "696180"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"


def probe(item: tuple[str, str]) -> dict:
    """用 curl -I 探测（HEAD 无 body，避免 Windows 下 /dev/null 路径问题）。"""
    label, url = item
    out = {"label": label, "url": url, "http": "", "content_type": "", "length": "", "ranges": "", "ok": False}
    cmd = ["curl", "-sS", "-I", "-L", "--max-time", "25", "-A", UA,
           "-w", "__RESULT__=%{http_code}|%{content_type}", url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=32)
        text = r.stdout.decode("utf-8", "replace")
        m = re.search(r"__RESULT__=(\d+)\|([^\r\n]*)", text)
        lengths = re.findall(r"Content-Length:\s*(\d+)", text, re.I)
        ranges = re.findall(r"Accept-Ranges:\s*(\S+)", text, re.I)
        code = m.group(1) if m else ""
        ctype = m.group(2).strip() if m else ""
        out.update({
            "http": code,
            "content_type": ctype,
            "length": lengths[-1] if lengths else "",
            "ranges": ranges[-1].strip() if ranges else "",
            "ok": code.startswith("2"),
        })
        if not out["ok"]:
            out["error"] = (r.stderr.decode("utf-8", "replace").strip() or "HTTP 非 2xx")[:160]
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)[:160]
    return out


def check_rar_support() -> dict:
    """验证 rar 分支确实能用随程序打包的 7-Zip 解压（不再依赖未打包的 rarfile）。"""
    exe = find_7zip()
    formats = ""
    if exe:
        try:
            r = subprocess.run([str(exe), "i"], capture_output=True, text=True, timeout=15)
            formats = "\n".join(l.strip() for l in (r.stdout + r.stderr).splitlines()
                                if " Rar " in l or " Rar5 " in l)
        except Exception:  # noqa: BLE001
            pass
    work = Path(tempfile.mkdtemp(prefix="sph_rar_check_"))
    src = work / "sample.bin"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("Game/hello.txt", "ok")
    rar = work / "sample.rar"
    rar.write_bytes(src.read_bytes())
    dest = work / "out"
    dest.mkdir()
    logs: list[str] = []
    try:
        _extract_to_temp(rar, "rar", dest, logs.append)
        extracted = [str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file()]
        ok = extracted == [str(Path("Game") / "hello.txt")]
    except Exception as exc:  # noqa: BLE001
        ok = False
        logs.append(f"{type(exc).__name__}: {exc}")
        extracted = []
    return {
        "sevenzip": str(exe) if exe else "",
        "sevenzip_version": version(),
        "declares_rar": "Rar" in formats and "Rar5" in formats,
        "rar_formats": formats,
        "extract_via_7zip": any("7-Zip 解压" in l for l in logs),
        "sample_extracted": extracted,
        "ok": bool(exe) and ok,
        "logs": logs,
    }


def main() -> None:
    cfg_path = ROOT / "config" / f"{APPID}.json"
    dist_path = ROOT / "dist" / "config" / f"{APPID}.json"
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    gen = json.loads((ROOT / "tools" / "3dm_696180_report.json").read_text(encoding="utf-8"))

    issues: list[str] = []
    def expect(cond: bool, msg: str) -> None:
        if not cond:
            issues.append(msg)

    expect(raw.get("appid") == APPID == cfg_path.stem, "appid 与文件名不一致")
    expect(bool(raw.get("name")), "缺少游戏名")
    expect(len(raw.get("patches", [])) == 1, "补丁条目数应为 1")

    p = raw["patches"][0]
    expect(p.get("category") == "language", "category 应为 language")
    expect(p.get("type") == "archive", "type 应为 archive")
    expect(p.get("archiveFormat") in ("auto", "zip", "7z", "rar"), "archiveFormat 非法")
    expect(p.get("url") == gen["resource"]["direct_url"], "url 与落地页解析出的直链不一致")
    expect(p.get("url", "").endswith(".rar"), "url 不是 RAR 直链")
    expect(gen["resource"]["pan_url"] in raw["notes"], "notes 缺少迅雷网盘备用地址")
    expect(gen["source_page"] in raw["notes"], "notes 缺少 3DM 来源页")
    expect("3.53GB" in raw["notes"], "notes 缺少包体大小提示")
    expect(p.get("backup") is True and p.get("enabled") is True, "备份/启用标志异常")
    expect(p.get("verified") is False, "第三方补丁不应标记 verified")

    scan = {}
    for label, d in (("config", ROOT / "config"), ("dist/config", ROOT / "dist" / "config")):
        rep = ConfigStore(d).reload()
        errs = [f"{Path(path).name}: {msg}" for path, msg in rep.errors]
        scan[label] = {"games": len(rep.games), "errors": errs}
        expect(not errs, f"{label} 存在加载错误：{errs[:3]}")
    expect(dist_path.is_file(), "dist/config 未同步")
    if dist_path.is_file():
        expect(dist_path.read_bytes() == cfg_path.read_bytes(), "dist/config 与 config 内容不一致")

    game = next((g for g in ConfigStore(ROOT / "config").reload().games if g.appid == APPID), None)
    model_info = {}
    expect(game is not None, "ConfigStore 未加载出新游戏")
    if game:
        entry = game.patches[0]
        model_info = {
            "display_name": game.display_name,
            "patch_count": len(game.patches),
            "type": entry.type.value,
            "category": entry.category.value,
            "archive_format": entry.archive_format,
            "is_netdisk": entry.is_netdisk,
            "cert_kind": entry.cert_kind,
            "all_urls": entry.all_urls,
            "has_post_note": bool(entry.post_note),
        }
        expect(not entry.is_netdisk, "直链被误判为网盘来源")
        expect(entry.cert_kind == "", "第三方补丁不应带认证标识")
        expect(bool(entry.post_note), "postNote 未加载")

    urls = [
        ("补丁直链", gen["resource"]["direct_url"]),
        ("迅雷网盘备用", gen["resource"]["pan_url"]),
        ("3DM 来源页", gen["source_page"]),
        ("3DM 资源落地页", gen["down_relay"]["box_url"]),
        ("Steam 头图", raw.get("header", "")),
    ]
    with ThreadPoolExecutor(max_workers=3) as pool:
        links = list(pool.map(probe, urls))
    direct = links[0]
    expect(direct["ok"] and "rar" in direct["content_type"].lower(),
           f"补丁直链不可用：{direct}")
    expect(direct.get("ranges", "").lower() == "bytes", "直链不支持断点续传")

    rar = check_rar_support()
    expect(rar["ok"] and rar["extract_via_7zip"], "RAR 解压未走 7-Zip 路径")

    result = {
        "appid": APPID,
        "config": str(cfg_path.relative_to(ROOT)),
        "dist_config": str(dist_path.relative_to(ROOT)),
        "issues": issues,
        "ok": not issues,
        "config_scan": scan,
        "model": model_info,
        "link_check": links,
        "rar_extraction": rar,
    }
    out = ROOT / "tools" / "3dm_696180_verify.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("校验", "通过" if result["ok"] else "发现问题")
    print("  配置扫描：config %(config)s / dist %(dist)s 份，错误 %(e)s" % {
        "config": scan["config"]["games"], "dist": scan["dist/config"]["games"],
        "e": len(scan["config"]["errors"]) + len(scan["dist/config"]["errors"])})
    for l in links:
        print(f"  {l['http']:>3} {l['content_type']:<32} {'OK' if l['ok'] else 'FAIL':<4} {l['label']}")
    print("  RAR 解压走 7-Zip:", rar["extract_via_7zip"], "| 声明支持 Rar/Rar5:", rar["declares_rar"])
    if issues:
        print("  问题：", *issues, sep="\n    - ")


if __name__ == "__main__":
    main()
