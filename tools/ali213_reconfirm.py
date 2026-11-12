#!/usr/bin/env python3
"""对 confirm_cache 里被记为空（疑似网络失败）的 APPID 重新做 appdetails 复核。

区分两类空结果：
  - 真·非游戏（appdetails 返回 data 但 type!=game）→ 维持空，剔除；
  - 网络/代理失败（根本没拿到 data）→ 多重试 + 直连兜底后重试，能拿到则补回。
输出更新后的 confirm_cache.json，并打印补回了多少游戏。
"""
from __future__ import annotations
import json, subprocess, sys, time, concurrent.futures, threading
from pathlib import Path

DATA = Path("build_cache/ali213")
CONFIRM = DATA / "confirm_cache.json"
PROXY = ["--proxy", "http://127.0.0.1:61080"]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
_lock = threading.Lock()

def fetch(url: str, timeout: int, use_proxy: bool) -> bytes:
    base = ["curl", "-sS", "-L", "--max-time", str(timeout), "-A", UA]
    last = b""
    # 代理可靠（manual 验证过）；失败最多重试 2 次，避免单条卡死整批。
    for attempt in range(3):
        cmd = base + (PROXY if use_proxy else []) + [url]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout + 6)
        except subprocess.TimeoutExpired:
            time.sleep(0.5)
            continue
        if r.returncode == 0 and len(r.stdout) > 40:
            return r.stdout
        last = r.stdout
        time.sleep(0.3)
    return last

def confirm_one(appid: str) -> tuple[str, str]:
    """返回 (name, reason)。name 非空=游戏本体；空=非游戏或仍失败。"""
    for lang, cc in (("schinese", "cn"), ("english", "us")):
        url = (f"https://store.steampowered.com/api/appdetails?appids={appid}"
               f"&l={lang}&cc={cc}")
        raw = fetch(url, 25, True)
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
        except (ValueError, AttributeError):
            obj = {}
        entry = obj.get(appid)
        if isinstance(entry, dict) and entry.get("success") is True:
            data = entry.get("data") or {}
            if data.get("type") == "game":
                return str(data.get("name", "")), "game"
            # 查到但非游戏本体（DLC/软件/音乐/试玩）
            return "", "nongame:" + str(data.get("type", "?"))
        # success=False 或没拿到 → 下一语言再试
    return "", "unverified"

def main() -> int:
    ccache: dict[str, str] = {}
    if CONFIRM.exists():
        try:
            ccache = json.loads(CONFIRM.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            ccache = {}
    empties = [a for a, v in ccache.items() if not v]
    print(f"confirm_cache 共 {len(ccache)}，其中空(待复核) {len(empties)}", flush=True)

    recovered = 0
    new_names: dict[str, str] = {}
    done = 0
    def work(aid):
        return aid, confirm_one(aid)
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futs = {pool.submit(confirm_one, a): a for a in empties}
        for fut in concurrent.futures.as_completed(futs):
            aid = futs[fut]
            name, reason = fut.result()
            done += 1
            if name:
                ccache[aid] = name
                new_names[aid] = name
                recovered += 1
            # 非游戏 / 仍未验证：维持空（非游戏正确剔除；未验证留待下次）
            if done % 100 == 0:
                CONFIRM.write_text(json.dumps(ccache, ensure_ascii=False), encoding="utf-8")
                print(f"  复核 {done}/{len(empties)}，已补回 {recovered}", flush=True)
    CONFIRM.write_text(json.dumps(ccache, ensure_ascii=False), encoding="utf-8")
    print(f"\n本轮补回游戏 {recovered} 个，confirm_cache 现有命名 {sum(1 for v in ccache.values() if v)}/{len(ccache)}")
    for a in list(new_names)[:15]:
        print(f"  + {a} {new_names[a]}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
