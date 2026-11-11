"""验证 dist 里的 Windows 产物可实际启动（离屏模式）且目录结构正确。

产物名带平台与版本（`SteamPatchLibrary-windows-x64-v<版本>.exe`），
找不到时就退回裸名，兼容手工改名的情况。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.version import artifact_name  # noqa: E402


def find_exe() -> Path:
    exact = DIST / artifact_name("windows", ".exe")
    if exact.is_file():
        return exact
    candidates = sorted(DIST.glob("SteamPatchLibrary-windows-x64-v*.exe"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else DIST / "SteamPatchLibrary.exe"


EXE = find_exe()


def main() -> int:
    if not EXE.exists():
        print("FAIL: 找不到", EXE)
        return 1
    print(f"exe 大小: {EXE.stat().st_size / 1048576:.1f} MB")

    configs = sorted((DIST / "config").glob("[0-9]*.json"))
    print("随附配置:", [p.name for p in configs])
    if len(configs) < 3:
        print("FAIL: 随附配置不完整")
        return 1

    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"  # 无界面验证，不弹窗打扰
    env.pop("PYTHONPATH", None)

    headers = DIST / "cache" / "headers"
    downloads = DIST / "downloads"  # 新版：补丁包独立归档目录，按 APPID 划分
    # 清掉头图缓存：程序启动后必须重新联网抓图，用来确认完整初始化
    headers.mkdir(parents=True, exist_ok=True)
    for jpg in headers.glob("*.jpg"):
        jpg.unlink()
    # 清掉上次验证留下的空目录标记，确认这次确实由 exe 创建
    for marker in (headers, downloads):
        if marker.exists() and not any(marker.iterdir()):
            marker.rmdir()

    print("启动 exe …")
    proc = subprocess.Popen(
        [str(EXE)], cwd=str(DIST), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    alive_seconds = 0
    for _ in range(20):
        time.sleep(1)
        if proc.poll() is not None:
            print(f"FAIL: exe 提前退出，返回码 {proc.returncode}")
            return 1
        alive_seconds += 1
        # 程序初始化后会创建目录并重新抓取头图，用来确认 Python 代码真的执行了
        head_images = list(headers.glob("*.jpg")) if headers.exists() else []
        if alive_seconds >= 10 and head_images and downloads.exists():
            break

    head_images = list(headers.glob("*.jpg")) if headers.exists() else []
    print(f"进程稳定运行 {alive_seconds} 秒")
    print("程序已创建缓存目录:",
          "headers" if headers.exists() else "缺 headers",
          "downloads" if downloads.exists() else "缺 downloads",
          f"头图 {len(head_images)} 张")

    subprocess.run(
        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()

    if not (head_images and downloads.exists()):
        print("FAIL: 程序初始化未完成（下载目录或头图缓存缺失）")
        return 1
    print("PASS: 打包产物可以正常启动并完成初始化")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
