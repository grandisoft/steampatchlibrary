"""patch.rename 回归：安装时把包内文件改名并落到 target，含越界防护。

无 Qt 依赖；用真实 zip 走 install_archive 全流程。
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.installer import InstallError, install_archive  # noqa: E402
from src.models import GameConfig, PatchEntry  # noqa: E402

PASS = 0


def check(label: str, ok: bool, detail: object = "") -> None:
    global PASS
    if not ok:
        raise AssertionError(f"FAIL: {label} {detail}")
    PASS += 1
    print(f"  [ok] {label}")


def make_patch(raw: dict) -> PatchEntry:
    game = GameConfig(appid="522880", name="PSYCHO-PASS: Mandatory Happiness", patches=[])
    patch = PatchEntry.from_dict(raw, 0)
    patch.id = "keylol-266022"
    patch.game = game
    return patch


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="sph_rename_", dir=ROOT / "cache"))
    try:
        game_dir = work / "game"
        game_dir.mkdir()
        cache = work / "cache"
        cache.mkdir()
        zip_path = work / "patch.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("romen - wmc.cpk", b"PATCHDATA" * 16)

        raw = json.loads((ROOT / "config" / "522880.json").read_text(encoding="utf-8"))
        patch = make_patch(raw["patches"][0])
        check("配置解析出 rename", patch.rename == {"romen - wmc.cpk": "romen.cpk"}, patch.rename)
        check("配置解析出 target", patch.target == "PSY_Data/StreamingAssets", patch.target)

        result = install_archive(patch, game_dir, zip_path, cache)
        dest = game_dir / "PSY_Data" / "StreamingAssets" / "romen.cpk"
        check("自动改名并落到指定目录", dest.is_file() and dest.read_bytes() == b"PATCHDATA" * 16)
        check("没有残留原文件名", not (game_dir / "PSY_Data" / "StreamingAssets" / "romen - wmc.cpk").exists())
        check("没有散落到游戏根目录", not (game_dir / "romen - wmc.cpk").exists())
        check("安装报告文件数", result.files_written == 1, result)

        # 再装一次（同名覆盖）→ 应有备份
        result2 = install_archive(patch, game_dir, zip_path, cache)
        check("覆盖旧文件有备份", result2.backup_dir is not None, result2)
        check("备份里是改名的路径",
              bool(result2.backup_dir and (result2.backup_dir / "romen.cpk").is_file()))

        # 越界 rename 目标：解析阶段就拒绝
        bad = dict(raw["patches"][0])
        bad["rename"] = {"romen - wmc.cpk": "../escape.cpk"}
        try:
            make_patch(bad)
        except ValueError as exc:
            check("拒绝 ../ 越界的 rename", "rename" in str(exc), exc)
        else:
            check("拒绝 ../ 越界的 rename", False, "没有抛错")

        # 绝对路径也拒绝
        bad2 = dict(raw["patches"][0])
        bad2["rename"] = {"romen - wmc.cpk": "C:/windows/evil.cpk"}
        try:
            make_patch(bad2)
        except ValueError as exc:
            check("拒绝绝对路径的 rename", "rename" in str(exc), exc)
        else:
            check("拒绝绝对路径的 rename", False, "没有抛错")

        # 分享串往返不丢字段
        from src.config_share import decode_share, encode_game  # noqa: E402
        blob = encode_game("522880", raw)
        back = decode_share(blob)
        check("分享串往返保留 rename",
              bool(back and back[0][1]["patches"][0].get("rename") == {"romen - wmc.cpk": "romen.cpk"}))
        print(f"\n全部通过：{PASS} 项")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
