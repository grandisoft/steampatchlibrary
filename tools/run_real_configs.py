"""用本地 HTTP 服务器 + 按真实结构生成的测试包，把 5 份真实汉化配置各跑一遍。

沙箱无法访问 GitHub Release CDN，这里把每一份配置里真实的下载地址临时换成
本地服务器提供的、'同款归档结构'的测试包，从而验证：
  - 配置能被正确加载（APPID / 字段 / 类型）
  - 下载器能跑通（分目录归档到 downloads/<APPID>/<patch_id>）
  - 安装引擎能正确处理每种结构（7z / zip、单顶层剥离、多顶层原样落盘）
  - 备份与回滚逻辑可用

真实 GitHub 地址不变，仅在内存里改写 URL 用于本次验证。
"""
from __future__ import annotations

import http.server
import os
import shutil
import socketserver
import sys
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config_store import ConfigStore  # noqa: E402
from src.downloader import download  # noqa: E402
from src.installer import install_archive, restore_backup  # noqa: E402

WORK = ROOT / "cache" / "e2e_real"
SERVED = WORK / "served"
DOWNLOADS = WORK / "downloads"
GAMES = WORK / "games"
CACHE = WORK / "cache"

# appid -> 测试包规格（尽量还原 README 里描述的真实归档结构）
# top=None 表示压缩包根就是多个顶层目录（如 Mind Zero 的 CDImage/ + jp/）
SPECS = {
    "322630": {
        "filename": "MindZero_CHT_patch_v1.0.0.7z", "fmt": "7z", "top": None,
        "files": {"CDImage/system.txt": "mind zero cdimage", "jp/dialogue.txt": "mind zero jp"},
    },
    "261110": {
        "filename": "KillerIsDead_CHS_CHT_v1.5.2.7z", "fmt": "7z", "top": "KID_v1.5.2",
        "files": {"KidGame/main.exe": "kid game", "SwitchLanguage.bat": "switch"},
    },
    "626600": {
        "filename": "LostDimension_ZH_v1.0.zip", "fmt": "zip", "top": "LostDimension_ZH_v1.0",
        "files": {"LostDimension_ZH_v1.0/安装.bat": "install", "LostDimension_ZH_v1.0/readme.txt": "rd"},
    },
    "1177380": {
        "filename": "Memoirs-of-a-Battle-Brothel-CN-lang-pack-main.zip", "fmt": "zip",
        "top": "Memoirs-of-a-Battle-Brothel-CN-lang-pack-main",
        "files": {"www/index.html": "mobb", "www/js/plugins.js": "mobb js", "www/fonts/gamefont.css": "css"},
    },
    "1414250": {
        "filename": "CORPSE-FACTORY-CN-patch-v1.0.0.7z", "fmt": "7z", "top": "CORPSE FACTORY CN",
        "files": {"data/zh.json": "cf", "readme.txt": "cf readme"},
    },
}


def build_tree(base: Path, top, files: dict[str, str]) -> None:
    for rel, content in files.items():
        arc = os.path.join(top, rel) if top else rel
        p = base / arc
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def build_archives() -> None:
    import py7zr
    SERVED.mkdir(parents=True, exist_ok=True)
    for appid, spec in SPECS.items():
        out = SERVED / spec["filename"]
        if spec["fmt"] == "zip":
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                for rel, content in spec["files"].items():
                    arc = os.path.join(spec["top"], rel) if spec["top"] else rel
                    z.writestr(arc, content)
        else:
            src = WORK / f"_src_{appid}"
            if src.exists():
                shutil.rmtree(src)
            build_tree(src, spec["top"], spec["files"])
            with py7zr.SevenZipFile(out, "w") as z:
                for fp in sorted(src.rglob("*")):
                    if fp.is_file():
                        arc = str(fp.relative_to(src)).replace(os.sep, "/")
                        z.write(str(fp), arcname=arc)
            shutil.rmtree(src)


def start_server() -> int:
    import functools
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SERVED))
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return port


def expected_files(spec: dict) -> list[str]:
    # stripRoot=true 时单顶层目录会被剥离；多顶层/无顶层则原样落盘
    if spec["top"] is not None:
        return [rel for rel in spec["files"]]
    return [rel for rel in spec["files"]]


PASS = 0
FAIL = 0


def check(cond: bool, label: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label}")


def main() -> int:
    for d in (WORK, SERVED, DOWNLOADS, GAMES, CACHE):
        d.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(DOWNLOADS, ignore_errors=True)
    shutil.rmtree(GAMES, ignore_errors=True)
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    GAMES.mkdir(parents=True, exist_ok=True)

    build_archives()
    port = start_server()
    print(f"本地测试服务器: http://127.0.0.1:{port}/")

    store = ConfigStore(ROOT / "config")
    report = store.reload()
    if report.errors:
        print("配置加载错误：")
        for path, err in report.errors:
            print(f"  {path.name}: {err}")
        return 2

    print(f"已加载 {len(report.games)} 份配置\n")
    by_appid = {g.appid: g for g in report.games}

    for appid, spec in SPECS.items():
        game = by_appid.get(appid)
        if not game:
            check(False, f"{appid} 配置缺失")
            continue
        patch = game.patches[0]
        print(f"==== {appid} | {game.name} | 补丁 {patch.name} ====")
        check(patch.type.value == "archive", "类型=archive")
        check(patch.category.value == "language", "分类=language")
        check(patch.strip_root and patch.backup, "stripRoot+backup 开启")

        # 内存里把下载地址换成本地服务器（不改磁盘文件）
        patch.url = f"http://127.0.0.1:{port}/{spec['filename']}"
        patch.sha256 = ""
        patch.localFile = ""

        game_dir = GAMES / appid
        game_dir.mkdir(parents=True, exist_ok=True)
        # 预置一个会被覆盖的文件，用于验证备份
        seed_rel = expected_files(spec)[0]
        seed_path = game_dir / seed_rel
        seed_path.parent.mkdir(parents=True, exist_ok=True)
        seed_path.write_text("SEED-ORIGINAL", encoding="utf-8")

        dl_dir = DOWNLOADS / appid / patch.id
        try:
            res = download(patch.url, dl_dir, sha256="", force=True, log_cb=lambda _m: None)
        except Exception as exc:  # noqa: BLE001
            check(False, f"下载失败: {exc}")
            continue
        check(res.path.exists(), f"已下载到 {res.path.relative_to(ROOT)}")
        check(dl_dir == res.path.parent, "归档目录 = downloads/<APPID>/<patch_id>")

        try:
            result = install_archive(patch, game_dir, res.path, CACHE, log_cb=lambda _m: None)
        except Exception as exc:  # noqa: BLE001
            check(False, f"安装失败: {exc}")
            continue
        check(result.files_written >= 1, f"写入 {result.files_written} 个文件")

        landed = expected_files(spec)
        for rel in landed:
            check((game_dir / rel).exists(), f"落地: {rel}")
        check(result.files_backed_up >= 1, f"已备份 {result.files_backed_up} 个被覆盖文件")
        if result.backup_dir:
            bkp_seed = result.backup_dir / seed_rel
            check(bkp_seed.exists(), f"备份含被覆盖文件: {seed_rel}")

            # 验证回滚
            seed_path.write_text("SEED-MODIFIED-BY-PATCH", encoding="utf-8")
            n = restore_backup(result.backup_dir, log_cb=lambda _m: None)
            check(n >= 1 and seed_path.read_text(encoding="utf-8") == "SEED-ORIGINAL",
                  "回滚恢复原始文件")
        print()

    print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
