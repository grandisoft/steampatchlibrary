#!/usr/bin/env bash
# 在 Steam Deck（桌面模式）或任意 Linux x86_64 机器上一键构建 SteamOS 版。
# 用法：  bash steamos/build_linux.sh                # 构建目录形式
#         bash steamos/build_linux.sh --package      # 额外打 tar.gz 发布包
#         PYTHON=python3.11 bash steamos/build_linux.sh --package
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$HERE/.venv"
PY="${PYTHON:-python3}"

echo "==> SteamPatchLibrary · SteamOS 构建"
echo "    目录：$HERE"

if ! command -v "$PY" >/dev/null 2>&1; then
    echo "找不到 $PY，请先安装 Python 3.10+（SteamOS 自带 python3）。" >&2
    exit 1
fi

if [ ! -d "$VENV" ]; then
    echo "==> 创建虚拟环境 $VENV"
    "$PY" -m venv "$VENV"
fi

echo "==> 安装依赖（第一次会下载 PySide6，约 100 MB）"
"$VENV/bin/pip" install --upgrade pip
"$VENV/bin/pip" install -r "$HERE/requirements.txt"

echo "==> 调用 PyInstaller"
exec "$VENV/bin/python" "$HERE/build_steamos.py" "$@"
