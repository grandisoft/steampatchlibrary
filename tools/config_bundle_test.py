"""配置包（导出 / 导入 / 补丁去重）离线回归测试。

运行： QT_QPA_PLATFORM=offscreen python tools/config_bundle_test.py
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import config_bundle as cb  # noqa: E402
from src.config_store import ConfigStore  # noqa: E402
from src.proc import silent_kwargs  # noqa: E402

PASS = 0


def check(label: str, condition: bool) -> None:
    global PASS
    if not condition:
        raise AssertionError(f"FAIL: {label}")
    PASS += 1
    print(f"  [ok] {label}")


def game(appid: str, name: str, patches: list[dict], **extra) -> dict:
    data = {
        "appid": appid,
        "name": name,
        "header": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
        "patches": patches,
    }
    data.update(extra)
    return data


def patch(pid: str, name: str, url: str, **extra) -> dict:
    data = {
        "id": pid, "name": name, "category": "language", "type": "archive",
        "url": url, "version": "1.0", "stripRoot": True, "backup": True,
    }
    data.update(extra)
    return data


def payload(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def make_zip(entries: dict[str, bytes], work: Path, name: str = "bundle.zip") -> Path:
    path = work / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for key, value in entries.items():
            zf.writestr(key, value)
    return path


def make_targz(entries: dict[str, bytes], work: Path) -> Path:
    path = work / "bundle.tar.gz"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for key, value in entries.items():
            info = tarfile.TarInfo(key)
            info.size = len(value)
            tf.addfile(info, io.BytesIO(value))
    path.write_bytes(buf.getvalue())
    return path


def main() -> int:
    from src.sevenzip import find_7zip  # noqa: E402

    with tempfile.TemporaryDirectory(prefix="spl-bundle-test-") as td:
        work = Path(td)
        cfg = work / "config"
        cfg.mkdir()
        bundle_dir = work / "out"
        bundle_dir.mkdir()

        # ---------------------------------------------------------- 造配置
        p1 = patch("hk-zh", "简体中文语言包", "https://example.com/hk-zh.zip")
        p2 = patch("hk-voice", "日语语音包", "https://example.com/hk-voice.7z",
                   category="other")
        local_game = game("367520", "Hollow Knight 本机版", [p1, p2], notes="本机备注，不能被覆盖")
        (cfg / "367520.json").write_bytes(payload(local_game))
        (cfg / "413150.json").write_bytes(payload(game(
            "413150", "Stardew Valley",
            [patch("sv-zh", "简体中文", "https://example.com/sv-zh.zip")]
        )))
        # 模板 / 说明不能被导出
        (cfg / "_template.json").write_bytes(payload(game("999999", "模板", [])))
        (cfg / "README.md").write_text("not a config", encoding="utf-8")

        # ---------------------------------------------------------- 导出
        exported = bundle_dir / "my-configs.zip"
        res = cb.export_bundle(cfg, exported, app_version="1.1.7-test")
        check("导出成功且游戏数正确", res.games == 2 and res.patches == 3)
        check("导出文件大小非零", res.size > 0 and exported.is_file())
        with zipfile.ZipFile(exported) as zf:
            names = zf.namelist()
            manifest = json.loads(zf.read(cb.MANIFEST_NAME))
        check("包内是 config/<APPID>.json + manifest",
              sorted(names) == ["config/367520.json", "config/413150.json", cb.MANIFEST_NAME])
        check("manifest 格式与版本正确",
              manifest["format"] == cb.BUNDLE_FORMAT
              and manifest["formatVersion"] == cb.FORMAT_VERSION
              and manifest["appVersion"] == "1.1.7-test"
              and manifest["games"] == 2 and manifest["patches"] == 3)
        check("导出内容与本机配置字节一致",
              zipfile.ZipFile(exported).read("config/367520.json")
              == (cfg / "367520.json").read_bytes())
        check("模板与非 JSON 文件不导出",
              "_template.json" not in " ".join(names) and "README.md" not in " ".join(names))
        try:
            cb.export_bundle(cfg, work / "wrong.7z")
        except cb.BundleError:
            check("导出拒绝非 zip 目标", True)
        else:
            check("导出拒绝非 zip 目标", False)

        # ---------------------------------------------------------- 读到空目录
        empty = work / "fresh" / "config"
        r1 = cb.import_bundle(exported, empty)
        check("全新导入新增 2 款游戏 / 3 个补丁",
              r1.added_games == 2 and r1.added_patches == 3
              and r1.skipped_patches == 0 and r1.changed)
        check("全新导入无错误、无需备份",
              not r1.errors and not r1.invalid_files and r1.backup_dir is None)
        check("导入后能被 ConfigStore 正确加载",
              len(ConfigStore(empty).reload().games) == 2)

        # ---------------------------------------------------------- 重复导入
        before = {p.name: p.read_bytes() for p in empty.glob("*.json")}
        r2 = cb.import_bundle(exported, empty)
        check("重复导入全部跳过已有补丁",
              r2.skipped_patches == 3 and r2.added_patches == 0
              and not r2.changed and r2.added_games == 0)
        check("重复导入不改动磁盘文件",
              before == {p.name: p.read_bytes() for p in empty.glob("*.json")})
        check("summary 明确说明没有新增", "都已存在" in r2.summary())

        # ---------------------------------------------------------- 合并 + 去重
        p_dup_id = patch("hk-zh", "名字改了", "https://another.example.com/other.zip")
        p_dup_url = patch("new-id-1", "换个名字", "http://example.com/hk-voice.7z/")
        p_dup_alt = patch("new-id-2", "备用地址命中", "https://example.com/unused.zip",
                          altUrls=["https://example.com/hk-zh.zip"])
        p_dup_name = patch("new-id-3", "简体中文语言包", "https://example.com/totally-new.zip")
        p_new = patch("hk-fix", "高清修复补丁", "https://example.com/hk-fix.zip",
                      category="other")
        mixed = make_zip({
            "config/367520.json": payload(game(
                "367520", "包里的名字，不该覆盖本机",
                [p_dup_id, p_dup_url, p_dup_alt, p_dup_name, p_new, dict(p_new)],
                notes="包里的备注",
            )),
            # 同一 APPID 在包里再出现一次：应被合并而不是重复写
            "extra/367520.json": payload(game("367520", "重复文件", [dict(p_new)])),
            "1234567.json": payload(game("1234567", "全新游戏", [
                patch("new-game-zh", "汉化补丁", "https://example.com/new-game.zip")
            ], r18=True)),
        }, work, "mixed.zip")
        r3 = cb.import_bundle(mixed, empty)
        check("id / url / altUrls / 名称 四种重复都能跳过", r3.skipped_patches == 6)
        check("同一 APPID 追加新补丁且包内自身去重",
              r3.added_patches == 2 and r3.merged_games == 1 and r3.added_games == 1)
        merged = json.loads((empty / "367520.json").read_text(encoding="utf-8"))
        check("已有补丁保持原样且新补丁追加在后面",
              len(merged["patches"]) == 3 and merged["patches"][0]["id"] == "hk-zh"
              and merged["patches"][1]["id"] == "hk-voice"
              and merged["patches"][-1]["id"] == "hk-fix")
        check("游戏级字段保留本机值",
              merged["name"] == "Hollow Knight 本机版" and merged["notes"] == "本机备注，不能被覆盖")
        check("新配置按包里的字段写入", json.loads(
            (empty / "1234567.json").read_text(encoding="utf-8"))["r18"] is True)
        check("被修改的原配置有备份且内容一致",
              r3.backup_dir is not None
              and (r3.backup_dir / "367520.json").is_file()
              and json.loads((r3.backup_dir / "367520.json").read_text(encoding="utf-8"))
              == local_game)
        check("备份目录不会被 ConfigStore 当成配置",
              len(ConfigStore(empty).reload().games) == 3
              and not ConfigStore(empty).reload().errors)

        # ---------------------------------------------------------- 非法 / 安全
        bad = make_zip({
            "manifest.json": b"{}",
            "README.md": b"ignore me",
            "_template.json": payload(game("888888", "模板", [])),
            "__MACOSX/._367520.json": b"resource fork",
            "bad.json": b"not a config name",
            "999999.json": b"{ broken json",
            "888888.json": payload(game("888888", "非法字段", [
                {"id": "x", "name": "x", "url": "ftp://not-http"}
            ])),
            "../../777777.json": payload(game("777777", "路径穿越", [
                patch("traversal", "穿越补丁", "https://example.com/t.zip")
            ])),
            # appid 与文件名不一致：应以文件名为准
            "555555.json": payload(game("666666", "写错 appid", [
                patch("fix-id", "修正 appid", "https://example.com/fix.zip")
            ])),
        }, work, "bad.zip")
        outside_before = sorted(p.name for p in work.iterdir())
        r4 = cb.import_bundle(bad, empty)
        check("非法 JSON / 非法字段被跳过并计数",
              r4.invalid_files == 2 and len(r4.errors) == 2)
        check("manifest / 模板 / 非数字文件名一律忽略",
              not (empty / "888888.json").exists()
              and not (empty / "bad.json").exists())
        check("路径穿越条目只按文件名落到 config/，不写出去",
              (empty / "777777.json").is_file()
              and sorted(p.name for p in work.iterdir()) == outside_before)
        check("appid 与文件名不一致时以文件名纠正",
              json.loads((empty / "555555.json").read_text(encoding="utf-8"))["appid"] == "555555")
        check("合法条目仍被正常导入",
              r4.added_games == 2 and r4.added_patches == 2)

        # ---------------------------------------------------------- 体积防护
        huge = make_zip({"1000000.json": b"x" * (cb.MAX_FILE_BYTES + 1)}, work, "huge.zip")
        try:
            cb.import_bundle(huge, empty)
        except cb.BundleError as exc:
            check("超大配置文件被拒绝", "MB" in str(exc))
        else:
            check("超大配置文件被拒绝", False)
        check("拒绝后未产生坏配置", not (empty / "1000000.json").exists())

        # ---------------------------------------------------------- 其它格式
        single = work / "222222.json"
        single.write_bytes(payload(game("222222", "单份 JSON", [
            patch("single", "单文件补丁", "https://example.com/single.zip")
        ])))
        r5 = cb.import_bundle(single, empty)
        check("单份 JSON 也能导入", r5.added_games == 1 and r5.added_patches == 1)

        tgz = make_targz({"nested/config/333333.json": payload(game(
            "333333", "tar.gz 配置", [
                patch("tgz", "tar.gz 补丁", "https://example.com/tgz.zip")
            ]))}, work)
        r6 = cb.import_bundle(tgz, empty)
        check("tar.gz 任意层级目录里的配置可导入",
              r6.added_games == 1 and r6.added_patches == 1)

        # 用真实 7-Zip 造一个 7z 包再导入（没有 7-Zip 时跳过这一项）
        exe = find_7zip()
        # Linux 上 assets/bin/7z.exe 是 Windows 二进制，直接执行会 EACCES；
        # 只有 Windows 原生 exe，或 PATH 上的 7z/7zzs 才拿来跑打包断言。
        can_run = exe is not None and (os.name == "nt" or exe.suffix.lower() != ".exe")
        if can_run:
            src = work / "sevenzip_src"
            (src / "config").mkdir(parents=True, exist_ok=True)
            (src / "config" / "444444.json").write_bytes(payload(game(
                "444444", "7z 配置", [
                    patch("7z", "7z 补丁", "https://example.com/7z.zip")
                ])))
            archive = work / "bundle.7z"
            proc = subprocess.run(
                [str(exe), "a", "-y", "-bd", "-bso0", "-bsp0", str(archive),
                 str(src / "config")],
                cwd=str(exe.parent), capture_output=True, text=True,
                errors="replace", timeout=120, **silent_kwargs(),
            )
            if proc.returncode == 0 and archive.is_file():
                r7 = cb.import_bundle(archive, empty)
                check("7z 配置包可导入", r7.added_games == 1 and r7.added_patches == 1)
            else:
                print("  [skip] 7-Zip 打包失败，跳过 7z 导入断言")
        else:
            print("  [skip] 未找到 7-Zip，跳过 7z 导入断言")

        try:
            cb.import_bundle(work / "unsupported.exe", empty)
        except cb.BundleError as exc:
            check("不支持的格式给出明确提示", "不支持" in str(exc))
        else:
            check("不支持的格式给出明确提示", False)
        try:
            cb.import_bundle(work / "missing.zip", empty)
        except cb.BundleError as exc:
            check("文件不存在给出明确提示", "找不到" in str(exc))
        else:
            check("文件不存在给出明确提示", False)

        # ---------------------------------------------------------- 往返
        roundtrip = work / "roundtrip.zip"
        local_count = len(ConfigStore(empty).reload().games)
        patch_count = sum(
            len(json.loads(p.read_text(encoding="utf-8")).get("patches") or [])
            for p in empty.glob("*.json")
        )
        again = cb.export_bundle(empty, roundtrip)
        check("导入结果可再次导出",
              again.games == local_count and again.patches == patch_count)
        r8 = cb.import_bundle(roundtrip, empty)
        check("自己的导出包再导入不会让补丁翻倍",
              not r8.changed and r8.skipped_patches == patch_count
              and r8.added_patches == 0)

        # ---------------------------------------------------------- UI 接线
        from unittest import mock  # noqa: E402
        from PySide6.QtWidgets import QApplication  # noqa: E402
        from src.ui.settings_dialog import SettingsDialog  # noqa: E402
        app = QApplication.instance() or QApplication(sys.argv)
        called: list[str] = []
        dialog = SettingsDialog(work, None, tools={
            "import_bundle": lambda: called.append("import"),
            "export_bundle": lambda: called.append("export"),
        })
        check("设置里有导入 / 导出两个按钮",
              "import_bundle" in dialog.tool_buttons and "export_bundle" in dialog.tool_buttons
              and dialog.tool_buttons["import_bundle"].text() == "导入配置包"
              and dialog.tool_buttons["export_bundle"].text() == "导出配置包")
        check("导入 / 导出会先关设置再弹文件框",
              {"import_bundle", "export_bundle"} <= dialog._CLOSE_FIRST)
        check("同步停用时手动同步入口仍隐藏",
              "sync_repo" not in dialog.tool_buttons)
        # 点击按钮 → 先关设置 → 调度对应回调（用 side_effect 同步跑掉 QTimer.singleShot）
        with mock.patch("src.ui.settings_dialog.QTimer.singleShot",
                        side_effect=lambda _ms, fn: fn()):
            dialog.tool_buttons["import_bundle"].click()
            dialog.tool_buttons["export_bundle"].click()
        check("两个按钮各自接到主窗口注入的回调",
              called == ["import", "export"])
        dialog.deleteLater()
        app.processEvents()

    print(f"\n全部通过：{PASS} 项断言")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
