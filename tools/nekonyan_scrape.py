"""抓取 NekoNyan Patches 官网 -> 结构化快照。

来源：https://patches.nekonyansoft.com/ （Remix SSR 单页）
  * 页面把全部数据放在 <script>window.__remixContext = {...}</script> 里，
    state.loaderData["routes/_index"] 是三个分区：
      Steam Patches  42 条，18+ 官方 Steam 补丁，每条带 steam 商店链接
      Stove Patches   2 条，韩文 Stove 商店专用，无 Steam APPID
      Update Patches 28 条，官网明确写 "NOT for the Steam version"
  * 本库是 Steam 补丁库，只收录 Steam Patches 分区（用户口径：都是 R18）。
  * 3 条中文版补丁的 download 是 appendingpulse.jp 下载落地页，页面里能解析出
    down.appendingpulse.jp/dl2/... 的真实 7z 直链，以及 Google Drive / Dropbox 镜像。
  * Steam 中文/英文名用 store.steampowered.com/api/appdetails 批量核对。

产物：tools/nekonyan_raw.json
      tools/nekonyan_pages/*.html   （中文版落地页快照）
"""
from __future__ import annotations

import html as html_lib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
PAGES = TOOLS / "nekonyan_pages"
INDEX = TOOLS / "nekonyan_index.html"
RAW_OUT = TOOLS / "nekonyan_raw.json"
SITE = "https://patches.nekonyansoft.com/"

# 官网数据纠错：该条目的 steam 链接写成了 16196650，Steam appdetails 返回
# {"16196650":{"success":false}}；storesearch「Making Lovers After Stories」给出
# 真实 APPID 2093420，appdetails 已确认 success=true 且名称吻合。
APPID_FIX = {"16196650": "2093420"}

# Steam 对部分成人/分区作品在 appdetails 返回 success:false，但 storesearch 能确认
# APPID 有效（已逐条复核）。这些 APPID 在库里也已有配置，名称可直接沿用。
STORESearch_CONFIRMED = {
    "1829980": "Café Stella and the Reaper's Butterflies",
    "1985260": "Kinkoi: Golden Time",
    "2122430": "Renai X Royale - Love's a Battle",
    "2370530": "Ready or Not - The Deadline is coming!",
    "2093420": "Making Lovers After Stories",
}


def fetch(url: str, dest: Path, retries: int = 3) -> str:
    for attempt in range(1, retries + 1):
        if dest.is_file() and dest.stat().st_size > 800:
            return dest.read_text(encoding="utf-8", errors="replace")
        dest.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["curl", "-sS", "-L", "--compressed", "--noproxy", "*",
               "--max-time", "90", "--connect-timeout", "15",
               "-o", str(dest), "-w", "%{http_code}", url]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        code = (proc.stdout or "").strip().splitlines()
        code = code[-1] if code else "000"
        print(f"  fetch[{attempt}] {code} {url}", flush=True)
        if code == "200" and dest.is_file() and dest.stat().st_size > 800:
            return dest.read_text(encoding="utf-8", errors="replace")
    if dest.is_file():
        return dest.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(f"抓取失败：{url}")


def one_line(fragment: str) -> str:
    frag = re.sub(r"<script.*?</script>", " ", fragment, flags=re.S | re.I)
    frag = re.sub(r"<style.*?</style>", " ", frag, flags=re.S | re.I)
    frag = re.sub(r"<svg.*?</svg>", " ", frag, flags=re.S | re.I)
    frag = re.sub(r"<[^>]+>", "\n", frag)
    lines = [html_lib.unescape(l).strip() for l in frag.splitlines()]
    return re.sub(r"\s+", " ", " ".join(l for l in lines if l)).strip()


def remix_payload(page: str) -> dict:
    m = re.search(r"window\.__remixContext\s*=\s*(\{.*?\});", page, re.S)
    if not m:
        raise RuntimeError("未找到 window.__remixContext")
    return json.loads(m.group(1))


def parse_appending(page: str, url: str) -> dict:
    """中文版下载落地页 -> 直链 / 镜像 / 说明。"""
    directs = list(dict.fromkeys(re.findall(
        r"https://down\.appendingpulse\.jp/[^\"'<>]+", page)))
    mirrors = [u for u in dict.fromkeys(re.findall(r'href="(https?://[^"]+)"', page))
               if ("drive.google.com" in u or "dropbox.com" in u)]
    title_m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
    text = one_line(page)
    return {
        "portal_url": url,
        "portal_title": one_line(title_m.group(1)) if title_m else "",
        "direct_urls": [html_lib.unescape(u) for u in directs],
        "mirror_urls": [html_lib.unescape(u) for u in mirrors],
        "portal_text": text,
    }


def steam_names(appids: list[str]) -> dict[str, dict]:
    """批量取 Steam 中文名 / 英文名，并验证 APPID 真实存在。"""
    def one(appid: str) -> tuple[str, dict]:
        out: dict[str, str] = {"zh": "", "en": "", "valid": False}
        for lang in ("schinese", "english"):
            dest = PAGES / f"steam_{appid}_{lang}.json"
            try:
                body = fetch(
                    f"https://store.steampowered.com/api/appdetails?appids={appid}&l={lang}",
                    dest)
                entry = json.loads(body).get(appid, {})
                if entry.get("success"):
                    out["valid"] = True
                    out["zh" if lang == "schinese" else "en"] = (
                        entry.get("data", {}).get("name") or "")
            except Exception as exc:  # noqa: BLE001
                print(f"  [warn] steam {appid}/{lang}: {exc}", flush=True)
        return appid, out

    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(pool.map(one, appids))


def main() -> None:
    PAGES.mkdir(parents=True, exist_ok=True)
    index_html = fetch(SITE, INDEX)
    payload = remix_payload(index_html)
    sections = payload["state"]["loaderData"]["routes/_index"]
    steam_section = next(s for s in sections if s["category"] == "Steam Patches")
    others = [{"category": s["category"], "count": len(s.get("patches", [])),
               "note": s.get("note", "")}
              for s in sections if s["category"] != "Steam Patches"]

    patches = []
    for p in steam_section["patches"]:
        original_appid = (p.get("steam") or "").rstrip("/").split("/")[-1]
        appid = APPID_FIX.get(original_appid, original_appid)
        url = html_lib.unescape(p["download"])
        is_portal = "appendingpulse.jp/dl/" in url and "down." not in url
        item = {
            "appid": appid,
            "appid_original": original_appid,
            "appid_corrected": appid != original_appid,
            "steam_url": p.get("steam") or "",
            "source_name": p["name"],
            "source_description": p.get("description") or "",
            "download": url,
            "thumbnail": SITE.rstrip("/") + (p.get("thumbnail") or ""),
            "is_portal": is_portal,
            "portal": None,
            "resolved_url": url if not is_portal else "",
        }
        if is_portal:
            key = url.rstrip("/").split("/")[-1]
            dest = PAGES / f"appendingpulse_{key}.html"
            portal = parse_appending(fetch(url, dest), url)
            item["portal"] = portal
            # 完整版为主；带 add / update 字样的增量包留作文字说明
            full = [u for u in portal["direct_urls"]
                    if not re.search(r"(_add_|add\d|update)", u, re.I)]
            item["resolved_url"] = (full or portal["direct_urls"] or [""])[0]
            item["incremental_urls"] = [u for u in portal["direct_urls"]
                                        if u != item["resolved_url"]]
        patches.append(item)

    appids = sorted({p["appid"] for p in patches})
    print(f"Steam Patches {len(patches)} 条 / {len(appids)} 个 APPID；"
          f"开始核对 Steam 名称", flush=True)
    names = steam_names(appids)
    for appid, info in names.items():
        cfg_path = ROOT / "config" / f"{appid}.json"
        if not info["valid"] and (appid in STORESearch_CONFIRMED or cfg_path.is_file()):
            info["valid"] = True
            info["storesearch_name"] = STORESearch_CONFIRMED.get(appid, "")
            info["name_source"] = "storesearch / 现有配置"
        if cfg_path.is_file():
            try:
                existing = json.loads(cfg_path.read_text(encoding="utf-8"))
                info["config_name"] = existing.get("name") or ""
            except Exception:  # noqa: BLE001
                info["config_name"] = ""
    for p in patches:
        info = names.get(p["appid"], {})
        p["steam_zh"] = info.get("zh", "")
        p["steam_en"] = info.get("en", "")
        p["steam_valid"] = info.get("valid", False)
        p["config_name"] = info.get("config_name", "")

    result = {
        "source": SITE,
        "cdn": "https://cdn.nekonyansoft.com/patch/",
        "patch_count": len(patches),
        "appid_count": len(appids),
        "appid_corrections": APPID_FIX,
        "storesearch_confirmed": STORESearch_CONFIRMED,
        "steam_names": names,
        "excluded_sections": others,
        "patches": patches,
    }
    RAW_OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写出 {RAW_OUT.relative_to(ROOT)}", flush=True)
    invalid = [a for a, v in names.items() if not v["valid"]]
    print(f"Steam APPID 无效：{invalid or '无'}", flush=True)
    for a in appids:
        print(f"  {a:<9} zh={names[a]['zh']!r:<34} en={names[a]['en']!r}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
