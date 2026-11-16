"""打 Windows 完整包：主程序 + 全部配置 + 头图缓存 + README，7z 极限压缩。

完整包带平台与版本：`dist/SteamPatchLibrary-windows-x64-v<版本>.7z`；
**Windows 主程序 exe 不带平台与版本号**，产物与包内都叫 `SteamPatchLibrary.exe`
（自更新按这个名字覆盖、快捷方式也靠它，每升一版改名只会多出一堆文件）。

用法：

    python tools/make_win_package.py                      # 默认取 dist 里当前版本的 exe
    python tools/make_win_package.py --exe dist/xxx.exe   # 指定主程序
    python tools/make_win_package.py --no-readme          # 不带 README.md

压缩参数说明见 .workbuddy/memory/REFERENCE.md：
**必须显式 `-m0=BCJ`**，否则 7-Zip 26 会给 exe 自动加 BCJ2，py7zr 解不开。
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
CONFIG = ROOT / "config"
HEADERS = ROOT / "cache" / "headers"   # 已下载的 <APPID>.jpg 头图，随包分发以免首次启动空白
STAGING = ROOT / "build_cache" / "pkg" / "SteamPatchLibrary"
SEVENZIP = ROOT / "assets" / "bin" / "7z.exe"

#: 包内可执行文件名：固定不带版本，更新器与快捷方式都依赖它
INNER_EXE_NAME = "SteamPatchLibrary.exe"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.version import artifact_name, read_version  # noqa: E402


def find_sevenzip() -> Path:
    if SEVENZIP.is_file():
        return SEVENZIP
    found = shutil.which("7z") or shutil.which("7za")
    if found:
        return Path(found)
    raise SystemExit(f"找不到 7-Zip：{SEVENZIP}（或 PATH 里的 7z）")


def default_exe() -> Path:
    """Windows 主程序固定叫 SteamPatchLibrary.exe；兼容旧构建留下的带版本名 exe。"""
    plain = DIST / INNER_EXE_NAME
    if plain.is_file():
        return plain
    candidates = sorted(DIST.glob("SteamPatchLibrary-windows-x64-v*.exe"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        print(f"提示：没找到 {plain.name}，改用 {candidates[0].name}（打包时会改回本体名）")
        return candidates[0]
    raise SystemExit(f"dist 里没有可用的主程序，先跑 python build.py（期望 {plain}）")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage(exe: Path, with_readme: bool) -> int:
    if STAGING.exists():
        shutil.rmtree(STAGING)
    STAGING.mkdir(parents=True)

    # 包内改名回 SteamPatchLibrary.exe
    shutil.copy2(exe, STAGING / INNER_EXE_NAME)
    if with_readme:
        readme = ROOT / "README.md"
        if readme.is_file():
            shutil.copy2(readme, STAGING / "README.md")
        else:
            print("提示：仓库根没有 README.md，包内不带说明")
    # 配置必须放进 config/ 子目录：运行时 main_window 用 root/"config" 作配置目录，
    # 平铺在 exe 同级会被当成无关文件，启动后列表是空的（与 Linux 包结构保持一致）。
    config_stage = STAGING / "config"
    config_stage.mkdir(parents=True, exist_ok=True)
    count = 0
    for source in sorted(CONFIG.glob("*.json")):
        shutil.copy2(source, config_stage / source.name)
        count += 1

    # 头图缓存同样按运行目录结构放：cache/headers/<APPID>.jpg。
    # HeaderLoader 优先读这里，随包带上后这几款游戏无需联网即可显示缩略图。
    headers_stage = STAGING / "cache" / "headers"
    headers_stage.mkdir(parents=True, exist_ok=True)
    images = 0
    for source in sorted(HEADERS.glob("*.jpg")):
        shutil.copy2(source, headers_stage / source.name)
        images += 1
    return count, images


def build(exe: Path, out: Path, with_readme: bool) -> Path:
    sevenzip = find_sevenzip()
    games, images = stage(exe, with_readme)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)   # 7z 的 a 命令会往已有包里追加，必须先删

    cmd = [
        str(sevenzip), "a",
        "-t7z", "-mx=9",
        # 显式 BCJ：不写的话 7-Zip 26 对 exe 自动选 BCJ2，py7zr 不支持
        "-m0=BCJ", "-m1=lzma2:d=64m:fb=273",
        "-ms=on", "-mmt=on",
        str(out), "*",
    ]
    print("压缩命令：", " ".join(cmd), flush=True)
    # 必须在暂存目录里压，否则包内会带 dist/ 之类的前缀，更新器找不到根目录的 exe
    subprocess.check_call(cmd, cwd=str(STAGING))

    size = out.stat().st_size
    src_label = "（包内同名）" if exe.name == INNER_EXE_NAME else f" → 包内 {INNER_EXE_NAME}"
    print(f"\n包：{out}")
    print(f"版本：v{read_version()}｜配置：{games} 份｜头图：{images} 张｜主程序：{exe.name}{src_label}")
    print(f"大小：{size / 1048576:.1f} MB（{size} 字节）")
    print(f"sha256：{sha256_of(out)}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="打 Windows 完整包（7z）")
    parser.add_argument("--exe", type=Path, default=None, help="主程序路径")
    parser.add_argument("--out", type=Path, default=None, help="输出 7z 路径")
    parser.add_argument("--no-readme", action="store_true", help="不把 README.md 打进包里")
    args = parser.parse_args()

    exe = (args.exe or default_exe()).resolve()
    if not exe.is_file():
        raise SystemExit(f"找不到主程序：{exe}")
    out = (args.out or DIST / artifact_name("windows", ".7z")).resolve()
    build(exe, out, with_readme=not args.no_readme)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
