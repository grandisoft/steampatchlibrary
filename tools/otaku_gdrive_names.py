#!/usr/bin/env python3
# 解析 otaku-plan.net PATCH 区块里 Google Drive 分享页对应的真实文件名。
# 站点用 GOOGLE DRIVE 1 / 2 / 繁體中文 等标签区分链接，但看不出是同一补丁的
# 镜像还是不同内容的补丁（有的是 xxx(install).zip 与 xxx.zip 两个不同文件）。
# 只有拿到文件名，才能把「同内容的多个下载点」合并进 altUrls 并判定 type。
# 产物：tools/otaku_gdrive_names.json（url -> 文件名），已存在的键只补缺。
import html as html_lib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "otaku_raw.json"
OUT = HERE / "otaku_gdrive_names.json"
PROXY = "http://127.0.0.1:61080"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124 Safari/537.36"


def file_id(url: str) -> str:
    m = re.search(r"/file/d/([^/?]+)", url) or re.search(r"[?&]id=([^&]+)", url)
    return m.group(1) if m else ""


def probe(url: str) -> tuple[str, str]:
    fid = file_id(url)
    if not fid:
        return (url, "")
    page = f"https://drive.google.com/file/d/{fid}/view?usp=sharing"
    try:
        r = subprocess.run(
            ["curl", "-sL", "--compressed", "--max-time", "25", "-x", PROXY,
             "-A", UA, page],
            capture_output=True, timeout=30, check=False,
        )
        text = r.stdout.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        print(f"  {fid}: {exc}", file=sys.stderr, flush=True)
        return (url, "")
    m = re.search(r'<meta property="og:title" content="([^"]+)"', text)
    if not m:
        m = re.search(r"<title>(.*?)</title>", text, re.S)
    name = html_lib.unescape(m.group(1)).strip() if m else ""
    name = re.sub(r"\s*-\s*Google Drive\s*$", "", name, flags=re.I)
    if not name or "sign in" in name.lower() or len(name) > 160:
        return (url, "")
    return (url, name)


def main() -> None:
    data = json.loads(RAW.read_text(encoding="utf-8"))
    urls = sorted({ln["url"] for g in data for ln in g["patches"]
                   if "drive.google.com" in ln["url"]})
    names: dict[str, str] = {}
    if OUT.exists():
        names = json.loads(OUT.read_text(encoding="utf-8"))
    todo = [u for u in urls if not names.get(u)]
    print(f"gdrive urls={len(urls)} cached={len(urls) - len(todo)} todo={len(todo)}",
          flush=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(probe, u): u for u in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            url, name = fut.result()
            names[url] = name
            if i % 20 == 0:
                print(f"  {i}/{len(todo)}", flush=True)
                OUT.write_text(json.dumps(names, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
    OUT.write_text(json.dumps(names, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    missing = [u for u in urls if not names.get(u)]
    print(f"done: named={len(urls) - len(missing)} missing={len(missing)} -> {OUT}")
    if missing:
        print("missing ids:", [file_id(u) for u in missing], file=sys.stderr)


if __name__ == "__main__":
    main()
