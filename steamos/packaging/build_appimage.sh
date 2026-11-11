#!/usr/bin/env bash
# 把 SteamPatchLibrary 编译产物打成单文件 AppImage。
#
# 「安装时自动编译」：默认会先检查 dist/SteamPatchLibrary/SteamPatchLibrary 是否存在，
# 没有就自动调用 build_linux.sh 完成 venv + 依赖安装 + PyInstaller 编译，再打包。
#
# 用法：
#   bash steamos/packaging/build_appimage.sh              # 缺 ELF 时自动编译，再打 AppImage
#   bash steamos/packaging/build_appimage.sh --rebuild   # 强制重新编译再打包
#   bash steamos/packaging/build_appimage.sh --no-build  # 已有 ELF，只打包
#   APPIMAGETOOL=/path/to/appimagetool ...               # 复用本地 appimagetool
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST="$HERE/dist"
SOURCE="$DIST/SteamPatchLibrary"
APPDIR="$DIST/AppDir"
# 产物名带平台与版本（版本号唯一来源是仓库根 version.env）
. "$HERE/packaging/version.sh"
if ! VERSION="$(sp_version)"; then
    echo "读不到版本号：$HERE/../version.env（需要一行 APP_VERSION=x.y.z）" >&2
    exit 1
fi
OUT="$DIST/SteamPatchLibrary-linux-x64-v$VERSION.AppImage"
TOOL="${APPIMAGETOOL:-$HERE/packaging/appimagetool-x86_64.AppImage}"
TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
TOOL_URL_FALLBACK="https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage"
# 静态 runtime：默认 runtime 动态链接 libfuse2，而 SteamOS 默认没有这个库，
# 打出来的 AppImage 在 Deck 上会直接报错、只能 --appimage-extract 手工解包。
# 换成 type2-runtime 的静态版后，目标机无需装 libfuse2 就能双击运行。
RUNTIME="${APPIMAGE_RUNTIME:-$HERE/packaging/runtime-x86_64}"
RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64"

MODE="auto"
for arg in "$@"; do
    case "$arg" in
        --rebuild) MODE="rebuild" ;;
        --no-build) MODE="nobuild" ;;
        -h|--help)
            grep '^#' "$0" | sed 's/^# \{0,1\}//'
            exit 0 ;;
        *) echo "未知参数：$arg（可用 --rebuild / --no-build / --help）" >&2; exit 2 ;;
    esac
done

if [ "$(uname -s)" != "Linux" ]; then
    echo "AppImage 必须在 Linux / SteamOS 上构建（PyInstaller 不支持跨平台编译）。" >&2
    echo "请在 Steam Deck 桌面模式或 Linux x86_64 机器上执行本脚本，" >&2
    echo "或用 GitHub Actions 的 Build SteamOS workflow 产出 AppImage。" >&2
    exit 1
fi

# ---------------------------------------------------------------- 自动编译 ELF
if [ "$MODE" = "rebuild" ] || { [ "$MODE" = "auto" ] && [ ! -x "$SOURCE/SteamPatchLibrary" ]; }; then
    echo "==> 未找到可用的 Linux ELF，开始自动编译（venv → 依赖 → PyInstaller）"
    bash "$HERE/build_linux.sh" --package
elif [ ! -x "$SOURCE/SteamPatchLibrary" ]; then
    echo "缺少 $SOURCE/SteamPatchLibrary；请先运行 bash steamos/build_linux.sh --package" >&2
    exit 1
else
    echo "==> 复用已编译的 ELF：$SOURCE/SteamPatchLibrary"
fi

# ------------------------------------------------------------- appimagetool
if [ ! -x "$TOOL" ]; then
    echo "==> 下载 appimagetool（仅首次）"
    if ! curl -fL --retry 3 --connect-timeout 20 -o "$TOOL" "$TOOL_URL"; then
        echo "==> 主地址失败，改用 AppImageKit 备用地址"
        curl -fL --retry 3 --connect-timeout 20 -o "$TOOL" "$TOOL_URL_FALLBACK"
    fi
    chmod +x "$TOOL"
fi

# ---------------------------------------------------------------- 静态 runtime
_magic() {  # 读 AppImage 的 magic（偏移 8 起的 3 字节，应为 41 49 02）
    od -An -j8 -N3 -tx1 "$1" 2>/dev/null | tr -d ' \n'
}

if [ ! -f "$RUNTIME" ]; then
    echo "==> 下载静态 runtime（让 AppImage 不依赖 libfuse2）"
    curl -fL --retry 3 --connect-timeout 20 -o "$RUNTIME.part" "$RUNTIME_URL"
    mv "$RUNTIME.part" "$RUNTIME"
fi
if [ "$(_magic "$RUNTIME")" != "414902" ]; then
    echo "runtime 文件不是合法的 AppImage type 2 runtime：$RUNTIME" >&2
    exit 1
fi
# 没有 /dev/fuse（CI 容器、部分 SteamOS 环境）时让 AppImage 自解压运行
TOOL_ARGS=()
if [ ! -e /dev/fuse ] || [ "${APPIMAGE_EXTRACT_AND_RUN:-0}" = "1" ]; then
    TOOL_ARGS+=(--appimage-extract-and-run)
fi

# ------------------------------------------------------------------ 组装 AppDir
echo "==> 组装 AppDir"
rm -rf "$APPDIR"
# 注意：先 cp 再 mkdir usr/bin。若先建 usr/bin，`cp -a src/. usr/` 遇到同名目录
# 会复制成 usr/bin/bin（GNU cp 行为），把随包 7-Zip 埋进多余一层。
mkdir -p "$APPDIR/usr/share/steampatchlibrary"
cp -a "$SOURCE/." "$APPDIR/usr/"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/steampatchlibrary/assets"

# 配置与图标作为「只读种子」放到 usr/share，首次运行时由 AppRun + app_root() 复制到
# $XDG_DATA_HOME/SteamPatchLibrary（squashfs 挂载点不可写，不能直接当程序数据目录）
if [ -d "$APPDIR/usr/config" ]; then
    rm -rf "$APPDIR/usr/share/steampatchlibrary/config"
    mv "$APPDIR/usr/config" "$APPDIR/usr/share/steampatchlibrary/config"
fi
if [ -d "$APPDIR/usr/assets" ]; then
    cp -a "$APPDIR/usr/assets/." "$APPDIR/usr/share/steampatchlibrary/assets/"
fi
if [ -d "$SOURCE/bin" ]; then
    cp -a "$SOURCE/bin/." "$APPDIR/usr/bin/"
fi

cp "$SOURCE/assets/icon.png" "$APPDIR/steampatchlibrary.png"
ln -sfn steampatchlibrary.png "$APPDIR/.DirIcon"
# 不要给 Path= 塞相对路径（原先是 Path=usr，不符 Desktop Entry 规范）；该字段可省。
# 真正生效的启动器由 install_appimage.sh 生成，那里用的是绝对路径。
sed -e "s|@APP@|SteamPatchLibrary|" \
    -e "s|@ICON@|steampatchlibrary|" \
    "$HERE/packaging/SteamPatchLibrary.desktop" > "$APPDIR/SteamPatchLibrary.desktop"
cp "$HERE/packaging/AppRun" "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun" "$APPDIR/usr/SteamPatchLibrary"

# 简单自检：AppImage 内容不能缺关键件
for required in AppRun SteamPatchLibrary.desktop usr/SteamPatchLibrary \
                usr/share/steampatchlibrary/config usr/share/steampatchlibrary/assets/icon.png; do
    if [ ! -e "$APPDIR/$required" ]; then
        echo "AppDir 缺少：$required" >&2
        exit 1
    fi
done

# -------------------------------------------------------------------- 打包
echo "==> 生成 AppImage（静态 runtime，目标机不需要 libfuse2）"
rm -f "$OUT"
rc=0
ARCH=x86_64 "$TOOL" ${TOOL_ARGS[@]+"${TOOL_ARGS[@]}"} \
    --runtime-file "$RUNTIME" "$APPDIR" "$OUT" || rc=$?

# 兜底：appimagetool 版本不认 --runtime-file，或它自己跑不起来（无 FUSE 且
# 自解压失败）时手工拼接——AppImage type 2 就是 runtime ELF + squashfs 镜像，
# magic 由 runtime 自带，拼完即合法。
if [ "$rc" -ne 0 ] || [ ! -f "$OUT" ]; then
    if command -v mksquashfs >/dev/null 2>&1; then
        echo "==> appimagetool 返回 $rc，改用 mksquashfs 手工拼接"
        rm -f "$OUT" "$DIST/.appdir.squashfs"
        mksquashfs "$APPDIR" "$DIST/.appdir.squashfs" \
            -root-owned -noappend -comp zstd -b 131072 -no-progress >/dev/null
        cat "$RUNTIME" "$DIST/.appdir.squashfs" > "$OUT"
        rm -f "$DIST/.appdir.squashfs"
    else
        echo "appimagetool 未产出 $OUT，且系统没有 mksquashfs 可兜底" >&2
        exit 1
    fi
fi
chmod +x "$OUT"

if [ "$(_magic "$OUT")" != "414902" ]; then
    echo "产物缺少 AppImage magic：$OUT" >&2
    exit 1
fi
echo "==> 完成：$OUT"
echo "    大小：$(du -h "$OUT" | cut -f1)"
echo "    直接运行即可（AppImage 本身已是可执行 ELF）；"
echo "    用户数据目录：${XDG_DATA_HOME:-$HOME/.local/share}/SteamPatchLibrary"
