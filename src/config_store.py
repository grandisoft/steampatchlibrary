"""配置目录扫描：config/<APPID>.json，一个 APPID 一个文件。"""
from __future__ import annotations

import json
from pathlib import Path

from .models import GameConfig, LoadReport, PatchEntry


class ConfigStore:
    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)
        self.config_dir.mkdir(parents=True, exist_ok=True)

    def reload(self) -> LoadReport:
        report = LoadReport()
        for path in sorted(self.config_dir.glob("*.json"), key=lambda p: p.name.lower()):
            if path.name.startswith("_"):
                continue
            try:
                with path.open("r", encoding="utf-8-sig") as fh:
                    raw = json.load(fh)
                if not isinstance(raw, dict):
                    raise ValueError("配置根节点必须是 JSON 对象")
                game = GameConfig.from_dict(raw, path)
                report.games.append(game)
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                report.errors.append((path, str(exc)))
        report.games.sort(key=lambda g: g.display_name.lower())
        return report

    def save_template(self, appid: str, name: str, url: str = "") -> Path:
        """在配置目录里生成一份可直接填写的模板。"""
        if not appid.isdigit():
            raise ValueError("APPID 必须是纯数字")
        path = self.config_dir / f"{appid}.json"
        if path.exists():
            raise FileExistsError(f"配置已存在：{path}")
        template = {
            "appid": appid,
            "name": name,
            "header": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
            "installDir": "",
            "patches": [
                {
                    "id": "example-language",
                    "name": "示例：语言包（压缩包直装）",
                    "category": "language",
                    "type": "archive",
                    "url": url or "https://example.com/your-language-pack.zip",
                    "localFile": "",
                    "version": "1.0",
                    "description": "把 url 换成真实补丁地址即可使用。",
                    "target": "",
                    "stripRoot": True,
                    "backup": True,
                }
            ],
        }
        path.write_text(json.dumps(template, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def create_sample_files(self) -> list[Path]:
        """首次运行时写入示例配置（占位地址，不会真的下载）。"""
        created: list[Path] = []
        samples = [
            ("367520", "Hollow Knight", [
                ("hk-zh", "简体中文语言包", "language", "archive",
                 "https://example.com/patches/hollow-knight-zh.zip"),
            ]),
            ("413150", "Stardew Valley", [
                ("sv-zh", "简体中文语言包", "language", "archive",
                 "https://example.com/patches/stardew-zh.zip"),
                ("sv-modpack", "MOD 整合包（安装向导）", "other", "installer",
                 "https://example.com/patches/stardew-modpack-setup.exe"),
            ]),
            ("578080", "HELLDIVERS 2", [
                ("hd2-r18-demo", "R18 分类示例条目", "r18", "archive",
                 "https://example.com/patches/hd2-r18.zip"),
            ]),
        ]
        for appid, name, patches in samples:
            path = self.config_dir / f"{appid}.json"
            if path.exists():
                continue
            data = {
                "appid": appid,
                "name": name,
                "header": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
                "installDir": "",
                "notes": "示例配置：补丁地址为占位符，请替换为你自己持有的地址。",
                "patches": [
                    {
                        "id": pid,
                        "name": pname,
                        "category": cat,
                        "type": ptype,
                        "url": url,
                        "localFile": "",
                        "version": "1.0",
                        "description": "占位示例，替换 url 后即可使用。",
                        "target": "",
                        "archiveFormat": "auto",
                        "stripRoot": True,
                        "backup": True,
                    }
                    for pid, pname, cat, ptype, url in patches
                ],
            }
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            created.append(path)
        return created


def iter_patches(games: list[GameConfig]) -> list[PatchEntry]:
    return [p for g in games for p in g.patches]
