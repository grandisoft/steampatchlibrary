"""刷新 Saikey Studios 官方补丁清单 → tools/saikey_raw.json。

页面 https://saikeystudios.com/zh-hans/patches/ 的列表由前端 REST 接口渲染：
  https://saikeystudios.com/sk-json/saikey/v1/patches?lang=zh-hans
接口返回数组，每个元素是一款游戏，含 steam_page_url / direct_patch_links /
demo_patch_url / dlsite_patches / is_upcoming 等字段。

本机直连该站时 Windows Schannel 偶发 CRYPT_E_REVOCATION_OFFLINE，
curl 统一加 --ssl-no-revoke；失败时再退 127.0.0.1:61080 代理。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "saikey_raw.json"
URL = "https://saikeystudios.com/sk-json/saikey/v1/patches?lang=zh-hans"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")


def fetch() -> bytes:
    attempts = [
        ["--ssl-no-revoke"],
        ["--ssl-no-revoke", "-x", "http://127.0.0.1:61080"],
        ["--ssl-no-revoke", "--http1.1"],
    ]
    for extra in attempts:
        cmd = ["curl", "-sSL", "--compressed", "--max-time", "60", "-A", UA,
               "-H", "Accept: application/json", *extra, URL]
        result = subprocess.run(cmd, capture_output=True, check=False, timeout=70)
        data = result.stdout
        if data.lstrip().startswith(b"["):
            return data
        print(f"  重试 {extra}: {len(data)} 字节", file=sys.stderr, flush=True)
    raise SystemExit("无法获取 Saikey 补丁清单（三次尝试均失败）")


def main() -> int:
    data = fetch()
    parsed = json.loads(data.decode("utf-8"))
    if not isinstance(parsed, list) or not parsed:
        raise SystemExit("接口返回结构异常（应为非空数组）")
    RAW.write_text(json.dumps(parsed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    games = len(parsed)
    patches = sum(len(g.get("direct_patch_links") or []) for g in parsed)
    demos = sum(1 for g in parsed if g.get("demo_patch_url"))
    print(f"游戏 {games} 款 / Steam 补丁链接 {patches} 个 / 含试玩补丁 {demos} 款")
    print(f"已写入 {RAW} ({RAW.stat().st_size} 字节)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
