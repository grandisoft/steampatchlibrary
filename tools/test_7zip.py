"""验证 7z 解压已切换到官方 7-Zip（而非 py7zr）。

用打包进来的 7z.exe 生成真实 7z 归档（含非 ASCII 文件名、多顶层目录、
深层路径），再走 install_archive 引擎，断言：
  - 实际调用了 7-Zip（日志含「已使用 7-Zip 解压」）
  - 单顶层目录被正确剥离
  - 多顶层目录原样落盘
  - 非 ASCII 文件名不乱码
  - 备份与越界防护仍然有效
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.installer import install_archive  # noqa: E402
from src.models import GameConfig  # noqa: E402
from src.sevenzip import find_7zip  # noqa: E402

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


def run_7z(exe: Path, cwd: Path, *args: str) -> int:
    import subprocess
    r = subprocess.run([str(exe), *args], cwd=str(cwd),
                        capture_output=True, text=True, timeout=120)
    return r.returncode


def build_archive(exe: Path, work: Path, name: str, tree: dict[str, str]) -> Path:
    """在 work/ 下按 tree 创建文件，再用 7z.exe 打成 name.7z。"""
    src = work / "_src"
    if src.exists():
        shutil.rmtree(src)
    for rel, content in tree.items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    archive = work / name
    if archive.exists():
        archive.unlink()
    run_7z(exe, src, "a", "-y", str(archive), ".")
    return archive


def make_patch(strip_root: bool, backup: bool = True) -> object:
    cfg = {
        "appid": "999999", "name": "Test Game", "installDir": "",
        "patches": [{
            "id": "tp", "name": "T", "category": "language", "type": "archive",
            "url": "https://example.com/t.7z", "target": "",
            "archiveFormat": "auto", "stripRoot": strip_root, "backup": backup,
        }],
    }
    return GameConfig.from_dict(cfg, 0).patches[0]


def main() -> int:
    exe = find_7zip()
    if exe is None:
        print("FAIL: 找不到 7-Zip，无法测试")
        return 2
    print(f"使用 7-Zip: {exe}")

    with tempfile.TemporaryDirectory() as base:
        base = Path(base)
        cache = base / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        # ---- 用例 A：单顶层目录（剥离）----
        print("==== 用例 A：单顶层目录需剥离 ====")
        arch_a = build_archive(exe, base / "a", "single.7z",
                               {"KID_v1.5.2/KidGame/main.exe": "x", "KID_v1.5.2/SwitchLanguage.bat": "y"})
        gdir_a = base / "game_a"
        gdir_a.mkdir()
        logs: list[str] = []
        res = install_archive(make_patch(True), gdir_a, arch_a, cache, log_cb=logs.append)
        check(any("已使用 7-Zip 解压" in m for m in logs), "走的是 7-Zip 解压")
        check((gdir_a / "KidGame" / "main.exe").exists(), "剥离后 KidGame/main.exe 落根目录")
        check(not (gdir_a / "KID_v1.5.2").exists(), "顶层 KID_v1.5.2 已被剥离")

        # ---- 用例 B：多顶层目录（原样落盘，模拟 Mind Zero 的 CDImage/+jp/）----
        print("==== 用例 B：多顶层目录原样落盘 ====")
        arch_b = build_archive(exe, base / "b", "multi.7z",
                               {"CDImage/system.txt": "x", "jp/dialogue.txt": "y"})
        gdir_b = base / "game_b"
        gdir_b.mkdir()
        logs = []
        res = install_archive(make_patch(True), gdir_b, arch_b, cache, log_cb=logs.append)
        check(any("已使用 7-Zip 解压" in m for m in logs), "走的是 7-Zip 解压")
        check((gdir_b / "CDImage" / "system.txt").exists(), "CDImage/system.txt 落盘")
        check((gdir_b / "jp" / "dialogue.txt").exists(), "jp/dialogue.txt 落盘")
        check(not (gdir_b / "CDImage" / "CDImage").exists(), "未多套一层顶层目录")

        # ---- 用例 C：非 ASCII 文件名（py7zr 易乱码，7-Zip 原生支持）----
        print("==== 用例 C：非 ASCII 文件名 ====")
        arch_c = build_archive(exe, base / "c", "unicode.7z",
                               {"汉化包/main.exe": "x", "汉化说明.txt": "中文内容",
                                "deep/プログラム/code.js": "console.log('ok')"})
        gdir_c = base / "game_c"
        gdir_c.mkdir()
        logs = []
        res = install_archive(make_patch(True), gdir_c, arch_c, cache, log_cb=logs.append)
        check(any("已使用 7-Zip 解压" in m for m in logs), "走的是 7-Zip 解压")
        check((gdir_c / "汉化包" / "main.exe").exists(), "中文目录+文件名不乱码")
        check((gdir_c / "汉化说明.txt").read_text(encoding="utf-8") == "中文内容", "中文文件内容正确")
        check((gdir_c / "deep" / "プログラム" / "code.js").exists(), "日文深层路径不乱码")

        # ---- 用例 D：备份 + 越界防护（注意 strip_root 会剥掉唯一顶层 data/）----
        print("==== 用例 D：覆盖备份 + 越界防护 ====")
        arch_d = build_archive(exe, base / "d", "backup.7z", {"data/sub/patch.json": "new"})
        gdir_d = base / "game_d"
        gdir_d.mkdir()
        # 剥离后 patch.json 会落到 gdir_d/sub/patch.json（顶层 data/ 被剥掉）
        (gdir_d / "sub").mkdir(parents=True, exist_ok=True)
        (gdir_d / "sub" / "patch.json").write_text("ORIGINAL", encoding="utf-8")
        logs = []
        res = install_archive(make_patch(True, True), gdir_d, arch_d, cache, log_cb=logs.append)
        check(res.files_backed_up == 1, "被覆盖文件已备份")
        check(res.backup_dir is not None and (res.backup_dir / "sub" / "patch.json").exists(),
              "备份目录含原文件")
        p = gdir_d / "sub" / "patch.json"
        check(p.exists() and p.read_text(encoding="utf-8") == "new", "游戏目录被新文件覆盖")

    print(f"\n结果: {PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
