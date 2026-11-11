#!/usr/bin/env bash
# SteamPatchLibrary · SteamOS / Linux 一键「安装即自动编译」脚本
#
# 在 Steam Deck 桌面模式或任意 Linux x86_64 机器上执行这一条命令即可：
#   bash steamos/install_appimage.sh
#
# 它会自动完成：Python 依赖安装 → PyInstaller 编译出 Linux ELF →
# 打成单文件 AppImage → 安装到 ~/Applications 并写入桌面启动器。
# 不需要预先编译、不需要 root、不会改动仓库根的 Windows 版源码。
#
# 用法：
#   bash steamos/install_appimage.sh                 # 自动编译 + 打包 + 安装
#   bash steamos/install_appimage.sh --rebuild     # 强制重新编译
#   bash steamos/install_appimage.sh --no-build    # 已有 ELF，只打包 + 安装
#   bash steamos/install_appimage.sh --no-install  # 只编译打包，不写启动器
#   STEAMPATCH_INSTALL_DIR=~/Games bash steamos/install_appimage.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DIST="$HERE/dist"
# 产物名带平台与版本，版本号唯一来源是仓库根 version.env
. "$HERE/packaging/version.sh"
if ! VERSION="$(sp_version)"; then
    echo "读不到版本号：$HERE/../version.env（需要一行 APP_VERSION=x.y.z）" >&2
    exit 1
fi
OUT="$DIST/SteamPatchLibrary-linux-x64-v$VERSION.AppImage"
PKG="$DIST/SteamPatchLibrary-linux-x64-v$VERSION.tar.gz"
ELF="$DIST/SteamPatchLibrary/SteamPatchLibrary"
INSTALL_DIR="${STEAMPATCH_INSTALL_DIR:-$HOME/Applications}"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/SteamPatchLibrary"

BUILD_ARGS=()
DO_INSTALL=1
for arg in "$@"; do
    case "$arg" in
        --no-install) DO_INSTALL=0 ;;
        *) BUILD_ARGS+=("$arg") ;;
    esac
done

echo "=========================================================="
echo " SteamPatchLibrary · AppImage 安装（自动编译 Linux 可执行程序）"
echo "=========================================================="
echo " 源码目录：$HERE"
echo " 输出目录：$DIST"
echo

if [ "$(uname -s)" != "Linux" ]; then
    echo "本脚本只能在 Linux / SteamOS 上运行。" >&2
    echo "当前开发机是 Windows，PyInstaller 不支持跨平台编译；" >&2
    echo "请用 Steam Deck 桌面模式、Linux 机器，或 GitHub Actions 的 Build SteamOS workflow。" >&2
    exit 1
fi

# ---------------------------------------------------------------- 自动编译 + 打包
# build_appimage.sh 内部会在缺 ELF 时自动调用 build_linux.sh（venv + 依赖 + PyInstaller）
# 空数组在 bash < 4.4 下配 set -u 会报 unbound variable，用 + 展开兜一层
bash "$HERE/packaging/build_appimage.sh" ${BUILD_ARGS[@]+"${BUILD_ARGS[@]}"}

echo
echo "==> 构建产物"
# 注意：不能写成 `[ -x X ] && echo`，set -e 下条件为假会让整个脚本退出
if [ -x "$ELF" ]; then echo "  Linux 可执行程序 (ELF)：$ELF"; fi
if [ -f "$OUT" ]; then echo "  单文件 AppImage：        $OUT"; fi
if [ -f "$PKG" ]; then
    echo "  目录版发布包：           $PKG"
fi

# ---------------------------------------------------------------------- 安装
if [ "$DO_INSTALL" -eq 1 ]; then
    echo
    echo "==> 安装到 $INSTALL_DIR"
    mkdir -p "$INSTALL_DIR" "$DESKTOP_DIR" "$ICON_DIR"
    TARGET="$INSTALL_DIR/SteamPatchLibrary.AppImage"
    cp -f "$OUT" "$TARGET"
    chmod +x "$TARGET"

    # 图标：优先用打包时生成的，退回仓库自带图标
    if [ -f "$DIST/AppDir/steampatchlibrary.png" ]; then
        cp -f "$DIST/AppDir/steampatchlibrary.png" "$ICON_DIR/steampatchlibrary.png"
    elif [ -f "$HERE/assets/icon.png" ]; then
        cp -f "$HERE/assets/icon.png" "$ICON_DIR/steampatchlibrary.png"
    fi

    cat > "$DESKTOP_DIR/SteamPatchLibrary.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=SteamPatchLibrary
GenericName=Steam 补丁库
Comment=按 APPID 下载、解压、备份并安装 Steam 游戏补丁（AppImage / SteamOS 版）
Exec=$TARGET
Icon=steampatchlibrary
Path=$INSTALL_DIR
Terminal=false
Categories=Game;Utility;
StartupNotify=true
EOF
    chmod +x "$DESKTOP_DIR/SteamPatchLibrary.desktop"
    echo "  启动器：$DESKTOP_DIR/SteamPatchLibrary.desktop"
    echo "  图标：  $ICON_DIR/steampatchlibrary.png"
fi

echo
echo "=========================================================="
echo " 完成"
echo "=========================================================="
echo " 直接运行：$OUT"
echo " 用户数据：$DATA_DIR（config / downloads / cache / backups 都在这里，可写）"
echo
echo " Steam Deck 游戏模式：在桌面模式把 AppImage 作为「非 Steam 游戏」加入 Steam；"
echo " AppImage 已内置静态 runtime，SteamOS 无需装 libfuse2 即可双击运行。"
echo " 只有在完全没有 /dev/fuse 的环境才需要：$OUT --appimage-extract-and-run"
echo " 重装配置库：删除 $DATA_DIR/config 后再次启动，会从 AppImage 内重新播种。"
echo
echo " 只想要原生 ELF（不打 AppImage）：bash steamos/build_linux.sh --package"
