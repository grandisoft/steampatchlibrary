"""构建 Windows x64 可执行文件。

默认产出单文件 dist/SteamPatchLibrary.exe；加 --onedir 可改为目录形式（启动更快）。
Windows 主程序按用户约定**不带平台与版本号**（它就是程序本体名，自更新与快捷方式都依赖它）；
带平台与版本的是 7z 完整包与 Linux 产物。config/ 是外部目录，会一并复制到输出位置。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

import sign
from src.version import read_version

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
ASSETS = ROOT / "assets"
CONFIG = ROOT / "config"
NAME = "SteamPatchLibrary"
VERSION_FILE = "version.env"


def build(onedir: bool) -> Path:
    os.environ.pop("PYTHONPATH", None)  # 避免宿主注入的 sitecustomize 干扰打包

    icon = ASSETS / "icon.ico"
    if not icon.exists():
        subprocess.check_call([sys.executable, str(ROOT / "tools" / "make_icon.py")])

    if not (ROOT / VERSION_FILE).is_file():
        raise SystemExit(f"缺少版本号配置文件 {ROOT / VERSION_FILE}（一行 APP_VERSION=x.y.z）")
    print(f"版本号：{read_version()}（来自 {VERSION_FILE}）", flush=True)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--windowed",
        "--name", NAME,
        "--icon", str(icon),
        "--add-data", f"{ASSETS}{os.pathsep}assets",
        "--add-data", f"{ASSETS / 'bin'}{os.pathsep}bin",
        # 版本号唯一来源，打进包根目录（src/version.py 从 _MEIPASS 读）
        "--add-data", f"{ROOT / VERSION_FILE}{os.pathsep}.",
        "--collect-submodules", "py7zr",
        "--collect-data", "certifi",
        "--hidden-import", "socks",
        "--distpath", str(DIST),
        "--workpath", str(ROOT / "build_cache"),
        "--specpath", str(ROOT),
    ]
    cmd.append("--onedir" if onedir else "--onefile")
    cmd.append(str(ROOT / "main.py"))

    print("构建命令：", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=str(ROOT))

    exe = DIST / (NAME if onedir else "") / f"{NAME}.exe"
    if not exe.exists():
        raise SystemExit(f"构建结束但没有找到 {exe}")

    # 配置文件始终放在 exe 同级，属于用户可维护的外部数据
    target_config = exe.parent / "config"
    target_config.mkdir(parents=True, exist_ok=True)
    for source in sorted(CONFIG.glob("*.json")):
        dest = target_config / source.name
        if not dest.exists():
            shutil.copy2(source, dest)
    (exe.parent / "cache").mkdir(exist_ok=True)
    (exe.parent / "downloads").mkdir(exist_ok=True)

    # 代码签名（开发者 Grandisoft）：自签名证书开发用，真实证书走 SIGN_PFX / SIGN_PFX_PASS
    timestamp = os.environ.get("SIGN_TIMESTAMP", "").lower() in ("1", "true", "yes")
    sign.sign_exe(exe, timestamp=timestamp)

    print(f"\n完成：{exe}")
    print(f"大小：{exe.stat().st_size / 1048576:.1f} MB")
    print(f"配置目录：{target_config}")
    return exe


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="构建 SteamPatchLibrary (Windows x64)")
    parser.add_argument("--onedir", action="store_true", help="构建为目录形式而非单文件")
    args = parser.parse_args()
    build(args.onedir)
