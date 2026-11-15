"""打「源码安装包」：没有 Linux 构建环境时，也能上机测试 SteamOS 版。

PyInstaller 不能跨平台编译，所以这里不打 ELF，而是打一份**可直接运行的源码包**：

    SteamPatchLibrary-linux-x64-v<ver>-src/
        run.sh / install.sh      启动与安装（建 venv、装依赖、写桌面启动器）
        version.env              版本号（src/version.py 读它）
        src/ steamos/ config/    业务代码、平台胶水、补丁库配置
        assets/icon.png          窗口图标
        bin/7zzs                 官方 Linux 静态版 7-Zip（免 root 解 RAR）
        安装说明.txt              给上机测试的人看

注意：`config/` 直接取本机目录（实际配置不进 git 仓库，只随每次 Release 的安装包分发），
打本源码包前请确认本机 `config/` 是最新的一份。

目标机器上 `bash install.sh` 之后，桌面菜单里就有入口；游戏模式按说明添加为非 Steam 游戏。

用法：

    python tools/make_linux_bundle.py                     # 产出 dist/SteamPatchLibrary-linux-x64-v<ver>-src.tar.gz
    python tools/make_linux_bundle.py --with-7zzs 路径    # 换一份 7zzs
    python tools/make_linux_bundle.py --no-7zzs           # 不随包带静态 7-Zip

`--with-7zzs` 不给时，若 `assets/bin-linux/7zzs` 存在就自动带上（该目录不入库）。
"""
from __future__ import annotations

import argparse
import io
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.version import artifact_stem, read_version  # noqa: E402

#: 7-Zip 官方 Linux 静态版（免 root，SteamOS 上能直接解 RAR）
SEVENZIP_DIR = ROOT / "assets" / "bin-linux"
SEVENZIP_LICENSE = ROOT / "assets" / "bin" / "7-Zip-License.txt"

#: 运行期不需要的东西：缓存、构建产物、报告页、Windows 专用文件
SKIP_DIRS = {"__pycache__", ".venv", "build_cache", "dist", ".git"}
SKIP_SUFFIXES = {".pyc", ".pyo"}
SKIP_NAMES = {"steamos_summary.html", "settings.json"}

RUN_SH = r'''#!/usr/bin/env bash
# SteamPatchLibrary 启动器（源码包）。由 install.sh 建好 venv 后使用。
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

# 随包的 7-Zip 静态版优先（免 root 解 RAR）
[ -d "$HERE/bin" ] && PATH="$HERE/bin:$PATH"
export PATH

PY="$HERE/steamos/.venv/bin/python"
if [ ! -x "$PY" ]; then
    if command -v python3 >/dev/null 2>&1; then
        PY="$(command -v python3)"
        echo "[提示] 还没建虚拟环境，先跑 bash install.sh 会更快；现在用系统 python3 启动。" >&2
    else
        echo "[错误] 找不到 python3，请先在桌面模式安装 Python 3.10+。" >&2
        exit 1
    fi
fi

exec "$PY" "$HERE/steamos/main.py" "$@"
'''

INSTALL_SH = r'''#!/usr/bin/env bash
# SteamPatchLibrary · SteamOS / Linux 安装脚本（源码包）
#   bash install.sh            安装：建 venv、装依赖、写桌面启动器
#   bash install.sh --remove   卸载：删 venv 与桌面启动器（不动游戏与配置）
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$HERE/steamos/.venv"
PY="${PYTHON:-python3}"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP="$DESKTOP_DIR/SteamPatchLibrary.desktop"
MIRROR="${PIP_MIRROR:-https://pypi.tuna.tsinghua.edu.cn/simple}"

say() { printf '\033[1;36m==>\033[0m %s\n' "$1"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$1"; }

if [ "${1:-}" = "--remove" ]; then
    say "卸载桌面启动器"
    rm -f "$DESKTOP"
    say "保留配置与补丁缓存，只删虚拟环境"
    rm -rf "$VENV"
    echo "已卸载。程序目录 $HERE 可直接删除。"
    exit 0
fi

say "SteamPatchLibrary 安装（源码包）"
echo "    目录：$HERE"

# 1) Python 版本
if ! command -v "$PY" >/dev/null 2>&1; then
    echo "[错误] 找不到 $PY。SteamOS 自带 python3；其它发行版请先装 python3 + python3-venv。" >&2
    exit 1
fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
    echo "[错误] 需要 Python 3.10 及以上，当前：$("$PY" -V 2>&1)" >&2
    exit 1
fi

# 2) 虚拟环境
if [ ! -x "$VENV/bin/python" ]; then
    say "创建虚拟环境 steamos/.venv"
    if ! "$PY" -m venv "$VENV"; then
        echo "[错误] 创建 venv 失败。Debian/Ubuntu 需要先装 python3-venv。" >&2
        exit 1
    fi
fi

# 3) Python 依赖（首次约 100~200 MB；国内直连慢时自动换清华镜像重试）
say "安装依赖（PySide6 等，首次会比较慢）"
PIP="$VENV/bin/pip"
"$PIP" install --disable-pip-version-check --upgrade pip >/dev/null 2>&1 || true
if ! "$PIP" install --disable-pip-version-check -r "$HERE/steamos/requirements.txt"; then
    warn "默认源安装失败，改用镜像重试：$MIRROR"
    "$PIP" install --disable-pip-version-check -i "$MIRROR" -r "$HERE/steamos/requirements.txt"
fi

# 4) 可执行位（tar 解压丢失权限时兜底）
chmod +x "$HERE/run.sh" "$HERE/install.sh" || true
[ -f "$HERE/bin/7zzs" ] && chmod +x "$HERE/bin/7zzs"

# 5) 桌面启动器
say "写入桌面启动器"
mkdir -p "$DESKTOP_DIR" "$HERE/cache" "$HERE/downloads" "$HERE/backups"
cat > "$DESKTOP" <<DESKTOP_ENTRY
[Desktop Entry]
Type=Application
Name=SteamPatchLibrary
Name[zh_CN]=SteamPatchLibrary 补丁库
Comment=Steam 游戏补丁的下载与安装
Exec=$HERE/run.sh
Path=$HERE
Icon=$HERE/assets/icon.png
Terminal=false
Categories=Game;Utility;
StartupWMClass=SteamPatchLibrary
DESKTOP_ENTRY
chmod 644 "$DESKTOP"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true

echo
say "安装完成"
cat <<TIP
  桌面模式：开始菜单搜「SteamPatchLibrary」，或直接 $HERE/run.sh
  游戏模式：Steam → 库 →「添加非 Steam 游戏」→ 浏览到
            $HERE/run.sh
            然后把兼容性里的「强制使用 Steam Play」保持关闭（不是 Windows 程序）

  首次启动会在后台自动补 7-Zip / 字体 / 剪贴板工具（可能需要联网）。
  日志在程序左下角「日志」面板；排障可加环境变量 STEAMPATCH_NO_SUDO=1。
  卸载：bash "$HERE/install.sh" --remove
TIP
'''

README_TXT = """SteamPatchLibrary · SteamOS / Linux 版（源码安装包 v{version}）

这是给没有 Linux 构建环境时用的「源码包」：里面不是 ELF，而是 Python 源码 + 补丁库配置。
PyInstaller 不能跨平台编译，所以程序在目标机器上装好依赖后直接跑源码。

────────────────────────────────────────
一、三步装好
────────────────────────────────────────
 1. 在 Steam Deck 上切到「桌面模式」，把本压缩包放到主目录（/home/deck）。
 2. 右键解压（Ark 里选「解压到此处」），得到一个目录：
        {stem}
 3. 打开 Konsole 终端，执行：
        cd ~/{stem}
        bash install.sh

   首次会创建虚拟环境并下载 PySide6 等依赖，约 100~200 MB，几分钟。
   国内网络直连 PyPI 慢时脚本会自动换清华镜像重试。

────────────────────────────────────────
二、运行
────────────────────────────────────────
 · 桌面模式：开始菜单搜「SteamPatchLibrary」，或双击目录里的 run.sh。
 · 游戏模式：Steam → 库 → 左下「添加非 Steam 游戏」→「浏览」→ 选中 run.sh
   → 添加后把「兼容性 → 强制使用 Steam Play」保持关闭（这不是 Windows 程序）。

  包内已带官方 Linux 静态版 7-Zip（bin/7zzs），解 RAR / 7z 补丁不需要 root。

────────────────────────────────────────
三、常见问题
────────────────────────────────────────
 · 界面起不来、终端报 Qt 平台插件错误：
       STEAMPATCH_QPA_PLATFORM=xcb bash run.sh
   （Wayland 桌面选 wayland，X11 选 xcb）
 · 想强制画像（排查显示问题）：
       STEAMPATCH_SESSION=game|desktop   STEAMPATCH_TOUCH=1|0   STEAMPATCH_FULLSCREEN=1|0
 · 界面能起来但控件挤在一起 / 窗口开不大：
   先看「运行日志」面板开头的两行：
       [画像] SteamOS · 桌面模式 · Wayland · 1280×800 @ 1x，字号 10pt
       [窗口] 实际 1228×736｜侧栏 340px｜标题行 2 行｜头图 460×215｜日志区高 130px
   把这两行发出去就能定位；若是高 DPI 缩放导致，可用
       STEAMPATCH_FULLSCREEN=1 bash run.sh   先占满屏幕排除窗口尺寸因素。
 · 依赖装不上、想自己看过程：
       steamos/.venv/bin/pip install -r steamos/requirements.txt
 · 7-Zip 没生效（RAR 补丁报错）：
       bin/7zzs --help 看能不能跑；不行就在桌面模式装 p7zip（pacman）。
 · 卸载： bash install.sh --remove （只删 venv 与桌面入口，不碰 config/downloads）

────────────────────────────────────────
三·五、换成新版本的包（不用重装依赖）
────────────────────────────────────────
 新包解压到别处后，只覆盖代码，保留已装好的 venv（否则要重新下 100~200 MB）：

     tar -xzf SteamPatchLibrary-linux-x64-v新版本-src.tar.gz -C /tmp
     cp -r /tmp/SteamPatchLibrary-linux-x64-v新版本-src/src \\
           /tmp/SteamPatchLibrary-linux-x64-v新版本-src/steamos ~/SteamPatchLibrary-linux-x64-v旧版本-src/

 cp -r 是合并覆盖，不会删掉旧目录里的 steamos/.venv，直接 run.sh 即可。

────────────────────────────────────────
四、版本与来源
────────────────────────────────────────
 版本：v{version}（version.env 里改，代码不硬编码）
 补丁库：{games} 款游戏配置，随包放在 config/
 本程序不提供任何补丁文件，只按 config/ 里的地址下载、解压、备份、安装。
"""


def _iter_files(base: Path):
    """遍历要入包的文件（跳过缓存与构建产物）。"""
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(base)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.is_dir():
            continue
        if path.suffix in SKIP_SUFFIXES or path.name in SKIP_NAMES:
            continue
        yield path, rel


def _add(tar: tarfile.TarFile, source: Path, arcname: str, mode: int) -> None:
    info = tar.gettarinfo(str(source), arcname)
    info.mode = mode
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    with source.open("rb") as handle:
        tar.addfile(info, handle)


def build(with_7zzs: Path | None) -> Path:
    version = read_version()
    games = len([p for p in (ROOT / "config").glob("*.json") if not p.name.startswith("_")])
    # 目录名与包名都带平台与版本，再加 -src 与官方 ELF 目录版（...-linux-x64-v1.1.2.tar.gz）区分
    top = f"{artifact_stem('linux')}-src"
    DIST.mkdir(parents=True, exist_ok=True)
    target = DIST / f"{top}.tar.gz"

    entries: list[tuple[Path, str, int]] = []
    for base in (ROOT / "src", ROOT / "steamos", ROOT / "config"):
        for path, rel in _iter_files(base):
            entries.append((path, f"{top}/{base.name}/{rel.as_posix()}", 0o644))
    entries.append((ROOT / "version.env", f"{top}/version.env", 0o644))
    entries.append((ROOT / "assets" / "icon.png", f"{top}/assets/icon.png", 0o644))
    if with_7zzs is not None:
        entries.append((with_7zzs, f"{top}/bin/7zzs", 0o755))
        if SEVENZIP_LICENSE.is_file():
            entries.append((SEVENZIP_LICENSE, f"{top}/bin/7-Zip-License.txt", 0o644))

    scripts = {"run.sh": RUN_SH, "install.sh": INSTALL_SH}
    readme = README_TXT.format(version=version, games=games, stem=top)

    with tarfile.open(target, "w:gz", compresslevel=9) as tar:
        for path, arcname, mode in entries:
            _add(tar, path, arcname, mode)
        for name, text in scripts.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(f"{top}/{name}")
            info.size, info.mode = len(data), 0o755
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            tar.addfile(info, io.BytesIO(data))
        blob = readme.encode("utf-8")
        info = tarfile.TarInfo(f"{top}/安装说明.txt")
        info.size, info.mode = len(blob), 0o644
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        tar.addfile(info, io.BytesIO(blob))

    raw = sum(path.stat().st_size for path, _, _ in entries) + sum(
        len(text.encode("utf-8")) for text in scripts.values()
    ) + len(readme.encode("utf-8"))
    size = target.stat().st_size
    print(f"包：{target}")
    print(f"版本：v{version}｜配置：{games} 款｜7zzs：{'随包' if with_7zzs else '不带'}")
    print(f"压缩后 {size / 1048576:.1f} MB（未压缩约 {raw / 1048576:.1f} MB）")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="打 SteamOS/Linux 源码安装包")
    parser.add_argument("--with-7zzs", type=Path, help="随包带的 Linux 静态版 7zzs 路径")
    parser.add_argument("--no-7zzs", action="store_true", help="不随包带 7-Zip")
    args = parser.parse_args()

    if args.no_7zzs:
        sevenzip = None
    elif args.with_7zzs:
        sevenzip = args.with_7zzs.resolve()
        if not sevenzip.is_file():
            raise SystemExit(f"找不到 {sevenzip}")
    else:
        candidate = SEVENZIP_DIR / "7zzs"
        sevenzip = candidate if candidate.is_file() else None
        if sevenzip is None:
            print("提示：assets/bin-linux/7zzs 不存在，本次不随包带 7-Zip"
                  "（目标机器首次启动会尝试自动获取）")

    build(sevenzip)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
