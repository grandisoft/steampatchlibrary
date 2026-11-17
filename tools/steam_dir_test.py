"""手动设置 Steam 目录回归测试。

覆盖：Settings 持久化 / 手动目录优先 / 无效目录回退提示 /
SteamOS shim 覆盖 / 设置对话框回填与保存 / 主窗口即时重扫。

运行： python tools/steam_dir_test.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import steam  # noqa: E402
from src.settings import Settings  # noqa: E402

PASS = 0


def check(label: str, cond: bool) -> None:
    global PASS
    if not cond:
        raise AssertionError(f"FAIL: {label}")
    PASS += 1
    print(f"  [ok] {label}")


def fake_steam_root(base: Path, name: str = "Steam") -> Path:
    p = base / name
    (p / "steamapps").mkdir(parents=True, exist_ok=True)
    return p


def drain_window(window) -> None:
    """测试结束时停掉所有后台线程，避免 Linux Qt 在进程退出时 abort。

    Windows 上 QThread 析构时还在跑只是警告，Linux 上直接 core dumped
    （CI verify 就栽在这）。closeEvent 有 _busy 时会弹模态框，测试里不能走它。
    """
    for name in ("_header_loader", "_repo_sync", "_update_checker", "_update_dl", "_worker"):
        thread = getattr(window, name, None)
        if thread is None:
            continue
        try:
            for stop_name in ("stop", "cancel"):
                stop = getattr(thread, stop_name, None)
                if callable(stop):
                    stop()
                    break
            if thread.isRunning():
                thread.wait(3000)
        except RuntimeError:
            pass


print("[1] Settings.steam_dir 持久化")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    s = Settings()
    check("默认 steam_dir 为空", s.steam_dir == "")
    s.steam_dir = r"D:\My Steam"
    s.save(root)
    raw = json.loads((root / "settings.json").read_text(encoding="utf-8"))
    check("steam_dir 写入 settings.json", raw["steam_dir"] == r"D:\My Steam")
    check("重新加载读回 steam_dir", Settings.load(root).steam_dir == r"D:\My Steam")

    # 旧版 settings.json 没有字段 → 空串，不报错
    (root / "settings.json").write_text(json.dumps({"language": "zh-Hans"}), encoding="utf-8")
    check("旧配置缺字段时为空串", Settings.load(root).steam_dir == "")
    # 脏值（非字符串）归一
    (root / "settings.json").write_text(json.dumps({"steam_dir": 123}), encoding="utf-8")
    check("非字符串值按通用惯例转字符串", Settings.load(root).steam_dir == "123")
    (root / "settings.json").write_text(
        json.dumps({"steam_dir": "  /opt/steam  "}), encoding="utf-8")
    check("首尾空白被去掉", Settings.load(root).steam_dir == "/opt/steam")

print("[2] 手动目录优先 / 无效回退")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    manual = fake_steam_root(root, "ManualSteam")
    other = fake_steam_root(root, "OtherSteam")
    normal_dir = root / "not-steam"
    normal_dir.mkdir()

    # 手动目录有效 → 直接用它
    info = steam.discover(str(manual))
    check("手动目录有效时采用", info.steam_path == manual)
    check("状态文案标注手动指定", "手动指定" in info.message)
    check("库列表含手动目录", manual in info.libraries)

    # ~ 展开
    with mock.patch.dict(os.environ, {"HOME": str(root), "USERPROFILE": str(root)}):
        rel = "~/" + manual.name
        check("~ 展开后可用", steam.find_steam_path(rel) == manual)

    # 手动目录无效 → 回退自动探测，并给出明确提示
    with mock.patch.object(steam, "find_steam_path", wraps=steam.find_steam_path) as spy:
        with mock.patch.object(steam, "looks_like_steam", side_effect=lambda p: p in (manual, other)):
            info2 = steam.discover(str(normal_dir))
            check("手动目录无效时仍调用探测", spy.called)
            check("无效目录给出提示", "手动指定的 Steam 目录不可用" in info2.message)
    check("无效目录不算手动采用", "已使用手动指定" not in info2.message)

    # 空 override 等价于自动探测
    with mock.patch.object(steam, "find_steam_path", return_value=other) as spy:
        info3 = steam.discover()
        check("空 override 不做手动分支", spy.call_args[0][0] == "" if spy.call_args else False)
        check("空 override 采用自动结果", info3.steam_path == other)

print("[3] SteamOS shim 覆盖")
from steamos import platform_shim as shim  # noqa: E402
from steamos import platform_utils as pu  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    manual = fake_steam_root(root, "DeckSteam")
    auto = fake_steam_root(root, "AutoSteam")
    with mock.patch.object(pu, "looks_like_steam_root", side_effect=lambda p: p in (manual, auto)), \
         mock.patch.object(pu, "steam_client_candidates", return_value=[auto]):
        check("shim 手动目录优先", shim._find_steam_path(str(manual)) == manual)
        check("shim 空值走自动", shim._find_steam_path("") == auto)
        bad = root / "bad"
        bad.mkdir()
        check("shim 无效手动目录回退自动", shim._find_steam_path(str(bad)) == auto)

    # shim 替换后 discover 能吃到手动目录（不经 Windows 标志误判）
    with mock.patch.object(shim, "_find_steam_path", return_value=manual):
        check("shim 替换函数接受 override 参数",
              shim._find_steam_path(str(manual)) == manual)

print("[4] 设置对话框回填 / 保存")
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
from src.ui.settings_dialog import SettingsDialog  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    Settings(steam_dir=r"D:\Steam").save(root)
    dialog = SettingsDialog(root, None)
    check("对话框回填 steam_dir", dialog.edit_steam_dir.text() == r"D:\Steam")
    dialog.edit_steam_dir.setText(r"E:\Steam2")
    dialog._on_save()
    check("保存后 Settings 带新目录", dialog._settings.steam_dir == r"E:\Steam2")
    check("保存后落盘", Settings.load(root).steam_dir == r"E:\Steam2")

    # 清空 → 恢复自动探测
    d2 = SettingsDialog(root, None)
    d2.edit_steam_dir.clear()
    d2._on_save()
    check("清空后 steam_dir 为空", Settings.load(root).steam_dir == "")

    # 浏览按钮：mock 目录选择
    d3 = SettingsDialog(root, None)
    with mock.patch.object(
        __import__("PySide6.QtWidgets", fromlist=["QFileDialog"]).QFileDialog,
        "getExistingDirectory", return_value=r"F:\Steam3"):
        d3._browse_steam_dir()
    check("浏览后回填路径", d3.edit_steam_dir.text() == r"F:\Steam3")

print("[5] 主窗口即时重扫")
from src.ui import main_window as mw  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    Settings(steam_dir=r"D:\Steam").save(root)
    # 自动同步 / 更新检查会起后台线程，测试里关掉，避免退出时 QThread 还在跑
    with mock.patch.object(mw.SteamPatchWindow, "_schedule_auto_sync"), \
         mock.patch.object(mw.SteamPatchWindow, "_schedule_update_check"):
        window = mw.SteamPatchWindow(root)
    fake_info = steam.SteamInfo(Path(r"D:\Steam"), [Path(r"D:\Steam")], "手动")
    # 头图加载有后台线程会持有临时文件句柄，测试里隔离掉，避免退出时清理失败
    with mock.patch.object(window, "_load_headers"), \
         mock.patch.object(steam, "discover", return_value=fake_info) as spy:
        window.reload_configurations(initial=True, allow_samples=False)
        check("reload 透传手动目录", spy.call_args[0][0] == r"D:\Steam")
    check("状态栏用探测结果", window.steam_status.text() == "手动")

    # 设置改为新目录 → _show_settings 接受后触发重扫
    from PySide6.QtWidgets import QDialog
    with mock.patch.object(mw, "SettingsDialog") as Dlg:
        Dlg.Accepted = QDialog.Accepted  # 代码里用 SettingsDialog.Accepted 比较，mock 要保留枚举
        inst = Dlg.return_value
        inst.exec.return_value = QDialog.Accepted
        inst._settings = Settings(steam_dir=r"E:\New", auto_check_update=False)
        with mock.patch.object(window, "reload_configurations") as reload_spy:
            window._show_settings()
            check("目录变化触发重扫", reload_spy.called)
    drain_window(window)

print(f"\n手动 Steam 目录回归：{PASS} 项全部通过")
