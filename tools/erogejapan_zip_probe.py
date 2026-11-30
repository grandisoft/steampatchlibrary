"""通过 HTTP Range 只取 ZIP 尾部，解析中央目录，判断补丁包结构。

Eroge Japan 官网 ZIP 对完整 GET 限速严重（数十 KB/s），但支持 Range；
补丁包是 installer 向导还是纯文件覆盖包，直接关系到配置里 type 该写
installer 还是 archive，因此只取末尾 64~256KB 解析文件名即可。
"""
from __future__ import annotations

import json
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
OUT = TOOLS / "erogejapan_zip_probe.json"

SAMPLES = [
    ("trap_yuri_tempest", "https://erogejapan.com/r18patch/trap_yuri_tempest/Trap_Yuri_Tempest_Patch_v0922_Installer.zip"),
    ("sfv_ce", "https://erogejapan.com/r18patch/sfv_ce/SFVCE_Patch_SC.zip"),
    ("gamble_fight_plus", "https://erogejapan.com/r18patch/gamble_fight_plus/GFP_Patch_SC.zip"),
    ("isekai_succubus", "https://erogejapan.com/r18patch/isekai_succubus/Succubus_R18Patch_Ver.1.08.zip"),
    ("manager_can_be_tough", "https://erogejapan.com/r18patch/manager_can_be_tough/Manager_R18Patch_1.06.zip"),
]


def head_size(url: str) -> int:
    cmd = ["curl", "-sS", "-I", "-L", "--noproxy", "*", "--max-time", "45",
           "--path-as-is", url]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    text = (proc.stdout or "").replace("\r", "")
    sizes = [int(m) for m in __import__("re").findall(r"(?im)^content-length:\s*(\d+)", text)]
    return sizes[-1] if sizes else 0


def tail(url: str, size: int, nbytes: int = 262144) -> bytes:
    start = max(0, size - nbytes)
    cmd = ["curl", "-sS", "-L", "--noproxy", "*", "--max-time", "90",
           "--path-as-is", "-H", f"Range: bytes={start}-{size - 1}", url]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    return proc.stdout or b""


def central_names(buf: bytes) -> list[str]:
    """扫描 PK\\x01\\x02 中央目录项，读出文件名与解压后大小。"""
    names: list[tuple[str, int]] = []
    pos = 0
    while True:
        i = buf.find(b"PK\x01\x02", pos)
        if i < 0 or i + 46 > len(buf):
            break
        try:
            csize, usize = struct.unpack_from("<II", buf, i + 20)
            nlen, elen, clen = struct.unpack_from("<HHH", buf, i + 28)
            name = buf[i + 46:i + 46 + nlen].decode("utf-8", "replace")
            if not name:
                name = buf[i + 46:i + 46 + nlen].decode("cp932", "replace")
            names.append((name, usize))
            pos = i + 46 + nlen + elen + clen
        except Exception:
            break
    return [n for n, _s in names]


def main() -> None:
    results = []
    for slug, url in SAMPLES:
        size = head_size(url)
        buf = tail(url, size)
        names = central_names(buf)
        exes = [n for n in names if n.lower().endswith((".exe", ".msi", ".bat", ".cmd"))]
        docs = [n for n in names if n.lower().endswith((".txt", ".md", ".pdf", ".html"))]
        print(f"=== {slug}  size={size}  tail={len(buf)}  entries={len(names)}", flush=True)
        for n in names[:25]:
            print("   ", n, flush=True)
        print(f"    可执行文件: {exes[:10]}", flush=True)
        print(f"    说明文件: {docs[:10]}", flush=True)
        results.append({
            "slug": slug, "url": url, "size": size, "entries": len(names),
            "names": names[:80], "executables": exes[:20], "docs": docs[:20],
            "looks_installer": bool(exes),
        })
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写出 {OUT.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
