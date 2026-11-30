"""把 WASABI Entertainment 官网首页解析成结构化游戏清单。

数据源：
  - tools/wasabi_rest.json  —— WordPress REST API 的首页 content.rendered（完整 HTML）
  - tools/wasabi_raw.json   —— 文本代理给出的 66 行游戏标题（英/中/日）

官网是超长单页：页面抓取通道会在第 9 款处截断，因此这里用
`curl --compressed --noproxy '*'` 直连 REST API 拿到完整 HTML（见 tools/wasabi_fetch.sh）。
66 个 Steam 商店链接作为区块锚点，与 66 行标题按出现顺序一一对应。

用法：
    python tools/wasabi_scrape.py
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REST = ROOT / "tools" / "wasabi_rest.json"
TITLES = ROOT / "tools" / "wasabi_raw.json"
OUT = ROOT / "tools" / "wasabi_games.json"

# 只匹配真正的假名字母；\u30fb「・」/\u30fc「ー」是标点/长音符号，
# 常出现在中文译名里（如「魔法少女诺布尔・劳斯」），不能据此判为日文名。
HIRAGANA_KATAKANA = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
HAN = re.compile(r"[\u4e00-\u9fff]")


def clean(text: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text))).strip()


def split_names(raw: str) -> dict[str, str]:
    """把 `英文名/中文名/日文名` 拆成 en / cn / jp。"""
    parts = [p.strip() for p in raw.split("/") if p.strip()]
    en = parts[0] if parts else raw.strip()
    cn = jp = ""
    for p in parts[1:]:
        if HIRAGANA_KATAKANA.search(p):
            jp = jp or p
        elif HAN.search(p):
            cn = cn or p
    return {"en": en, "cn": cn, "jp": jp}


def build() -> dict:
    rendered = json.loads(REST.read_text(encoding="utf-8"))[0]["content"]["rendered"]
    title_rows = json.loads(TITLES.read_text(encoding="utf-8"))["games"]

    # Steam 商店链接作为区块锚点（每个游戏恰好一个）
    anchors = list(re.finditer(
        r'href="(https://store\.steampowered\.com/app/\d+[^"]*)"', rendered
    ))
    if len(anchors) != len(title_rows):
        raise RuntimeError(
            f"Steam 锚点数 {len(anchors)} 与标题行数 {len(title_rows)} 不一致，"
            "页面结构可能已变，需要人工核对"
        )

    games: list[dict] = []
    for i, (m, row) in enumerate(zip(anchors, title_rows), 1):
        end = anchors[i].start() if i < len(anchors) else len(rendered)
        seg = rendered[m.start():end]
        appid = re.search(r"/app/(\d+)", m.group(1)).group(1)
        patches = list(dict.fromkeys(
            re.findall(r'href="(https://wasabi\.sub\.jp/patch/[^"]+)"', seg)
        ))
        names = split_names(row["raw"])
        games.append({
            "index": i,
            "appid": appid,
            "store": m.group(1),
            "name": names["cn"] or names["en"],
            "en": names["en"],
            "cn": names["cn"],
            "jp": names["jp"],
            "raw": row["raw"],
            "patch_urls": patches,
            # btn_steam 图片 = R18 内容以 Steam 免费 DLC 形式提供，官网无补丁包
            "steam_dlc_only": not patches and "btn_steam.png" in seg,
        })

    dup = len(games) - len({g["appid"] for g in games})
    if dup:
        raise RuntimeError(f"APPID 重复 {dup} 个，请核对区块切分")

    return {
        "source": "https://wasabi.sub.jp/",
        "howto": "https://wasabi.sub.jp/how/",
        "rest_snapshot": str(REST.relative_to(ROOT)).replace("\\", "/"),
        "count": len(games),
        "with_patch": sum(1 for g in games if g["patch_urls"]),
        "steam_dlc_only": sum(1 for g in games if g["steam_dlc_only"]),
        "games": games,
    }


def main() -> None:
    data = build()
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"游戏 {data['count']} 款 | 有官网补丁 {data['with_patch']} 款 | "
          f"仅 Steam DLC {data['steam_dlc_only']} 款")
    print(f"==> {OUT.relative_to(ROOT)}")
    for g in data["games"][:3]:
        print(f"  {g['appid']}  {g['name'][:26]:28s}  {g['patch_urls'][:1]}")


if __name__ == "__main__":
    main()
