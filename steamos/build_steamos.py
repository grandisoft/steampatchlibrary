"""在 Linux / SteamOS 上构建 SteamPatchLibrary（ELF）。

与根目录的 ``build.py``（Windows exe）完全独立：

  * 入口是 ``steamos/main.py``，业务代码通过 ``--paths`` 指向仓库根 ``src/``；
  * 产出不带后缀的 ELF ``SteamPatchLibrary``，旁边带 ``config/`` 用户数据；
  * 不做 Windows 代码签名，附带 .desktop 启动器与 install-desktop.sh；
  * 可选把系统里的 7zzs / 7z 静态版带进 bin/，Deck 上没装 p7zip 也能解压 RAR；
  * ``--appimage`` 会在编译完成后自动组装 AppDir 并打出单文件 AppImage。

PyInstaller 不支持跨平台编译：本脚本必须在 Linux 上运行。
本机是 Windows 时请用 ``build_linux.sh`` 在 Deck / Linux 机器上跑，
或用仓库里的 ``.gitlab-ci.yml`` 流水线产出二进制。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONFIG = ROOT / "config"
ASSETS = ROOT / "assets"
DIST = HERE / "dist"
NAME = "SteamPatchLibrary"
VERSION_FILE = "version.env"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.version import artifact_name  # noqa: E402  —— 产物名统一带平台与版本

INSTALL_DESKTOP = r'''#!/usr/bin/env bash
# 把 SteamPatchLibrary 加进 SteamOS 桌面模式的应用菜单 / 游戏库（非 Steam 游戏）
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$HERE/SteamPatchLibrary"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$DESKTOP_DIR"
TARGET="$DESKTOP_DIR/SteamPatchLibrary.desktop"
chmod +x "$APP"
cat > "$TARGET" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=SteamPatchLibrary
GenericName=Steam 补丁库
Comment=按 APPID 下载、解压、备份并安装 Steam 游戏补丁（SteamOS 版）
Exec="$APP"
Icon=$HERE/assets/icon.png
Path=$HERE
Terminal=false
Categories=Game;Utility;
StartupNotify=true
EOF
chmod +x "$TARGET"
echo "已安装启动器：$TARGET"
echo "在桌面模式的应用菜单里搜索 SteamPatchLibrary；也可把它作为非 Steam 游戏加入 Steam，"
echo "就能在游戏模式里启动（建议在属性里设置 STEAMPATCH_FULLSCREEN=1 或用手柄鼠标操作）。"
'''

LAUNCHER = r'''#!/usr/bin/env bash
# 可选：显式启动（双击 ELF 也可以）
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
exec "$HERE/SteamPatchLibrary" "$@"
'''


def _write_executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | 0o111)


def build(onedir: bool, package: bool, appimage: bool = False) -> Path:
    if os.name == "nt":
        raise SystemExit(
            "SteamOS 版必须在 Linux / SteamOS 上构建：PyInstaller 不支持跨平台编译。\n"
            "请在 Steam Deck 桌面模式或 Linux 机器上执行 steamos/build_linux.sh，\n"
            "或用仓库里的 .gitlab-ci.yml 流水线产出二进制。"
        )

    os.environ.pop("PYTHONPATH", None)  # 避免宿主注入的 sitecustomize 干扰打包
    icon = HERE / "assets" / "icon.png"
    if not icon.exists():
        raise SystemExit(f"缺少图标：{icon}")
    if not (ROOT / VERSION_FILE).is_file():
        raise SystemExit(f"缺少版本号配置文件 {ROOT / VERSION_FILE}")

    DIST.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--windowed",
        "--name", NAME,
        "--icon", str(icon),
        # 业务代码在仓库根，平台胶水与 UI 在 steamos/
        "--paths", str(ROOT),
        "--paths", str(HERE),
        # 只需图标（预览图是仓库文档用的，不进运行时包）
        "--add-data", f"{ASSETS / 'icon.png'}{os.pathsep}assets",
        # 赞助二维码：sponsor.py::_qr_path 按 <_MEIPASS>/assets/sponsor/<name> 找，
        # 不打包进去的话 Linux 版赞助页两个码都是空白（Windows 版打整个 assets 所以没暴露）
        "--add-data", f"{ASSETS / 'sponsor'}{os.pathsep}assets/sponsor",
        # 版本号唯一来源，打进包根目录（src/version.py 从 _MEIPASS 读）
        "--add-data", f"{ROOT / VERSION_FILE}{os.pathsep}.",
        # 共享业务代码 + 平台胶水/UI 全部子模块都收进来，避免漏掉运行时动态导入
        "--collect-submodules", "src",
        "--collect-submodules", "steamos",
        "--collect-submodules", "py7zr",
        "--collect-data", "certifi",
        "--hidden-import", "socks",
        "--distpath", str(DIST),
        "--workpath", str(HERE / "build_cache"),
        "--specpath", str(HERE),
        "--onedir" if onedir else "--onefile",
        str(HERE / "main.py"),
    ]
    print("构建命令：", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=str(ROOT))

    produced = DIST / NAME
    if onedir:
        out_dir = produced
    else:
        # onefile 产出的是同名文件，整理成和 onedir 一样的目录结构
        if not produced.is_file():
            raise SystemExit(f"构建结束但没有找到 {produced}")
        staged = DIST / f"{NAME}.bin"
        produced.replace(staged)
        out_dir = DIST / NAME
        out_dir.mkdir(parents=True, exist_ok=True)
        staged.replace(out_dir / NAME)

    exe = out_dir / NAME
    if not exe.exists():
        raise SystemExit(f"构建结束但没有找到 {exe}")
    exe.chmod(exe.stat().st_mode | 0o111)

    # 用户数据：配置库永远是 exe 同级的外部目录，可直接编辑
    target_config = out_dir / "config"
    target_config.mkdir(parents=True, exist_ok=True)
    for source in sorted(CONFIG.glob("*.json")):
        shutil.copy2(source, target_config / source.name)
    for name in ("cache", "downloads", "backups"):
        (out_dir / name).mkdir(exist_ok=True)

    icon_dir = out_dir / "assets"
    icon_dir.mkdir(exist_ok=True)
    shutil.copy2(icon, icon_dir / "icon.png")

    # 带一份 7-Zip：SteamOS 默认只读且未必装了 p7zip，带上就能直接解压 RAR / 7z
    for name in ("7zzs", "7zz", "7z", "7za"):
        found = shutil.which(name)
        if not found:
            continue
        bin_dir = out_dir / "bin"
        bin_dir.mkdir(exist_ok=True)
        dest = bin_dir / name
        shutil.copy2(found, dest)
        dest.chmod(dest.stat().st_mode | 0o111)
        print(f"已打包 7-Zip：{found} -> {dest}")
        break
    else:
        print("提示：系统里没有 7z/7zzs，运行时会回退到 py7zr；"
              "需要 RAR 补丁请在 SteamOS 上装 p7zip。")

    _write_executable(out_dir / "install-desktop.sh", INSTALL_DESKTOP)
    _write_executable(out_dir / "run.sh", LAUNCHER)

    print(f"\n完成：{exe}")
    print(f"大小：{exe.stat().st_size / 1048576:.1f} MB")
    print(f"配置目录：{target_config}")

    if package:
        # 产物名带平台与版本：SteamPatchLibrary-linux-x64-v1.1.2.tar.gz
        archive = DIST / artifact_name("linux", ".tar.gz")
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(out_dir, arcname=NAME)
        print(f"发布包：{archive}（{archive.stat().st_size / 1048576:.1f} MB）")

    if appimage:
        # ELF 刚编好，直接组装 AppDir 打 AppImage（--no-build 避免重复编译）
        script = HERE / "packaging" / "build_appimage.sh"
        print("\n==> 追加 AppImage 打包")
        subprocess.check_call(["bash", str(script), "--no-build"], cwd=str(ROOT))
    return exe


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="构建 SteamPatchLibrary (SteamOS / Linux x86_64)")
    parser.add_argument("--onefile", action="store_true",
                        help="产出单文件 ELF（默认目录形式，启动更快）")
    parser.add_argument("--package", action="store_true",
                        help="额外打出 SteamPatchLibrary-linux-x64-v<版本>.tar.gz 发布包")
    parser.add_argument("--appimage", action="store_true",
                        help="编译完成后自动打成单文件 AppImage（复用本次产物，不重复编译）")
    args = parser.parse_args()
    build(onedir=not args.onefile, package=args.package, appimage=args.appimage)
