"""改版本号：只动仓库根的 ``version.env``，不碰任何源码。

用法：

    python tools/bump_version.py 1.2.0          # 直接设为 1.2.0
    python tools/bump_version.py --major        # 1.1.1 -> 2.0.0
    python tools/bump_version.py --minor        # 1.1.1 -> 1.2.0
    python tools/bump_version.py --patch        # 1.1.1 -> 1.1.2
    python tools/bump_version.py --show         # 只看当前版本

改完记得重新打包（build.py）并发布（tools/release.py）。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "version.env"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.version import parse_version_text, read_version  # noqa: E402

_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def bump(current: str, part: str) -> str:
    match = _SEMVER.match(current)
    if not match:
        raise SystemExit(f"当前版本号 {current!r} 不是 x.y.z 形式，请直接给目标版本号")
    major, minor, patch = (int(group) for group in match.groups())
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def write_version(new: str) -> None:
    """只替换 APP_VERSION 那一行（保留注释与其它行）。"""
    text = VERSION_FILE.read_text(encoding="utf-8")
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^\s*(?:APP_VERSION|VERSION)\s*[=:]", line, re.IGNORECASE):
            comment = ""
            if "#" in line:
                comment = "  #" + line.split("#", 1)[1]
            lines[index] = f"APP_VERSION={new}{comment}"
            break
    else:
        lines.append(f"APP_VERSION={new}")
    VERSION_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="修改 version.env 里的版本号")
    parser.add_argument("version", nargs="?", help="目标版本号，如 1.2.0")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--major", action="store_const", const="major", dest="part")
    group.add_argument("--minor", action="store_const", const="minor", dest="part")
    group.add_argument("--patch", action="store_const", const="patch", dest="part")
    group.add_argument("--show", action="store_true", help="只显示当前版本")
    args = parser.parse_args()

    current = read_version()
    if args.show or (not args.version and not args.part):
        print(current)
        return 0

    if args.version:
        new = args.version.lstrip("vV")
        if not parse_version_text(f"APP_VERSION={new}"):
            raise SystemExit(f"非法的版本号：{args.version}")
    else:
        new = bump(current, args.part)

    write_version(new)
    print(f"{current} -> {read_version()}（已写入 {VERSION_FILE.name}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
