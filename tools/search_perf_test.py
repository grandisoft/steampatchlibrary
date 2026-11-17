"""Deck 假死 / 输入法回归测试。

根因：搜索框每敲一字就全量重扫整库 + 重建控件，主线程被占满 →
表现为「假死」，输入法候选框也因事件循环卡住而起不来。
修复：textChanged 防抖 + 搜索文本缓存 + 批量 setVisible 冻结布局；
输入法模块在 Qt 预处理时保守兜底（探测到插件才设，不覆盖用户设置）。

运行： python tools/search_perf_test.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

from src.ui.main_window import SEARCH_DEBOUNCE_MS, SteamPatchWindow  # noqa: E402
from steamos.ui import linux_profile as lp  # noqa: E402

PASS = 0


def check(label: str, cond: bool) -> None:
    global PASS
    if not cond:
        raise AssertionError(f"FAIL: {label}")
    PASS += 1
    print(f"  [ok] {label}")


def drain_window(window) -> None:
    """停掉窗口的后台线程再退出；Linux Qt 上 QThread 未停就析构会 abort。"""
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


def make_window(root: Path):
    """建窗口时关掉自动同步 / 更新检查，避免测试里起后台线程。"""
    with mock.patch.object(SteamPatchWindow, "_schedule_auto_sync"), \
         mock.patch.object(SteamPatchWindow, "_schedule_update_check"):
        return SteamPatchWindow(root)


print("[1] 搜索框防抖接线")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    w = make_window(root)
    check("搜索定时器存在且单次触发", w._search_timer.isSingleShot())
    check("防抖间隔合理（100~400ms）", 100 <= SEARCH_DEBOUNCE_MS <= 400)

    calls = []
    with mock.patch.object(w, "_apply_filter", side_effect=lambda t: calls.append(t)):
        w.search_box.setText("a")
        w.search_box.setText("ab")
        w.search_box.setText("abc")
        # 连打期间防抖计时器还在跑，不应立即触发过滤
        check("连打时不逐字过滤", calls == [])
        w._search_timer.stop()  # 模拟停手后超时
        w._apply_debounced_search()
        check("停手后才过滤一次", calls == ["abc"])

    # 非输入触发的路径（分类切换 / 懒加载补齐）仍直接调用 _apply_filter，
    # 不受防抖影响——确认 _apply_filter 本身没被改成私有延迟版
    check("_apply_filter 仍可直接调用", callable(w._apply_filter))
    drain_window(w)

print("[2] 搜索文本缓存")
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    w = make_window(root)
    check("初始缓存为空", w._search_cache == {})
    # 造两款游戏
    from src.models import GameConfig
    def game(appid, name, pname):
        return GameConfig.from_dict({
            "appid": appid, "name": name,
            "patches": [{"id": "p", "name": pname, "type": "archive",
                         "category": "language", "url": "https://x/a.7z"}],
        }, Path(f"config/{appid}.json"))
    w.games = [game("1", "Alpha", "汉化包"), game("2", "Beta", "修复包")]
    w._search_cache.clear()
    w._search_cache_mode = ""

    t1 = w._game_search_text(w.games[0])
    check("缓存写入按 appid", "1" in w._search_cache)
    t2 = w._game_search_text(w.games[0])
    check("二次取用不重建（同一对象）", t1 is t2)
    check("缓存内容含名称与补丁名", "alpha" in t1 and "汉化包" in t1)

    # 内容档切换 → 缓存失效
    w._content_mode = "all"
    w._game_search_text(w.games[0])
    check("档位切换触发缓存重建", w._search_cache_mode == "all")

    # 搜索命中判断仍正确
    check("命中游戏名", w._game_matches(w.games[0], "alpha"))
    check("命中补丁名", w._game_matches(w.games[1], "修复"))
    check("不命中返回 False", not w._game_matches(w.games[0], "zzzz"))
    drain_window(w)

print("[3] 批量 setVisible 冻结布局")
with tempfile.TemporaryDirectory() as tmp:
    w = make_window(Path(tmp))
    # 检查源码层面的包裹（运行时 mock list_host 的 setUpdatesEnabled）
    events = []
    host = mock.MagicMock()
    w.list_host = host
    w.games = []
    w._search_cache.clear()
    w._search_cache_mode = ""
    w._apply_filter("")
    calls = [c.args[0] for c in host.setUpdatesEnabled.call_args_list]
    check("过滤时先关后开更新", calls == [False, True])
    drain_window(w)

print("[4] 输入法模块探测与兜底")
profile = lp.LinuxProfile(
    distro="steamos", distro_family="arch", is_steamos=True, session="game",
    display_server="wayland", desktop_env="gamescope", packaging="appimage",
    readonly_root=True, width=1280, height=800, scale=1.0,
    touch_first=True, needs_fullscreen=True, qt_platform="")

# 探测函数：插件存在才返回
with mock.patch.object(lp.Path, "is_file", side_effect=lambda: False):
    check("没有插件时返回空", lp._detect_qt_input_method() == "")
with mock.patch.object(lp.Path, "is_file", side_effect=lambda: True):
    check("fcitx 插件优先", lp._detect_qt_input_method() == "fcitx")

os.environ.pop("QT_IM_MODULE", None)
try:
    with mock.patch.object(lp, "_detect_qt_input_method", return_value="fcitx"):
        lp.preconfigure_qt(profile)
        check("未设置时兜底 fcitx", os.environ.get("QT_IM_MODULE") == "fcitx")
    os.environ["QT_IM_MODULE"] = "ibus"
    with mock.patch.object(lp, "_detect_qt_input_method", return_value="fcitx"):
        lp.preconfigure_qt(profile)
        check("尊重用户已有设置", os.environ.get("QT_IM_MODULE") == "ibus")
    os.environ.pop("QT_IM_MODULE", None)
    with mock.patch.object(lp, "_detect_qt_input_method", return_value=""):
        lp.preconfigure_qt(profile)
        check("探测不到时不乱设", "QT_IM_MODULE" not in os.environ)
finally:
    os.environ.pop("QT_IM_MODULE", None)

print(f"\nDeck 假死/输入法回归：{PASS} 项全部通过")
