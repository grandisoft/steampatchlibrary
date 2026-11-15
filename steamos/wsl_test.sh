#!/usr/bin/env bash
# 在 WSL Ubuntu 里一键验证 SteamOS 版：同步源码 -> 装依赖 -> 静态自检 ->
# 平台判定专项检查 -> PyInstaller 出 ELF/tar.gz（可选 AppImage）-> 离屏冒烟。
#
# 用法（在 Ubuntu 终端里，不是在 Windows 这边）：
#   bash /mnt/h/AI/SteamPatchHelper/steamos/wsl_test.sh
#   bash /mnt/h/AI/SteamPatchHelper/steamos/wsl_test.sh --appimage
#   bash /mnt/h/AI/SteamPatchHelper/steamos/wsl_test.sh --gui       # WSLg 真窗口
#
# 为什么复制到 $HOME：/mnt/<盘符> 是 drvfs，PyInstaller 在上面极慢，且 ELF 的
# 可执行位会丢。工作目录放 WSL 原生 ext4，产物最后再拷回 Windows 的 dist/。
# 需要联网：pip 依赖、可选 AppImage 的 appimagetool / runtime。
# 代理不通时先 export HTTPS_PROXY=http://<Windows主机IP>:61080 再跑。
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="${WSL_WORK:-$HOME/steampatch-wsl}"
VENV="$WORK/.venv"
PY="${PYTHON:-python3}"
WANT_APPIMAGE=0
GUI=0
for arg in "$@"; do
    case "$arg" in
        --appimage) WANT_APPIMAGE=1 ;;
        --gui)      GUI=1 ;;
        -h|--help)  grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数：$arg" >&2; exit 2 ;;
    esac
done

if [ "$(uname -s)" != "Linux" ]; then
    echo "这个脚本要在 WSL 的 Ubuntu 里跑，不是在 Windows 这边。" >&2
    exit 1
fi
if ! grep -qiE 'microsoft|wsl' /proc/version 2>/dev/null; then
    echo "提示：看起来不是 WSL，不过只要是 Linux x86_64 也能继续。" >&2
fi
if [ ! -f "$SRC/version.env" ] || [ ! -d "$SRC/steamos" ]; then
    echo "找不到项目：$SRC（version.env / steamos/ 缺失）" >&2
    exit 1
fi

echo "==> [1/7] 系统依赖（同 .gitlab-ci.yml 的 Linux runner 配方）"
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends \
    python3 python3-venv python3-dev python3-pip curl \
    libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 \
    libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0 \
    libxcb-xinerama0 libxcb-xkb1 libdbus-1-3 libfontconfig1 \
    libxrender1 libxext6 libxi6 libxrandr2 libxcursor1 \
    libfuse2 p7zip-full squashfs-tools

echo "==> [2/7] 同步源码到 $WORK（ext4，排除缓存与产物）"
mkdir -p "$WORK"
tar -C "$SRC" \
        --exclude='__pycache__' --exclude='*.pyc' --exclude='.venv' \
        --exclude='dist' --exclude='build_cache' --exclude='cache' \
        --exclude='downloads' --exclude='*.AppImage' \
        -cf - src steamos config assets tools .github \
        version.env requirements.txt main.py build.py README.md \
    | tar -C "$WORK" -xf -
# 上次构建的产物不带过来，免得这次没打 AppImage 却把旧的拷回 Windows
rm -rf "$WORK/steamos/dist"

echo "==> [3/7] 虚拟环境与 Python 依赖（首次约 100 MB）"
if [ ! -x "$VENV/bin/python" ]; then
    "$PY" -m venv "$VENV"
fi
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r "$WORK/steamos/requirements.txt"

cd "$WORK"

echo "==> [4/7] 静态自检"
if [ ! -d "$WORK/.git" ]; then
    echo "    注意：同步目录没有 .git，自检里「Windows 主程序未改动」会是空转"
    echo "          （git diff 返回空被当成 OK）；那一项以有 .git 的 CI 结果为准。"
fi
if ! "$VENV/bin/python" tools/verify_steamos.py > "$WORK/verify_steamos.log" 2>&1; then
    tail -40 "$WORK/verify_steamos.log" >&2
    echo "静态自检失败，完整日志：$WORK/verify_steamos.log" >&2
    exit 1
fi
tail -12 "$WORK/verify_steamos.log"

echo "==> [5/7] 更新器平台判定专项（本次改动）"
"$VENV/bin/python" - <<'PY'
import sys
sys.path.insert(0, ".")
from src import updater
from steamos import platform_shim

WIN = "SteamPatchLibrary-windows-x64-v9.9.9.7z"
LIN = "SteamPatchLibrary-linux-x64-v9.9.9.7z"
def rel(names, platform):
    return updater.parse_release({
        "tag_name": "v9.9.9",
        "assets": [{"name": n, "browser_download_url": "http://x/" + n} for n in names],
    }, platform=platform)

assert updater.current_platform() == "linux", updater.current_platform()
assert rel([LIN, WIN], "linux").asset_name == LIN, "Linux 端挑错了资产"
assert rel([WIN, LIN], "windows").asset_name == WIN, "Windows 端挑错了资产"
assert rel([WIN], "linux") is None, "Linux 端不该挑 Windows 包"
assert rel(["SteamPatchLibrary.exe"], "linux") is None, "Linux 端不该挑裸 exe"
ok, reason = platform_shim._can_self_update()
assert ok is False and "build-steamos.yml" in reason, reason
print("平台判定：linux 端挑 linux 包、排除 win 包/裸 exe、自更新禁用 -> 全部通过")
print("平台标签：", updater.platform_label())
PY

echo "==> [6/7] 编译 ELF + tar.gz${WANT_APPIMAGE:+ + AppImage}"
args=(--package)
if [ "$WANT_APPIMAGE" -eq 1 ]; then args+=(--appimage); fi
"$VENV/bin/python" steamos/build_steamos.py "${args[@]}"

ELF="$WORK/steamos/dist/SteamPatchLibrary/SteamPatchLibrary"
test -x "$ELF" || { echo "ELF 没有可执行位：$ELF" >&2; exit 1; }
echo "ELF：$ELF（$(stat -c %s "$ELF") 字节）"

echo "==> [7/7] 离屏冒烟启动 25 秒"
if [ "$GUI" -eq 1 ]; then
    echo "WSLg 窗口模式：请自行关闭窗口结束测试（DISPLAY=$DISPLAY）"
    "$ELF" &
    wait $! || true
else
    set +e
    QT_QPA_PLATFORM=offscreen timeout 25 "$ELF"
    rc=$?
    set -e
    if [ "$rc" -ne 124 ]; then
        echo "启动异常退出（退出码 $rc）；只有 124（被 timeout 终止）才算正常驻留" >&2
        exit 1
    fi
    echo "已正常驻留 25 秒"
fi

echo "==> 把产物拷回 Windows 的 dist/"
OUT="$SRC/dist"
mkdir -p "$OUT"
copied=0
for f in "$WORK"/steamos/dist/*.tar.gz "$WORK"/steamos/dist/*.AppImage; do
    [ -f "$f" ] || continue
    cp -f "$f" "$OUT/"
    echo "  $(basename "$f")"
    copied=$((copied + 1))
done
echo "共 $copied 个产物 -> $OUT"
echo "注意：从 WSL 拷回 drvfs 会丢可执行位，拿到 Deck 上先 chmod +x *.AppImage。"
echo "全部完成。"
