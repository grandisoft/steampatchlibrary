"""SteamOS 数据目录播种（config/assets 按版本同步）回归测试。

背景：AppImage 的 config 必须复制到可写数据目录，早期实现「非空就跳过」，
升级 AppImage 后配置库永远停在首次安装那一版（用户看到「只有 N 款游戏」）。
本测试盯住新的同步语义：

  1. 首次同步：全部补齐、写版本标记；
  2. 同版本：整段跳过、不动文件；
  3. 版本变化：新增文件补上、内容有变的覆盖、用户自建文件保留；
  4. 覆盖前备份到 backups/config-sync-<原版本>/；
  5. 嵌套目录（assets/sponsor）一并同步；
  6. 不留临时文件；读不到版本号时每次都核对（不退化成跳过）；
  7. 写入失败只记 errors、不抛异常，且不写版本标记（下次重试）。

运行： python tools/seed_sync_test.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from steamos import seed  # noqa: E402

PASS = 0


def check(label: str, cond: bool) -> None:
    global PASS
    if not cond:
        raise AssertionError(f"FAIL: {label}")
    PASS += 1
    print(f"  [ok] {label}")


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def make_bundle(base: Path, version: str, count: int) -> Path:
    """造一个模拟 AppImage 的种子目录：<bundle>/config/<appid>.json + assets。"""
    bundle = base / f"bundle-{version}"
    (bundle / "config").mkdir(parents=True, exist_ok=True)
    for i in range(count):
        write_json(bundle / "config" / f"{1000 + i}.json", {"appid": str(1000 + i)})
    write_json(bundle / "config" / "_template.json", {"note": f"v{version}"})
    (bundle / "assets" / "sponsor").mkdir(parents=True, exist_ok=True)
    (bundle / "assets" / "icon.png").write_bytes(b"icon-" + version.encode())
    (bundle / "assets" / "sponsor" / "wechat.png").write_bytes(b"qr-" + version.encode())
    return bundle


def count_configs(path: Path) -> int:
    if not path.is_dir():
        return 0
    return sum(1 for p in path.glob("*.json") if p.stem.isdigit())


def leftovers(path: Path) -> list[str]:
    return [p.name for p in path.rglob("*") if p.name.endswith(".seedtmp")
            or p.name.startswith(".seed-")]


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = base / "data"
        bundle = make_bundle(base, "1.2.0", 5)

        print("首次播种：")
        stats = seed.sync_seed(root, bundle, "1.2.0", logger=lambda _m: None)
        check("首次不算跳过", stats["skipped"] is False)
        check("5 份配置 + 模板全部就位", count_configs(root / "config") == 5)
        check("copied 计数正确（含 assets 两个文件）", stats["copied"] == 8)
        check("版本标记写入", seed.read_seeded_version(root) == "1.2.0")
        check("嵌套 sponsor 目录同步", (root / "assets/sponsor/wechat.png").is_file())
        check("首次没有产生备份", not (root / "backups" / "config-sync-unknown").exists())
        check("没有临时文件残留", leftovers(root) == [])

        print("同版本再启动：")
        before = {p.name: p.stat().st_mtime for p in (root / "config").glob("*.json")}
        time.sleep(0.01)
        stats = seed.sync_seed(root, bundle, "1.2.0", logger=lambda _m: None)
        after = {p.name: p.stat().st_mtime for p in (root / "config").glob("*.json")}
        check("整段跳过", stats["skipped"] is True)
        check("文件一个没动", stats["copied"] == 0 and stats["updated"] == 0)
        check("mtime 未变", before == after)

        print("用户自建配置不被删除：")
        user_file = root / "config" / "999999.json"
        write_json(user_file, {"appid": "999999", "name": "自己加的"})

        print("版本变化（1.2.0 → 1.3.0）：")
        bundle2 = make_bundle(base, "1.3.0", 8)
        # 让包内 1000.json 内容变化
        write_json(bundle2 / "config" / "1000.json", {"appid": "1000", "name": "改过的"})
        # 包内模板也要改，模拟说明更新
        write_json(bundle2 / "config" / "_template.json", {"note": "v1.3.0"})
        stats = seed.sync_seed(root, bundle2, "1.3.0", logger=lambda _m: None)
        check("版本变化不跳过", stats["skipped"] is False)
        check("新增 3 份配置补齐（8 份包内 + 1 份用户自建 = 9）",
              count_configs(root / "config") == 9)
        check("updated 计数至少 2（1000.json + 模板）", stats["updated"] >= 2)
        check("改动已写入", json.loads((root / "config/1000.json").read_text("utf-8"))["name"]
              == "改过的")
        check("用户自建配置保留", user_file.is_file())
        check("版本标记更新", seed.read_seeded_version(root) == "1.3.0")
        backup = root / "backups" / "config-sync-1.2.0" / "config" / "1000.json"
        check("覆盖前备份了旧文件", backup.is_file())
        check("备份里是旧内容",
              "name" not in json.loads(backup.read_text("utf-8")))
        check("备份张数 == updated 里配置的那部分", stats["backed_up"] >= 2)
        check("assets 也随版本更新",
              (root / "assets/sponsor/wechat.png").read_bytes() == b"qr-1.3.0")
        check("仍然没有临时文件残留", leftovers(root) == [])

        print("版本号读不到（源码运行）时每次核对：")
        stats = seed.sync_seed(root, bundle2, "", logger=lambda _m: None)
        check("空版本不跳过", stats["skipped"] is False)
        check("内容已是最新则不重复拷贝", stats["copied"] == 0 and stats["updated"] == 0)

        print("数据目录被清空时重播种：")
        for item in (root / "config").iterdir():
            item.unlink()
        stats = seed.sync_seed(root, bundle2, "1.3.0", logger=lambda _m: None)
        check("同版本但配置为空 → 不跳过", stats["skipped"] is False)
        check("配置补回来了", count_configs(root / "config") == 8)

        print("已应用更新的仅配置包时不被旧包覆盖：")
        check("_fixN 与正式版本比大小正确",
              seed._config_ahead("1.3.0_fix2", "1.3.0")
              and not seed._config_ahead("1.3.0", "1.3.0")
              and not seed._config_ahead("1.2.0_fix2", "1.3.0")
              and not seed._config_ahead("1.3.0_fix1", "1.3.0_fix2")
              and seed._config_ahead("1.3.1", "1.3.0_fix9")
              and not seed._config_ahead("", "1.3.0"))
        write_json(root / "cache" / "config_version.json", {"version": "1.3.0_fix2"})
        write_json(root / "config" / "1000.json",
                   {"appid": "1000", "name": "配置包改的"})
        (root / "config" / "1005.json").unlink()      # 制造一个缺失文件
        (root / seed.SEED_MARKER).unlink()            # 标记丢了，同步会照常跑
        stats = seed.sync_seed(root, bundle2, "1.3.0", logger=lambda _m: None)
        check("读得到已应用的配置包版本",
              seed.read_config_version(root) == "1.3.0_fix2")
        check("旧安装包不覆盖已有配置",
              json.loads((root / "config/1000.json").read_text("utf-8"))["name"]
              == "配置包改的")
        check("被保住的配置计入 stale", stats["stale"] >= 1)
        check("缺失的配置仍然补齐", (root / "config" / "1005.json").is_file())
        check("同步后照样写版本标记", seed.read_seeded_version(root) == "1.3.0")

        print("包内目录缺失：")
        empty = base / "empty-bundle"
        empty.mkdir()
        stats = seed.sync_seed(base / "data2", empty, "1.3.0", logger=lambda _m: None)
        check("不抛异常", isinstance(stats, dict))
        check("没有可同步的文件", stats["copied"] == 0 and stats["updated"] == 0)

        print("写入失败只记录不抛：")
        broken = base / "broken"
        (broken / "config").mkdir(parents=True, exist_ok=True)
        # 用一个同名目录占住 1001.json，copy 时必然失败
        (broken / "config" / "1001.json").mkdir()
        stats = seed.sync_seed(broken, bundle2, "2.0.0", logger=lambda _m: None)
        check("错误被收集", len(stats["errors"]) == 1)
        check("其它文件照常同步", count_configs(broken / "config") >= 7)
        check("有错误就不写版本标记", seed.read_seeded_version(broken) == "")

    print(f"\n全部通过：{PASS} 项")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
