"""把 3DM《灵弹魔女》中文免安装版页面生成为 SteamPatchLibrary 配置。

数据源（先用 curl 抓到本地，脚本只做解析与生成，不联网）：
  tools/3dm_124081.html  3DM 游戏下载页 https://dl.3dmgame.com/pc/124081.html
  tools/3dm_down.html    xzhzdownurl 指向的 so.wsyhn.com 中转页
  tools/3dm_box.html     中转页给出的 box.wsyhn.com 资源落地页

落地页里的「迅雷下载」按钮是 thunder:// 专用链，base64 解码后是真正的
HTTP 直链（AA…ZZ 包裹），程序可以自动下载；迅雷网盘链接只是手动备用。

用法：python tools/3dm_gen_696180.py
"""
from __future__ import annotations

import base64
import html as html_lib
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
CONFIG = ROOT / "config"
DIST_CONFIG = ROOT / "dist" / "config"

APPID = "696180"
SOURCE_PAGE = "https://dl.3dmgame.com/pc/124081.html"
STEAM_HEADER = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{APPID}/header.jpg"


def read(name: str) -> str:
    path = TOOLS / name
    if not path.is_file():
        raise SystemExit(f"缺少抓取文件 {path}，请先用 curl 保存 3DM 页面")
    return path.read_text(encoding="utf-8", errors="replace")


def text_of(fragment: str) -> str:
    return html_lib.unescape(re.sub(r"<[^>]+>", "\n", fragment))


def parse_main(s: str) -> dict:
    def meta(label: str) -> str:
        m = re.search(label + r"：\s*</[^>]+>\s*<[^>]+>\s*([^<]+)", s)
        return m.group(1).strip() if m else ""

    og_title = re.search(r'<meta property="og:title" content="([^"]+)"', s)
    hidden = re.search(r'id="xzhzdownurl"\s+value="([^"]+)"', s)
    return {
        "og_title": og_title.group(1) if og_title else "",
        "title": re.search(r"<title>(.*?)</title>", s, re.S).group(1),
        "updated": meta("更新时间") or _labeled(s, "更新时间"),
        "released": meta("发售日期") or _labeled(s, "发售日期"),
        "developer": meta("开发厂商") or _labeled(s, "开发厂商"),
        "language": meta("游戏语言") or _labeled(s, "游戏语言"),
        "genre": meta("游戏类型") or _labeled(s, "游戏类型"),
        "down_key": hidden.group(1) if hidden else "",
    }


def _labeled(s: str, label: str) -> str:
    """兼容纯文本化后的「标签：值」结构。"""
    t = text_of(s)
    lines = [l.strip() for l in t.split("\n") if l.strip()]
    for i, line in enumerate(lines):
        if line == label and i + 1 < len(lines):
            return lines[i + 1]
    return ""


def parse_down(s: str) -> dict:
    urls = re.findall(r'https://box\.wsyhn\.com:4433/down/[\w\-.]+\.html', s)
    return {"box_url": urls[0] if urls else ""}


def parse_box(s: str) -> dict:
    # 落地页把 URL 写在 JS 字符串里，形如 https:\/\/... ，先还原转义
    s = s.replace(r"\/", "/")
    size = re.search(r"大小：\s*([^<\s]+)", s)
    pan = re.search(r'https://pan\.xunlei\.com/s/[^\s"\'<]+', s)
    thunder = re.search(r'thunder://([A-Za-z0-9+/=]+)', s)
    direct = ""
    if thunder:
        raw = base64.b64decode(thunder.group(1)).decode("utf-8", "replace")
        if raw.startswith("AA") and raw.endswith("ZZ"):
            direct = raw[2:-2]
    return {
        "size": size.group(1) if size else "",
        "pan_url": html_lib.unescape(pan.group(0)) if pan else "",
        "direct_url": direct,
        "filename": direct.rsplit("/", 1)[-1] if direct else "",
    }


def build_config(main: dict, box: dict) -> dict:
    page = SOURCE_PAGE
    pan = box["pan_url"]
    direct = box["direct_url"]
    code = re.search(r"[?&]pwd=(\w+)", pan)
    pan_code = code.group(1) if code else ""
    filename = box["filename"]
    size = box["size"]

    notes = "\n".join([
        f"来源：3DM 单机《灵弹魔女》中文免安装版下载页 {page}"
        f"（页面更新时间 {main['updated']}，发售 {main['released']}，"
        f"开发厂商 {main['developer']}，语言标注「{main['language']}」，类型 {main['genre']}）。",
        f"Steam 商店 APPID {APPID}（Bullet Witch）。本页只提供简体中文整合包，"
        "没有繁體中文资源，因此本配置只收录简体一条。",
        f"注意：这是 3DM 的完整简体中文免安装版整合包（{filename}，约 {size}），"
        "不是增量汉化补丁；程序会把整包解压并覆盖到 Steam 版游戏目录，"
        "相当于把游戏本体替换为 3DM 汉化版。整合包基于 2018 年的 v1.0.3，"
        "与 Steam 版文件结构或版本可能不完全一致。覆盖前程序会自动备份，"
        "请预留至少 8 GB 以上磁盘空间；出问题时用卡片上的「回滚」还原，"
        "Steam「验证游戏文件完整性」也会把文件还原成原版（之后需重装本补丁）。",
        f"下载主地址是 3DM 下载页「迅雷下载」按钮里 thunder:// 专用链解出的 HTTP 直链："
        f"{direct}；服务器返回 application/x-rar-compressed 且支持断点续传，程序可直接自动下载。",
        f"备用：迅雷网盘 {pan}"
        + (f"（提取码 {pan_code}）" if pan_code else "")
        + "。网盘不是直链，程序无法自动下载，也没写进 altUrls；"
        f"若直链失效，请在迅雷客户端手动保存并下载 rar，把文件放到 downloads/{APPID}/ "
        "或把补丁的 localFile 指向它，再点「选择文件并安装」。",
        "3DM 资源落地页：https://box.wsyhn.com:4433/down/124081-2.html；"
        "页面上的「高速下载」是 3DM 客户端推广，不是补丁文件，请勿当作补丁包下载。",
        "包内结构提示：程序只会剥离压缩包里「唯一」的顶层目录。若安装后游戏根目录出现的是 "
        "Bullet Witch 一类的子文件夹而不是文件被直接替换，说明包内还有说明文件等多个顶层项，"
        "请手动把该子文件夹里的内容复制到游戏根目录（或先自行解压后整理再安装）。",
        "这是第三方非官方汉化，不显示认证标识；安装前请自行确认文件内容，游戏更新后可能失效。",
    ])

    return {
        "appid": APPID,
        "name": "Bullet Witch（灵弹魔女）",
        "header": STEAM_HEADER,
        "installDir": "",
        "notes": notes,
        "patches": [
            {
                "id": "bulletwitch-3dm-chs-green",
                "name": "3DM 简体中文汉化整合包 v1.0.3（CHS Green v2.0）",
                "category": "language",
                "type": "archive",
                "url": direct,
                "altUrls": [],
                "localFile": "",
                "version": "1.0.3-CHS-Green-v2.0",
                "description": (
                    f"3DM 简体中文完整免安装版整合包（RAR，约 {size}，{filename}）。"
                    "这是游戏本体级的汉化包而非增量补丁：解压后整包覆盖到 Steam 版游戏目录生效。"
                    "下载前请确认磁盘空间充足，安装后保留备份以便回滚。"
                ),
                "postNote": (
                    "已从 3DM 中文免安装版覆盖游戏目录。请从 Steam 启动游戏确认中文生效；"
                    "若启动异常或想还原，用卡片上的「回滚」，或在 Steam 里执行「验证游戏文件完整性」。"
                ),
                "target": "",
                "archiveFormat": "rar",
                "stripRoot": True,
                "backup": True,
                "verified": False,
                "enabled": True,
            }
        ],
    }


def main() -> None:
    main_html = read("3dm_124081.html")
    down_html = read("3dm_down.html")
    box_html = read("3dm_box.html")

    main_meta = parse_main(main_html)
    down_meta = parse_down(down_html)
    box_meta = parse_box(box_html)

    if not box_meta["direct_url"]:
        raise SystemExit("未能从落地页解析出迅雷专用链对应的 HTTP 直链")
    if not box_meta["pan_url"]:
        raise SystemExit("未能解析出迅雷网盘备用地址")

    cfg = build_config(main_meta, box_meta)
    payload = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"

    path = CONFIG / f"{APPID}.json"
    path.write_text(payload, encoding="utf-8")
    written = [str(path.relative_to(ROOT))]
    if DIST_CONFIG.is_dir():
        dist_path = DIST_CONFIG / f"{APPID}.json"
        shutil.copy2(path, dist_path)
        written.append(str(dist_path.relative_to(ROOT)))

    report = {
        "appid": APPID,
        "source_page": SOURCE_PAGE,
        "steam_name_checked": "Bullet Witch",
        "page_meta": main_meta,
        "down_relay": down_meta,
        "resource": box_meta,
        "output": written,
        "patch_count": len(cfg["patches"]),
        "patch_type": cfg["patches"][0]["type"],
        "category": cfg["patches"][0]["category"],
    }
    (TOOLS / "3dm_696180_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("生成完成：", ", ".join(written))
    print("  直链:", box_meta["direct_url"])
    print("  备用:", box_meta["pan_url"])
    print("  大小:", box_meta["size"], "| 页面更新:", main_meta["updated"])


if __name__ == "__main__":
    main()
