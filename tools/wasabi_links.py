"""批量 HEAD 探测 WASABI 官网补丁 zip 直链。

用法：
    python tools/wasabi_links.py
"""
from __future__ import annotations

import concurrent.futures
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GAMES = ROOT / "tools" / "wasabi_games.json"
OUT = ROOT / "tools" / "wasabi_links.json"


def probe(url: str) -> dict:
    cmd = [
        "curl", "-sS", "-I", "-L", "--noproxy", "*",
        "--max-time", "45", "--connect-timeout", "12",
        url, "-w", "__RESULT__=%{http_code}|%{content_type}",
    ]
    out = {"url": url, "http": 0, "content_type": "", "size": None, "ok": False}
    for _attempt in range(2):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=55)
            text = proc.stdout or ""
            for line in text.splitlines():
                low = line.lower()
                if low.startswith("content-type:") and ":" in line:
                    out["content_type"] = line.split(":", 1)[1].strip()
                elif low.startswith("content-length:"):
                    try:
                        out["size"] = int(line.split(":", 1)[1].strip())
                    except ValueError:
                        pass
                elif "__result__=" in low:
                    tail = line.split("__RESULT__=", 1)[-1]
                    code, _, ctype = tail.partition("|")
                    try:
                        out["http"] = int(code.strip())
                    except ValueError:
                        pass
                    if ctype and not out["content_type"]:
                        out["content_type"] = ctype.strip()
            out["ok"] = out["http"] == 200 and (
                "zip" in out["content_type"].lower()
                or "octet" in out["content_type"].lower()
                or bool(out["size"])
            )
            if out["http"]:
                break
        except (subprocess.TimeoutExpired, OSError):
            continue
    return out


def main() -> None:
    data = json.loads(GAMES.read_text(encoding="utf-8"))
    jobs = [
        (g["appid"], g["name"], u)
        for g in data["games"] for u in g["patch_urls"]
    ]
    print(f"==> 探测 {len(jobs)} 个补丁直链 …")
    results: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        futures = {ex.submit(probe, u): (a, n) for a, n, u in jobs}
        for fut in concurrent.futures.as_completed(futures):
            appid, name = futures[fut]
            r = fut.result()
            r["appid"] = appid
            r["name"] = name
            results[r["url"]] = r
            size = f"{r['size'] / 1048576:.1f} MB" if r["size"] else "-"
            print(f"  [{'OK' if r['ok'] else '??'}] {appid:9s} {r['http']:3d} "
                  f"{r['content_type'][:24]:24s} {size:10s} {r['url'].split('/')[-1][:46]}")

    ok = sum(1 for r in results.values() if r["ok"])
    payload = {
        "count": len(results),
        "ok": ok,
        "failed": len(results) - ok,
        "results": sorted(results.values(), key=lambda r: r["appid"]),
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"==> 有效 {ok}/{len(results)}，已写入 {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
