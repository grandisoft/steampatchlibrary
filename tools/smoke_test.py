"""离屏冒烟测试：启动窗口、加载配置、渲染截图，用于验证 UI 不崩溃。

运行： QT_QPA_PLATFORM=offscreen python tools/smoke_test.py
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

from PySide6.QtGui import QFontDatabase, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from src.settings import (  # noqa: E402
    CONFIG_SYNC_PAUSED, MODE_ALL, MODE_GENERAL, Settings, config_sync_allowed,
)
from src.ui.main_window import SteamPatchWindow  # noqa: E402


def load_fonts() -> None:
    """offscreen 平台不带系统字体库，手工挂载以便截图能显示中文。"""
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("segoeui.ttf", "msyh.ttc", "msyhbd.ttc"):
        path = fonts / name
        if path.exists():
            QFontDatabase.addApplicationFont(str(path))


def main() -> int:
    app = QApplication(sys.argv)
    load_fonts()
    # 冒烟测试只跑来源链里的「本地」级，不发网络请求；远程回退由下方 mock 断言覆盖
    from src.ui import main_window as mw_module  # noqa: E402
    from src.ui.workers import HeaderLoader as RealHeaderLoader  # noqa: E402

    class LocalOnlyHeaderLoader(RealHeaderLoader):
        """冒烟里保持一次性批量加载本地头图，不启动常驻懒加载线程。"""

        def __init__(self, items, parent=None, proxies=None, **_kwargs):
            local_only = [
                (key, [c for c in plan if c.path is not None], dest)
                for key, plan, dest in items
            ]
            # 故意不转发 persistent，窗口截图仍按旧的一次性流程渲染
            super().__init__(local_only, parent, proxies)

    # 窗口启动会按 settings.json 进入某一档，先留档原始字节，测试结束原样还原
    settings_path = ROOT / "settings.json"
    backup_path = ROOT / ".workbuddy" / "_settings_backup.bin"
    # 上一轮要是中途崩了会把「冒烟专用设置」留在盘上，这里先按备份还原，
    # 免得一轮失败就永久改掉本机的自动同步 / 自动检查更新开关
    if backup_path.exists():
        settings_path.write_bytes(backup_path.read_bytes())
    original_settings = settings_path.read_bytes() if settings_path.exists() else None
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    if original_settings is not None:
        backup_path.write_bytes(original_settings)
    # 固定从简体启动：上一轮若停在繁体，下面的文案断言会认不出按钮
    _boot = Settings.load(ROOT)
    _boot.language = "zh-Hans"
    # 冒烟全程不联网：配置库同步已永久停用，这里仍显式关掉用户设置；
    # repo_sync 纯函数（索引解析 / 内容校验）由下方单元断言覆盖
    _boot.auto_sync_configs = False
    _boot.auto_check_update = False
    _boot.save(ROOT)

    with mock.patch.object(mw_module, "HeaderLoader", LocalOnlyHeaderLoader):
        window = SteamPatchWindow(ROOT)
    window.resize(1200, 780)
    window.show()

    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)

    # 懒加载：启动首屏只建前 20 项，其余等 10 秒后分批补；这里先验首屏再一次性建全，
    # 后面的断言都按整库检查。
    built = len(window.items)
    assert mw_module.INITIAL_LIST_ITEMS <= built < len(window.games), \
        f"首屏应只建前 {mw_module.INITIAL_LIST_ITEMS} 项左右，实际建了 {built} 项"
    print(f"首屏列表项：{built} / {len(window.games)}")
    window.materialize_list()
    assert len(window.items) == len(window.games), "补齐后列表项数应与游戏数一致"
    # Grandisoft 官方（绿勾）提供的补丁排在整库最前
    official = [g for g in window.games if g.official_patch_count > 0]
    assert official, "库里应有 Grandisoft 官方提供的补丁"
    assert window.games[:len(official)] == official, "官方提供的游戏应整体排在列表最前"
    assert window.games[len(official)].official_patch_count == 0, "官方项之后不该再夹官方项"
    for _ in range(3):
        app.processEvents()

    print("游戏数量:", len(window.games))
    print("选中 APPID:", window.current_appid)
    print("补丁卡片:", len(window.cards))
    for card in window.cards.values():
        button = card.install_button
        pos = button.mapToGlobal(button.rect().topLeft())
        print(f"安装按钮 [{card.patch.id}] 全局位置 x={pos.x()} y={pos.y()}，可见={button.isVisible()}")
        assert pos.x() + button.width() <= window.width(), "安装按钮被挤出窗口右侧"
        assert button.isVisible(), "安装按钮不可见"
    assert window._auto_sync_enabled is False, "关闭自动同步后窗口仍按开启处理"
    assert "[配置同步]" in window.log_view.toPlainText(), "关闭自动同步时应写一行日志说明"
    # 配置同步已永久停用：即使用户原本勾了，启动期也不该发起同步
    assert config_sync_allowed(user_enabled=True) is (not CONFIG_SYNC_PAUSED)
    # 网络层硬闸：连 manual=True 的历史代码路径也不放行
    assert config_sync_allowed(manual=True) is False, "配置随包分发后不应再放行任何同步调用"
    if CONFIG_SYNC_PAUSED:
        assert "已停用" in window.log_view.toPlainText(), "全局停用时日志应写明原因"
        assert mw_module.CONFIG_SYNC_PAUSED is True, "窗口模块应读到同一个停用开关"
    assert window._auto_update_enabled is False, "关闭自动检查更新后窗口仍按开启处理"
    assert "[更新] 设置里已关闭" in window.log_view.toPlainText(), "关闭检查更新时应写一行日志"
    print("Steam:", window.steam_info.message)
    print("配置目录文件:", [p.name for p in (ROOT / "config").glob("*.json")])
    print("日志:")
    print(window.log_view.toPlainText())

    out = ROOT / "assets" / "preview.png"
    window.grab().save(str(out), "PNG")
    print("截图:", out, out.stat().st_size, "bytes")

    from PySide6.QtWidgets import QPushButton, QWidget
    topbar = window.findChild(QWidget, "topbar")
    # 简繁开关的两个小按钮不算顶栏主按钮
    top_texts = [
        b.text() for b in topbar.findChildren(QPushButton)
        if b.objectName() not in ("langHans", "langHant")
    ]
    print("顶栏按钮:", top_texts)
    # 导入按钮改成了纯白 📥 图标，文字为空，靠图标兜底
    assert top_texts == ["", "设置", "关于"], \
        f"顶栏应是「📥 / 设置 / 关于」（📥 在设置左侧），实际 {top_texts}"
    assert window.btn_add_share.icon().isNull() is False, "「📥」图标缺失"
    assert window.btn_add_share.accessibleName() == "导入配置", "「📥」缺少无障碍名称"
    assert window.btn_add_share.toolTip().startswith("📥 导入配置"), \
        "「📥」缺少导入配置的说明"
    assert window.btn_share_game.toolTip() == "📤 分享配置", "详情区缺少分享按钮"
    assert window.btn_share_game.icon().isNull() is False, "分享按钮图标缺失"

    # 简繁开关：点「繁」→ 全库文案转繁体；点「简」→ 复原。跑完把 settings.json 还原，
    # 免得冒烟污染用户的实际设置。
    from src.ui.i18n import LANG_HANS, LANG_HANT
    saved_settings = Settings.load(window.root)
    lang_switch = topbar.findChild(QWidget, "langSwitch")
    assert lang_switch is not None, "顶栏缺少简繁开关"
    settings_btn = [b for b in topbar.findChildren(QPushButton) if b.text() == "设置"][0]

    window.lang_switch.btn_hant.click()
    print("切繁后顶栏:", [b.text() for b in topbar.findChildren(QPushButton)])
    assert lang_switch.current_language() == LANG_HANT, "开关状态未切到繁体"
    assert settings_btn.text() == "設置", f"繁体下按钮文案未转换：{settings_btn.text()}"
    # 落盘验证：这个值就是下次启动 Settings.load(...).language 读到的值
    assert Settings.load(window.root).language == LANG_HANT, "切到繁体后未写入 settings.json"
    window.log("简繁切换自检")
    assert "簡繁切換自檢" in window.log_view.toPlainText(), "日志区未跟随切换"

    window.lang_switch.btn_hans.click()
    assert settings_btn.text() == "设置", f"切回简体后文案未复原：{settings_btn.text()}"
    assert "简繁切换自检" in window.log_view.toPlainText(), "日志区未切回简体"
    saved_settings.save(window.root)

    # 「关于」里的赞助入口：按钮在位，赞助页能把两张二维码真正加载出来
    from src.ui.about import AboutDialog  # noqa: E402
    from src.ui.sponsor import SponsorDialog  # noqa: E402

    about_dlg = AboutDialog(window)
    about_buttons = [b.text() for b in about_dlg.findChildren(QPushButton)]
    assert "赞助" in about_buttons, f"关于里缺少赞助按钮：{about_buttons}"

    sponsor_dlg = SponsorDialog(about_dlg)
    cards = [lbl for lbl in sponsor_dlg.findChildren(QLabel) if lbl.objectName() == "qrCard"]
    assert len(cards) == 2, f"赞助页应有支付宝/微信两张二维码，实际 {len(cards)}"
    for card in cards:
        pix = card.pixmap()
        assert pix is not None and not pix.isNull() and pix.width() >= 150, "二维码未加载"
        # 码心不能有头像/logo：纯黑白码的灰度值只允许是 0 或 255
        img = pix.toImage().convertToFormat(QImage.Format_Grayscale8)
        raw = bytes(img.constBits())
        odd = [v for v in raw if 40 <= v <= 215]
        assert not odd, f"二维码里混入了非黑非白的像素（疑似头像没去掉），共 {len(odd)} 个"
    print("赞助页二维码尺寸:", [(c.pixmap().width(), c.pixmap().height()) for c in cards])
    assert [b.text() for b in sponsor_dlg.findChildren(QPushButton)][0] == "通过 PayPal 赞助"

    # 繁体下同样跟随（直接改 i18n 语言，不碰磁盘上的设置）
    from src.ui import i18n  # noqa: E402
    i18n.set_language(LANG_HANT)
    assert SponsorDialog().windowTitle() == "贊助 SteamPatchLibrary", "赞助页标题未转繁体"
    assert "贊助" in [b.text() for b in AboutDialog(window).findChildren(QPushButton)]
    i18n.set_language(LANG_HANS)
    about_dlg.deleteLater()
    sponsor_dlg.deleteLater()

    # 原先挤在顶栏的入口应全部收进设置的「工具与目录」
    from src.ui.settings_dialog import SettingsDialog  # noqa: E402
    settings_dlg = SettingsDialog(window.root, window, tools={})
    tool_texts = [b.text() for b in settings_dlg.tool_buttons.values()]
    print("设置里的工具:", tool_texts)
    expected_tools = {
        "help", "add_local", "open_config", "open_downloads",
        "check_update", "import_bundle", "export_bundle", "reload",
    }
    if not CONFIG_SYNC_PAUSED:
        expected_tools.add("sync_repo")
    assert set(settings_dlg.tool_buttons) == expected_tools, \
        f"设置工具入口不符：{sorted(settings_dlg.tool_buttons)}"
    assert settings_dlg.tool_buttons["import_bundle"].text() == "导入配置包", \
        "设置里缺少「导入配置包」按钮"
    assert settings_dlg.tool_buttons["export_bundle"].text() == "导出配置包", \
        "设置里缺少「导出配置包」按钮"
    assert not any(t in top_texts for t in tool_texts), "工具按钮不应再出现在顶栏"
    assert hasattr(settings_dlg, "chk_auto_sync"), "设置里缺少「启动时自动同步」勾选框"
    assert settings_dlg.chk_auto_sync.isChecked() is False, "冒烟关闭自动同步后勾选框应未选中"
    assert settings_dlg.chk_auto_sync.height() > 12, "勾选框被压缩（对话框高度不足）"
    # 停用期间界面要标注清楚，且手动同步入口整个隐藏
    if CONFIG_SYNC_PAUSED:
        assert "已停用" in settings_dlg.chk_auto_sync.text(), "停用时勾选框应有标注"
        assert settings_dlg.chk_auto_sync.isEnabled() is False, "暂停时勾选框应禁用"
        assert "sync_repo" not in settings_dlg.tool_buttons, "暂停时手动同步按钮应隐藏"
    else:
        assert settings_dlg.tool_buttons["sync_repo"].isVisible(), \
            "恢复后「立即同步配置」按钮应重新出现"
    assert hasattr(settings_dlg, "chk_auto_update"), "设置里缺少「启动时检查更新」勾选框"
    assert settings_dlg.chk_auto_update.isChecked() is False, "冒烟关掉自动检查后勾选框应未选中"
    assert settings_dlg.chk_auto_update.height() > 12, "更新勾选框被压缩（对话框高度不足）"
    settings_dlg_tools = set(settings_dlg.tool_buttons)
    settings_dlg.deleteLater()

    # ---- 配置库同步：纯函数 / 离线降级 / 只补缺不覆盖（全部离线断言）----
    from src import repo_sync  # noqa: E402
    assert repo_sync.appid_from_path("config/1234560.json") == "1234560"
    assert repo_sync.appid_from_path("config/_template.json") == ""
    assert repo_sync.appid_from_path("config/headers/1.jpg") == ""
    assert repo_sync.appid_from_path("src/x.json") == ""
    tree_idx = repo_sync.parse_tree_index({"tree": [
        {"path": "config/10.json", "type": "blob", "sha": "aaa"},
        {"path": "src/x.py", "type": "blob", "sha": "bbb"},
        {"path": "config", "type": "tree"},
    ]})
    assert tree_idx == {"10": "aaa"}, tree_idx
    cdn_idx = repo_sync.parse_cdn_index({"files": [
        {"name": "/config/20.json", "hash": "h"}, {"name": "/README.md"},
    ]})
    assert cdn_idx == {"20": "h"}, cdn_idx
    assert repo_sync.validate_config(b'{"appid":"10","name":"x","patches":[]}', "10") == ""
    assert "JSON" in repo_sync.validate_config(b"<html>404</html>", "10")
    assert "appid" in repo_sync.validate_config(b'{"appid":"11","name":"x","patches":[]}', "10")
    assert "patches" in repo_sync.validate_config(b'{"appid":"10","name":"x"}', "10")

    with tempfile.TemporaryDirectory() as td:
        # 两个索引源都不通：安静失败，只给可读原因，不抛异常
        with mock.patch.object(repo_sync, "fetch_remote_index",
                               side_effect=repo_sync.SyncError(
                                   "GitLab API：超时；GitLab API（路径）：超时")):
            offline = repo_sync.sync_missing(Path(td))
        assert offline.ok is False and "无法获取仓库配置清单" in offline.message, offline.message
        assert not list(Path(td).glob("*.json")), "离线时不应写出任何文件"
        # 只补缺：本地已有的 APPID 即使远端也有，也不能被覆盖
        (Path(td) / "10.json").write_text('{"appid":"10","name":"本地改过","patches":[]}', encoding="utf-8")
        remote_json = '{"appid":"11","name":"远端配置","patches":[]}'.encode("utf-8")
        with mock.patch.object(repo_sync, "fetch_remote_index",
                               return_value=({"10": "", "11": ""}, "测试")):
            with mock.patch.object(repo_sync, "download_config", return_value=remote_json):
                filled = repo_sync.sync_missing(Path(td))
        assert filled.fetched == ["11"], filled.fetched
        assert "本地改过" in (Path(td) / "10.json").read_text(encoding="utf-8"), \
            "已存在的配置被覆盖了"
    print("配置库同步：索引解析 / 内容校验 / 离线降级 / 只补缺不覆盖 验证通过")

    # 配置同步已永久停用：连手动入口也不得创建后台线程或触发游戏库刷新
    # （QObject / Signal 下面「检查更新」的假 worker 还要用，这里提前导入）
    from PySide6.QtCore import QObject, Signal  # noqa: E402

    with mock.patch.object(mw_module, "RepoSyncWorker") as worker_cls:
        with mock.patch.object(window, "reload_configurations") as reloaded:
            window._start_repo_sync(manual=True)
            app.processEvents()
            assert worker_cls.call_count == 0, "停用后不应创建同步线程"
            assert reloaded.call_count == 0, "没有新配置时不应重新扫描游戏库"
    assert "已停用" in window.log_view.toPlainText(), "手动调用被拒时应写明停用原因"
    print("配置库同步：自动与手动入口均被硬闸拦下，验证通过")

    # ---- 版本更新：版本比较 / Release 解析 / 弹窗决策 / 非打包环境拒绝自我更新（全程离线）----
    from src import updater  # noqa: E402

    assert updater.parse_version("v1.2.0") == (1, 2, 0)
    assert updater.parse_version("1.2") == (1, 2)
    assert updater.parse_version("1.2.0-beta.3") == (1, 2, 0)
    assert updater.parse_version("") == ()
    assert updater.is_newer("1.1.0", "1.0.0")
    assert updater.is_newer("1.0.1", "1.0")
    assert updater.is_newer("1.10.0", "1.9.9")
    assert not updater.is_newer("1.0.0", "1.0.0")
    assert not updater.is_newer("1.0", "1.0.0")
    assert not updater.is_newer("garbage", "1.0.0"), "无法解析的版本不应被当成新版本"

    release_payload = {
        "tag_name": "v9.9.9", "name": "v9.9.9", "body": "测试更新说明",
        "html_url": "https://example.com/releases/tag/v9.9.9",
        "published_at": "2026-11-11T00:00:00Z",
        "assets": [
            {"name": "说明.txt", "size": 10},
            {"name": "SteamPatchLibrary.exe", "size": 12345678, "id": 7,
             "browser_download_url": "https://example.com/a.exe",
             "digest": "sha256:deadbeef"},
        ],
    }
    new_info = updater.parse_release(release_payload)
    assert new_info and new_info.version == "9.9.9", new_info
    assert new_info.asset_sha256 == "deadbeef" and new_info.has_asset
    assert updater.parse_release({"tag_name": "v1.0.1", "assets": []}) is None, \
        "没有任何安装包资产的版本应被跳过"
    # 完整包优先：同时挂了 .7z 与裸 exe 时，应挑 7z（体积更小、含配置）
    both = updater.parse_release({
        "tag_name": "v9.9.9", "assets": [
            {"name": "SteamPatchLibrary.exe", "size": 100,
             "browser_download_url": "https://example.com/a.exe", "digest": "sha256:aa"},
            {"name": "SteamPatchLibrary-windows-x64-v9.9.9.7z", "size": 90,
             "browser_download_url": "https://example.com/a.7z", "digest": "sha256:bb"},
        ],
    }, platform="windows")
    assert both and both.asset_name.endswith(".7z") and both.asset_sha256 == "bb", both
    only_pkg = updater.parse_release({
        "tag_name": "v9.9.9",
        "assets": [{"name": "SteamPatchLibrary-windows-x64-v9.9.9.7z", "size": 90,
                    "browser_download_url": "https://example.com/a.7z"}],
    }, platform="windows")
    assert only_pkg and only_pkg.has_asset, "只有完整包的版本也应可更新"
    from_file = updater.parse_version_file(
        {"version": "9.9.9", "asset": "https://example.com/a.exe", "size": 1, "sha256": "x"}
    )
    assert from_file and from_file.version == "9.9.9" and from_file.asset_url
    assert from_file.asset_name.endswith(".exe"), "没有 package 字段时用裸 exe"
    pkg_file = updater.parse_version_file(
        {"version": "9.9.9", "asset": "https://example.com/a.exe", "size": 1,
         "package": "https://example.com/a.7z", "package_name": "SteamPatchLibrary-windows-x64-v9.9.9.7z",
         "package_size": 90, "package_sha256": "bb"}, platform="windows"
    )
    assert pkg_file and pkg_file.asset_name.endswith(".7z") and pkg_file.asset_size == 90, pkg_file
    assert updater.parse_version_file({"version": "不是版本号"}) is None

    # 平台判定：文件名带平台标识就以标识为准，与资产在 JSON 里的先后顺序无关
    def _rel(names, platform):
        return updater.parse_release({
            "tag_name": "v9.9.9",
            "assets": [{"name": n, "browser_download_url": "https://example.com/" + n}
                       for n in names],
        }, platform=platform)

    win_pkg, lin_pkg = ("SteamPatchLibrary-windows-x64-v9.9.9.7z",
                        "SteamPatchLibrary-linux-x64-v9.9.9.7z")
    for names in ((win_pkg, lin_pkg), (lin_pkg, win_pkg)):
        picked = _rel(names, "windows")
        assert picked and picked.asset_name == win_pkg, f"Windows 端挑错了资产：{picked}"
        assert updater.detect_platform_in_name(picked.asset_name) == "windows"
    assert _rel((lin_pkg,), "windows") is None, "只有别平台资产时不该挑到包"
    assert _rel(("SteamPatchLibrary-linux-x64-v9.9.9.tar.gz",), "linux") is None, \
        "tar.gz / AppImage 不是可直接安装的包"
    # 没有平台标识的老资产：退回按扩展名规则，哪个平台都认
    for plat in ("windows", "linux"):
        legacy = _rel(("SteamPatchLibrary-v9.9.9.7z",), plat)
        assert legacy and legacy.asset_name.endswith(".7z"), f"{plat} 端应认无平台标识的包"
    assert updater.detect_platform_in_name("SteamPatchLibrary.exe") == ""
    assert updater.detect_platform_in_name("SteamPatchLibrary-win64-v1.0.7z") == "windows"
    # 裸 exe 不带平台标识，但只有 Windows 装得上：非 Windows 平台必须跳过
    assert _rel(("SteamPatchLibrary.exe",), "linux") is None, \
        "Linux 端不该挑裸 exe"
    assert _rel(("SteamPatchLibrary.exe",), "windows") is not None
    # version.json 里的包标了别的平台：版本号照报，但不给下载地址
    cross = updater.parse_version_file(
        {"version": "9.9.9", "package": "https://example.com/a.7z",
         "package_name": lin_pkg}, platform="windows")
    assert cross and cross.version == "9.9.9" and not cross.has_asset, cross
    same = updater.parse_version_file(
        {"version": "9.9.9", "package": "https://example.com/a.7z",
         "package_name": lin_pkg}, platform="linux")
    assert same and same.has_asset, "本平台的包应当保留下载地址"
    # 老 version.json 只有裸 exe：Windows 认，其它平台不给地址
    legacy_exe = {"version": "9.9.9", "asset": "https://example.com/SteamPatchLibrary.exe",
                  "size": 1, "sha256": "x"}
    assert updater.parse_version_file(legacy_exe, platform="windows").has_asset
    assert not updater.parse_version_file(legacy_exe, platform="linux").has_asset

    # ---- 仓库迁到 GitLab 后：源地址、Release 格式、镜像策略 ----
    import json  # noqa: E402
    from src import repo_sync as rs  # noqa: E402
    assert rs.REPO_URL == "https://gitlab.com/wknet1988/steampatchlibrary"
    assert "/api/v4/projects/" in rs._API_TREE and "/api/v4/projects/" in rs._API_TREE_ALT
    assert "jsdelivr" not in (rs._RAW_BASE + rs._API_RAW_BASE).lower()
    assert updater.PAGE_URL.startswith("https://gitlab.com/")
    assert "gitlab.com" in updater._RAW_VERSION and "gitlab.com" in updater._API_VERSION
    assert "/api/v4/projects/" in updater._API_RELEASES
    assert "jsdelivr" not in (updater._RAW_VERSION + updater._API_VERSION).lower()
    # GitLab Tree API 直接返回数组，不是 GitHub 的 {"tree": [...]}
    assert rs.parse_tree_index([
        {"path": "config/10.json", "name": "10.json", "type": "blob", "id": "abc"},
        {"path": "config", "name": "config", "type": "tree", "id": "x"},
    ]) == {"10": "abc"}
    # GitLab Release：assets.links + description 里的 SPL_META 提供体积与 sha256
    sha = "a" * 64
    gl_desc = ("更新说明\n\n<!-- SPL_META\n"
               "package: SteamPatchLibrary-windows-x64-v9.9.8.7z\n"
               "size: 123456\n"
               f"sha256: {sha}\n-->")
    gl_payload = {
        "tag_name": "v9.9.8", "name": "v9.9.8", "description": gl_desc,
        "released_at": "2026-11-15T00:00:00Z",
        "assets": {"count": 1, "sources": [], "links": [{
            "name": "SteamPatchLibrary-windows-x64-v9.9.8.7z",
            "url": "https://gitlab.com/example/packages/generic/a.7z",
            "direct_asset_url": "https://gitlab.com/example/-/download/a.7z",
        }]},
    }
    gl_info = updater.parse_release(gl_payload, platform="windows")
    assert gl_info and gl_info.version == "9.9.8" and gl_info.has_asset, gl_info
    assert gl_info.asset_size == 123456 and gl_info.asset_sha256 == sha, gl_info
    assert gl_info.page_url.endswith("/-/releases/v9.9.8"), gl_info.page_url
    assert updater.parse_release(gl_payload, platform="linux") is None, \
        "GitLab Release 里只有 Windows 包时，Linux 端不该挑到资产"
    # 多资产：SPL_META 只描述主包，别的资产不能串走主包的校验值
    gl_payload["assets"]["links"].append({
        "name": "SteamPatchLibrary-linux-x64-v9.9.8.7z",
        "url": "https://gitlab.com/example/linux.7z",
        "direct_asset_url": "https://gitlab.com/example/linux.7z",
    })
    gl_multi = updater.parse_release(gl_payload, platform="linux")
    assert gl_multi and gl_multi.asset_sha256 == "" and gl_multi.asset_size == 0, \
        "非主资产不该继承 SPL_META 的体积与摘要"
    # GitLab 直链不套 GitHub 专用加速镜像
    assert len(updater.candidate_urls(gl_info)) == 1, "GitLab 直链不该追加 GitHub 镜像"
    legacy_gh = updater.ReleaseInfo(
        version="9.9.9", asset_url="https://github.com/x/y/releases/download/v1/a.7z")
    assert len(updater.candidate_urls(legacy_gh)) == len(updater.MIRRORS) + 1, \
        "历史 GitHub 资产仍应保留加速镜像回退"
    # version.json 只登记 Windows 完整包：平台闸门必须给 Linux 端清空下载地址，
    # 否则只发 Windows 包的新版本会让 SteamOS 端误判「本平台有更新」。
    current_vj = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))
    win_vj = updater.parse_version_file(current_vj, platform="windows")
    linux_vj = updater.parse_version_file(current_vj, platform="linux")
    assert win_vj and win_vj.has_asset, "Windows 端应能读到完整包地址"
    assert linux_vj and not linux_vj.has_asset, \
        "version.json 只登记 Windows 包，Linux 端不该拿到可下载地址"

    # 三源回退：GitLab 还没有 Release（API 返回 []）时不能提前收工，
    # 必须继续读 version.json；否则「只发 version.json 不发 Release」的发布会失效。
    class _EmptyReleaseSession:
        def get(self, url, **_kw):
            class _R:
                status_code = 200

                def raise_for_status(inner):
                    return None

                def json(inner):
                    if "/releases" in url:
                        return []
                    return {
                        "version": "9.9.9",
                        "package_name": "SteamPatchLibrary-windows-x64-v9.9.9.7z",
                        "package": "https://gitlab.com/example/"
                                   "SteamPatchLibrary-windows-x64-v9.9.9.7z",
                    }
            return _R()

        def close(self):
            return None

    with mock.patch.object(updater, "make_session", return_value=_EmptyReleaseSession()), \
            mock.patch.object(updater, "current_platform", return_value="windows"):
        fallback = updater.fetch_latest()
    assert fallback.ok and fallback.info and fallback.info.version == "9.9.9", \
        "Release 为空时仍应读到 version.json 里的新版本"
    assert fallback.info.has_asset, fallback.info

    # 版本检测的唯一判据：版本号更新 + 有本平台可下载的安装包，缺一不可
    applicable = updater.ReleaseInfo(
        version="9.9.9", asset_name=win_pkg,
        asset_url="https://example.com/" + win_pkg)
    foreign = updater.ReleaseInfo(version="9.9.9", asset_name=lin_pkg)
    older = updater.ReleaseInfo(version="1.0.0",
                                asset_url="https://example.com/" + win_pkg)
    assert updater.has_applicable_update(applicable, local="1.1.5")
    assert not updater.has_applicable_update(foreign, local="1.1.5"), \
        "别平台的新版本不该被当成更新"
    assert not updater.has_applicable_update(older, local="1.1.5")
    assert updater.CheckResult(ok=True, info=applicable).has_update
    assert not updater.CheckResult(ok=True, info=foreign).has_update, \
        "没有本平台安装包时 has_update 必须为 False"

    # fetch_latest：三个源都只有别平台的包 -> 不算检查失败，也不返回可提示的版本
    class _Resp:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            return None

    class _Session:
        def __init__(self, payload_for):
            self._payload_for = payload_for

        def get(self, url, **_kw):
            return _Resp(self._payload_for(url))

        def close(self):
            return None

    def _payload_for(pkg_name):
        def make(url):
            if "/api/v4/" in url or "api.github.com" in url:
                return {"tag_name": "v9.9.9", "assets": [
                    {"name": pkg_name,
                     "browser_download_url": "https://example.com/" + pkg_name}]}
            return {"version": "9.9.9", "package": "https://example.com/" + pkg_name,
                    "package_name": pkg_name}
        return make

    with mock.patch.object(updater, "current_platform", return_value="linux"), \
            mock.patch.object(updater, "make_session",
                              return_value=_Session(_payload_for(win_pkg))):
        result = updater.fetch_latest()
    assert result.ok and result.info is None, result
    assert not result.has_update and "暂不提示升级" in result.message, result

    with mock.patch.object(updater, "current_platform", return_value="linux"), \
            mock.patch.object(updater, "make_session",
                              return_value=_Session(_payload_for(lin_pkg))):
        result = updater.fetch_latest()
    assert result.ok and result.info and result.has_update, result
    assert result.info.asset_name == lin_pkg, "本平台有包时应正常返回可更新版本"

    self_ok, self_reason = updater.can_self_update()
    assert self_ok is False and self_reason, "源码运行时不应允许自我更新"

    # 弹窗决策：稍后 / 跳过 / 立即更新 三条岔路
    class FakeUpdateDialog:
        next_choice = "later"

        def __init__(self, info, parent=None):
            self.info = info
            self.choice = FakeUpdateDialog.next_choice

        def exec(self) -> int:
            return 0

    FakeUpdateDialog.next_choice = "later"
    with mock.patch.object(mw_module, "UpdateDialog", FakeUpdateDialog):
        window._prompt_update(new_info)
    assert "已推迟提示" in window.log_view.toPlainText(), "选「稍后」应只记一行日志"

    FakeUpdateDialog.next_choice = "skip"
    with mock.patch.object(mw_module, "UpdateDialog", FakeUpdateDialog):
        window._prompt_update(new_info)
    assert Settings.load(window.root).skipped_version == "9.9.9", "「跳过此版本」未写入设置"
    assert "已跳过 v9.9.9" in window.log_view.toPlainText()

    FakeUpdateDialog.next_choice = "update"
    with mock.patch.object(mw_module, "UpdateDialog", FakeUpdateDialog):
        with mock.patch.object(window, "_start_update_download") as start_dl:
            window._prompt_update(new_info)
            assert start_dl.call_count == 1, "确认更新后应进入下载流程"

    # 非打包环境：拒绝自动更新，给出原因并打开浏览器
    with mock.patch.object(mw_module, "QMessageBox") as box:
        with mock.patch.object(mw_module, "QDesktopServices") as services:
            window._start_update_download(new_info)
    assert box.information.called, "源码运行时应弹窗说明无法自动更新"
    assert services.openUrl.called, "应打开 Release 页面兜底"
    assert "无法自我更新" in window.log_view.toPlainText()

    # 启动检查：假 worker 返回新版本 → 触发提示；被跳过则不提示；同版本走「已是最新」
    check_kicks: list = []
    pending_info: list = [new_info]

    class FakeCheckWorker(QObject):
        log = Signal(str)
        done = Signal(bool, object, str, str)

        def __init__(self, proxies=None, parent=None, local=""):
            super().__init__(parent)
            self.local = local
            check_kicks.append(self)

        def isRunning(self) -> bool:
            return False

        def start(self) -> None:
            self.done.emit(True, pending_info[0], "测试", "")

    prompted: list = []
    with mock.patch.object(mw_module, "UpdateCheckWorker", FakeCheckWorker):
        with mock.patch.object(window, "_prompt_update",
                               side_effect=lambda info: prompted.append(info.version)):
            window._check_updates(manual=False)
            app.processEvents()
    assert prompted == [], "设置里跳过的版本不应再弹窗"
    assert "已被跳过" in window.log_view.toPlainText(), "跳过逻辑未记日志"

    saved_settings.skipped_version = ""
    saved_settings.save(window.root)
    prompted.clear()
    with mock.patch.object(mw_module, "UpdateCheckWorker", FakeCheckWorker):
        with mock.patch.object(window, "_prompt_update",
                               side_effect=lambda info: prompted.append(info.version)):
            window._check_updates(manual=False)
            app.processEvents()
    assert prompted == ["9.9.9"], f"发现新版本未提示：{prompted}"
    assert check_kicks, "检查更新未创建后台线程"

    pending_info[0] = updater.parse_release({**release_payload, "tag_name": "v0.0.1"})
    prompted.clear()
    with mock.patch.object(mw_module, "UpdateCheckWorker", FakeCheckWorker):
        with mock.patch.object(window, "_prompt_update",
                               side_effect=lambda info: prompted.append(info.version)):
            window._check_updates(manual=False)
            app.processEvents()
    assert prompted == [], "旧版本号不应触发提示"

    # 别平台发了新版本：不弹升级提示（UI 层二次把关，不依赖 fetch_latest 的过滤）
    pending_info[0] = updater.ReleaseInfo(version="9.9.9", asset_name=lin_pkg)
    prompted.clear()
    with mock.patch.object(mw_module, "UpdateCheckWorker", FakeCheckWorker):
        with mock.patch.object(window, "_prompt_update",
                               side_effect=lambda info: prompted.append(info.version)):
            window._check_updates(manual=False)
            app.processEvents()
    assert prompted == [], "只有别平台安装包的新版本不应触发升级提示"
    assert "不提示升级" in window.log_view.toPlainText(), "未记录不提示的原因"

    # 仅配置包：同主版本要提示（只换配置、不重启）；跨主版本不提示（该去下完整包）
    config_pkg = "SteamPatchLibrary_config_v1.2.0_fix1.7z"
    pending_info[0] = updater.ReleaseInfo(
        version="1.2.0_fix1", asset_name=config_pkg,
        asset_url="https://example.com/" + config_pkg,
        asset_size=200 * 1024, is_config_only=True)
    prompted.clear()
    with mock.patch.object(mw_module, "UpdateCheckWorker", FakeCheckWorker):
        with mock.patch.object(window, "_prompt_update",
                               side_effect=lambda info: prompted.append(info.version)):
            window._check_updates(manual=False)
            app.processEvents()
    assert prompted == ["1.2.0_fix1"], f"同主版本的仅配置包应提示：{prompted}"
    assert "仅配置包" in window.log_view.toPlainText()

    pending_info[0] = updater.ReleaseInfo(
        version="1.1.9_fix1", asset_name="SteamPatchLibrary_config_v1.1.9_fix1.7z",
        asset_url="https://example.com/SteamPatchLibrary_config_v1.1.9_fix1.7z",
        is_config_only=True)
    prompted.clear()
    with mock.patch.object(mw_module, "UpdateCheckWorker", FakeCheckWorker):
        with mock.patch.object(window, "_prompt_update",
                               side_effect=lambda info: prompted.append(info.version)):
            window._check_updates(manual=False)
            app.processEvents()
    assert prompted == [], "跨主版本的仅配置包不应提示升级"

    # 已应用过同一个 fix 时不重复提示（本机版本按「程序版本 + 已应用配置包」取较新）。
    # 这里 patch 读接口，别往真实 cache/ 里写标记文件。
    pending_info[0] = updater.ReleaseInfo(
        version="1.2.0_fix1", asset_name=config_pkg,
        asset_url="https://example.com/" + config_pkg,
        asset_size=200 * 1024, is_config_only=True)
    prompted.clear()
    with mock.patch.object(updater, "read_config_version", return_value="1.2.0_fix1"), \
            mock.patch.object(mw_module, "UpdateCheckWorker", FakeCheckWorker):
        with mock.patch.object(window, "_prompt_update",
                               side_effect=lambda info: prompted.append(info.version)):
            window._check_updates(manual=False)
            app.processEvents()
    assert prompted == [], "已应用过的配置包版本不应再提示"
    print("版本更新：解析 / 平台判定 / 弹窗决策 / 非打包环境降级 验证通过")

    # 下载：官方优先。仓库迁到 GitLab 后直链不再套 GitHub 专用镜像，
    # 只有历史 GitHub Release 链接才追加加速镜像（换源回退仍要覆盖）。
    cands = updater.candidate_urls(new_info)
    assert cands[0][0] == "官方" and len(cands) == 1, cands
    legacy_url = ("https://github.com/wknet1988/SteamPatchLibrary"
                  "/releases/download/v9.9.9/a.exe")
    gh_cands = updater.candidate_urls(
        updater.ReleaseInfo(version="9.9.9", asset_url=legacy_url))
    assert gh_cands[0][0] == "官方" and len(gh_cands) == 1 + len(updater.MIRRORS), gh_cands
    assert all(url.endswith("a.exe") for _name, url in gh_cands), gh_cands[1:]

    with tempfile.TemporaryDirectory() as td:
        target = Path(td) / "SteamPatchLibrary.exe"
        calls: list = []
        blob = b"MZ" + b"\0" * (2 * 1024 * 1024)   # 2MB 假安装包

        def fake_fetch(url, part, info, proxies, progress, cancel):
            calls.append(url)
            if len(calls) < 3:
                # 模拟官方与第一个镜像被重置
                raise updater.UpdateError("ConnectionError: Connection reset by peer")
            part.write_bytes(blob)
            return len(blob)

        logs: list = []
        # 体积与假安装包对齐，且不带 sha256（走「无摘要」分支）
        dl_info = updater.ReleaseInfo(
            version="9.9.9", asset_url=legacy_url, asset_size=len(blob),
        )
        with mock.patch.object(updater, "_fetch_into", side_effect=fake_fetch):
            got_path = updater.download_asset(
                dl_info, target, log=logs.append,
            )
        assert got_path == target and target.stat().st_size == len(blob)
        assert len(calls) == 3, f"应在第 3 个源成功，实际换了 {len(calls)} 次"
        assert any("换下一个源" in line for line in logs), logs

        # 全部源都失败：抛错且不留下半截文件
        with mock.patch.object(updater, "_fetch_into",
                               side_effect=updater.UpdateError("HTTP 502")):
            try:
                updater.download_asset(dl_info, Path(td) / "x.exe")
            except updater.UpdateError as exc:
                assert "所有下载源都失败" in str(exc), exc
            else:
                raise AssertionError("全部源失败时应抛错")
        assert not (Path(td) / "x.exe.part").exists(), "失败后不应留下 .part 文件"

        # 完整包（7z）：下载 → 只解出主程序 → 删包、不铺开配置
        import py7zr  # noqa: PLC0415

        stage = Path(td) / "pack_src"
        (stage / "config").mkdir(parents=True)
        payload = b"MZ" + os.urandom(2 * 1024 * 1024)      # 不可压缩，才撑得起体积校验
        (stage / "SteamPatchLibrary.exe").write_bytes(payload)
        (stage / "config" / "1234560.json").write_text('{"appid": 1234560}', encoding="utf-8")
        pkg = Path(td) / "SteamPatchLibrary-windows-x64-v9.9.9.7z"
        with py7zr.SevenZipFile(pkg, "w") as archive:
            archive.writeall(str(stage), arcname="")
        pkg_bytes = pkg.read_bytes()
        assert pkg_bytes.startswith(updater.MAGIC_7Z), "7z 文件头不对"

        pkg_info = updater.ReleaseInfo(
            version="9.9.9", asset_name=pkg.name,
            asset_url="https://example.com/a.7z", asset_size=len(pkg_bytes),
        )
        def fake_pkg_fetch(url, part, info, proxies, progress, cancel):
            part.write_bytes(pkg_bytes)
            return len(pkg_bytes)

        with mock.patch.object(updater, "_fetch_into", side_effect=fake_pkg_fetch):
            exe_path = updater.download_asset(pkg_info, Path(td) / "out" / "SteamPatchLibrary.exe")
        assert exe_path.name == "SteamPatchLibrary.exe", exe_path
        assert exe_path.read_bytes()[:2] == b"MZ", "解出来的应是 exe"
        assert exe_path.stat().st_size == len(payload), "解出来的体积不对"
        assert not (exe_path.parent / "SteamPatchLibrary.7z").exists(), "用完应删掉 7z 包"
        assert not (exe_path.parent / "config").exists(), "不应把整包配置铺开"
        # 包里没有主程序 → 明确报错，而不是塞个空文件去替换
        with py7zr.SevenZipFile(pkg, "w") as archive:
            archive.writeall(str(stage / "config"), arcname="config")
        try:
            updater.extract_package_exe(pkg)
        except updater.UpdateError as exc:
            assert "没有 SteamPatchLibrary.exe" in str(exc), exc
        else:
            raise AssertionError("包里缺主程序时应报错")
    print("更新下载：多源回退 / 断点续传接线 / 全失败清理 / 7z 完整包解包 验证通过")

    print("补丁包归档目录:", window.downloads_root, "存在:", window.downloads_root.exists())
    assert window.downloads_root.exists(), "downloads/<APPID>/ 未创建"
    assert not (ROOT / "cache" / "downloads").exists(), "旧版 cache/downloads 未迁移"

    # 找一个含 localFile 的补丁做本地文件渲染校验（占位示例配置已删除）
    local_card = next((c for c in window.cards.values() if c.patch.has_local), None)
    if local_card is None:
        # 436670 是一般向游戏；只要上次运行不在一般向档，先切回一般向档
        if window._content_mode != MODE_GENERAL:
            window.mode_switch.btn_all.click()
            app.processEvents()
        window.select_game("436670")
        app.processEvents()
        local_card = window.cards.get("ed63-chs")
    print("本地文件示例:", local_card.patch.source_label if local_card else "缺失")
    assert local_card is not None and local_card.patch.has_local, "localFile 示例未加载"

    # ---- 认证徽标：绿底=官方认证 / 蓝底=厂商认证 ----
    from collections import Counter  # noqa: E402
    from src.models import CERT_OFFICIAL, CERT_VENDOR  # noqa: E402
    from src.ui.widgets import make_cert_badge  # noqa: E402

    all_patches = [p for g in window.games for p in g.patches]
    kinds = Counter(p.cert_kind for p in all_patches)
    vendors = Counter(p.vendor_name for p in all_patches if p.cert_kind == CERT_VENDOR)
    assert kinds[CERT_OFFICIAL] > 0 and kinds[CERT_VENDOR] > 0, "两种认证档位都应存在"
    assert set(vendors) >= {"akaeroCore", "Kagura Games"}, f"厂商来源缺失: {vendors}"
    print(f"认证分布：官方认证(绿) {kinds[CERT_OFFICIAL]} 个，"
          f"厂商认证(蓝) {kinds[CERT_VENDOR]} 个，无标识 {kinds['']} 个；"
          f"厂商：{dict(vendors)}")

    def badge_base_color(kind: str):
        img = make_cert_badge(kind=kind).pixmap().toImage()
        return img.pixelColor(img.width() // 2, img.height() // 8)

    green = badge_base_color(CERT_OFFICIAL)
    blue = badge_base_color(CERT_VENDOR)
    assert green.green() > green.red() and green.green() > green.blue(), "官方认证应为绿底"
    assert blue.blue() > blue.red() and blue.blue() > blue.green(), "厂商认证应为蓝底"
    print(f"徽标配色：官方 {green.name()}，厂商 {blue.name()}（均为白勾）")

    # ---- 游戏库内容模式开关（绿=一般向 / 黄=全部 / 红=R18 Only）----
    from src.models import PatchCategory  # noqa: E402

    switch = window.mode_switch
    r18_only = [g for g in window.games if g.is_r18_game]
    general = [g for g in window.games if not g.is_r18_game]

    def visible_count() -> int:
        return sum(1 for item in window.items.values() if not item.isHidden())

    assert [switch.btn_all.text(), switch.btn_every.text(), switch.btn_r18.text()] \
        == ["一般向", "全部", "R18 Only"], \
        "内容模式开关应按「一般向 / 全部 / R18 Only」顺序排列"
    assert switch.btn_every.objectName() == "modeEvery", "黄色「全部」档应套用 modeEvery 样式"
    for mode_btn in (switch.btn_all, switch.btn_every, switch.btn_r18):
        assert mode_btn.width() >= mode_btn.fontMetrics().horizontalAdvance(mode_btn.text()), \
            f"开关按钮宽度不足以显示「{mode_btn.text()}」"
        assert mode_btn.isVisible(), f"「{mode_btn.text()}」按钮在侧栏里被挤出"

    # 从固定起点开始：一般向档
    if switch.current_mode() != MODE_GENERAL:
        switch.btn_all.click()
        app.processEvents()
    assert not window._r18_mode, "默认应处于一般向档（绿色）"
    assert visible_count() == len(general), "一般向档应只显示一般向游戏"
    assert window.cat_filter.findData("r18") < 0, "一般向档的分类下拉仍含「R18 包」"
    print(f"一般向档：显示 {visible_count()} / {len(window.games)} 款，隐藏 {len(r18_only)} 款 R18 游戏")

    # 游戏级 R18 标记：纯汉化包（1177380）仍归 language，但整款在一般向档隐藏；
    # 与之不同，King Exit 的 king_exit_cn_patch 经用户确认属 R18 补丁，归 r18（见下方断言）
    adult = next(g for g in window.games if g.appid == "1177380")
    assert adult.r18 is True and adult.is_r18_game, "1177380 未识别为 R18 游戏"
    assert all(p.category is PatchCategory.LANGUAGE for p in adult.patches), \
        "R18 游戏的汉化补丁应保持 language 分类"
    assert window.items["1177380"].isHidden(), "一般向档未隐藏 1177380"
    assert not window._game_allowed(adult), "一般向档不应允许展示 R18 游戏"
    assert window.items["2696050"].isHidden(), "一般向档未隐藏 072 Project R18 游戏"
    print("1177380：游戏级 R18 标记生效，汉化补丁分类保持 language")

    # 切到红色 R18 Only 档：只显示 R18 游戏，一般向游戏整款隐藏
    switch.btn_r18.click()
    app.processEvents()
    assert switch.is_r18() and window._r18_mode, "R18 Only 档切换失败"
    assert visible_count() == len(r18_only), "R18 Only 档应只显示 R18 游戏"
    assert window.cat_filter.findData("r18") >= 0, "R18 Only 档的分类下拉缺少「R18 包」"
    assert Settings.load(ROOT).r18_mode is True, "R18 Only 档未持久化到 settings.json"
    for aid in ("638970", "2552430", "436670"):
        assert window.items[aid].isHidden(), f"R18 Only 档未隐藏一般向游戏 {aid}"
        assert not window._game_allowed(next(g for g in window.games if g.appid == aid)), \
            f"R18 Only 档不应允许展示一般向游戏 {aid}"
    print(f"R18 Only 档：显示 {visible_count()} / {len(window.games)} 款，"
          f"隐藏 {len(general)} 款一般向游戏")
    if r18_only:
        window.select_game(r18_only[0].appid)
        app.processEvents()
        assert all(not c.isHidden() for c in window.cards.values()), \
            "R18 Only 档下 R18 游戏的补丁卡片应全部可见"
    # R18 Only 档下 R18 游戏可正常打开，且其汉化补丁分类不被改写、仍可安装
    window.select_game("1177380")
    app.processEvents()
    assert window.current_appid == "1177380", "R18 Only 档应能打开 R18 游戏 1177380"
    assert not window.items["1177380"].isHidden(), "R18 Only 档未显示 1177380"
    assert all(not c.isHidden() for c in window.cards.values()), \
        "R18 Only 档下 1177380 的 language 汉化补丁也应可见"
    assert window._current_enabled(), "R18 Only 档下 1177380 应有可安装补丁"

    # 072 Project 官网补丁：非直链手动下载 + 蓝勾厂商认证 + 保留 data 目录
    from src.netdisk import PROVIDERS  # noqa: E402
    assert PROVIDERS["072project.com"]["name"] == "072 Project 官网", "官网来源应能被识别"
    # 所有来源统一用默认浏览器打开资源页面，不再拉起网盘客户端（见下方 handle_netdisk 测试）
    window.select_game("2696050")
    app.processEvents()
    card072 = next(iter(window.cards.values()))
    p072 = card072.patch
    assert p072.is_netdisk and p072.source_label == "072 Project 官网"
    assert p072.cert_kind == CERT_VENDOR and p072.vendor_name == "072 Project"
    assert p072.strip_root is False, "data 文件夹不能被剥离"
    assert card072.netdisk_button.text() == "复制链接并打开下载页"
    assert p072.local_file == "", "手动下载源不应再预填 localFile"
    assert card072.install_button.isEnabled(), "手动下载源按钮应始终可用（文件点按钮再选）"
    assert card072.install_button.text() == "选择文件并安装"
    badge072 = card072.findChild(QLabel, "certBadge")
    assert badge072 is not None and badge072.property("certKind") == CERT_VENDOR
    window.grab().save(str(ROOT / "assets" / "preview_072project.png"), "PNG")
    print("072 Project：官网手动下载源 + 蓝勾厂商认证 + 保留 data 目录")

    # 选中一个 Kagura Games 补丁，确认卡片上是蓝底白勾的「厂商认证」
    window.select_game("1011940")
    app.processEvents()
    vendor_badge = next(iter(window.cards.values())).findChild(QLabel, "certBadge")
    assert vendor_badge is not None, "厂商补丁缺少认证徽标"
    assert vendor_badge.property("certKind") == CERT_VENDOR, "厂商补丁应显示蓝勾"
    assert "厂商认证" in vendor_badge.toolTip(), "厂商徽标未标明认证类型"
    window.grab().save(str(ROOT / "assets" / "preview_r18.png"), "PNG")
    print(f"R18 Only 档：显示 {visible_count()} / {len(window.games)} 款，蓝勾截图已保存")

    # 切回绿色一般向档
    switch.btn_all.click()
    app.processEvents()
    assert not switch.is_r18() and not window._r18_mode, "切回一般向档失败"
    assert visible_count() == len(general), "切回一般向档未恢复互斥过滤"
    assert window.cat_filter.findData("r18") < 0, "切回一般向档后分类下拉仍含 R18 包"
    assert Settings.load(ROOT).r18_mode is False, "一般向档未持久化到 settings.json"
    assert all(
        c.isHidden() or c.patch.category is not PatchCategory.R18
        for c in window.cards.values()
    ), "一般向档仍显示 R18 补丁卡片"
    assert not window._game_allowed(adult), "切回一般向档后 R18 游戏仍被允许"
    before = window.current_appid
    window.select_game("1177380")
    assert window.current_appid == before, "一般向档不应能选中被隐藏的 R18 游戏"
    print("一般向 ↔ R18 Only 往返切换、互斥过滤与持久化验证通过")

    # ---- 黄色「全部」档：整库 + 全部分类补丁都不过滤 ----
    switch.btn_every.click()
    app.processEvents()
    assert switch.current_mode() == MODE_ALL and switch.is_every() and not window._r18_mode, \
        "全部档切换失败"
    assert switch.btn_every.isChecked() and not switch.btn_all.isChecked() \
        and not switch.btn_r18.isChecked(), "三档开关应同时只选中一个"
    assert visible_count() == len(window.games), "全部档应显示全部游戏"
    assert window.cat_filter.findData("r18") >= 0, "全部档的分类下拉应含「R18 包」"
    st_all = Settings.load(ROOT)
    assert st_all.content_mode == MODE_ALL and st_all.r18_mode is False, \
        "全部档未持久化到 settings.json"
    for aid in ("1177380", "2696050", "638970", "436670"):
        assert not window.items[aid].isHidden(), f"全部档未显示 {aid}"
    assert window._game_allowed(adult), "全部档应允许展示 R18 游戏"
    assert window._show_r18_patches, "全部档应放行 R18 分类补丁"
    window.select_game("712840")
    app.processEvents()
    assert window.current_appid == "712840", "全部档应能打开 R18 游戏"
    assert all(not c.isHidden() for c in window.cards.values()), \
        "全部档下补丁卡片应全部可见"
    assert any(c.patch.category is PatchCategory.R18 and not c.isHidden()
               for c in window.cards.values()), "全部档应显示 R18 分类补丁"
    window.grab().save(str(ROOT / "assets" / "preview_all_modes.png"), "PNG")
    print(f"全部档：显示 {visible_count()} / {len(window.games)} 款，"
          "R18 分类补丁可见，黄色档截图已保存")

    # 回到固定起点，保证后面的断言仍在一般向档
    switch.btn_all.click()
    app.processEvents()
    assert switch.current_mode() == MODE_GENERAL and visible_count() == len(general), \
        "从全部档切回一般向档失败"
    assert Settings.load(ROOT).content_mode == MODE_GENERAL, "切回一般向档未持久化"

    # 其乐 Keylol 转载帖（一般向游戏）：手动下载源 + 脚本安装型
    # 注意：主 url 是帖内给出的百度网盘，所以来源标签按网盘算；其乐地址在 altUrls 里
    assert PROVIDERS["keylol.com"]["name"] == "其乐 Keylol", "其乐来源应能被识别"
    window.select_game("2552430")
    app.processEvents()
    card_kh = next(iter(window.cards.values()))
    p_kh = card_kh.patch
    assert p_kh.is_netdisk and p_kh.source_label == "百度网盘"
    assert any("keylol.com" in u for u in p_kh.alt_urls), "应保留其乐原帖地址"
    assert p_kh.type.value == "archive" and p_kh.category is PatchCategory.LANGUAGE
    assert p_kh.target == "KH2FM_CHS_Installer" and p_kh.strip_root is False, \
        "安装包应解压到独立子目录并保留顶层结构"
    assert p_kh.post_note and "Windows安装.exe" in p_kh.post_note, "应提示手动运行安装器"
    assert not p_kh.is_certified and not p_kh.proxy_recommended
    assert card_kh.netdisk_button.text() == "复制链接并打开下载页"
    assert card_kh.install_button.text() == "选择文件并安装"
    print("其乐 Keylol：转载帖手动下载源 + 四合一安装包解压到独立子目录 + 提示手动运行安装器")

    # 如龙0：百度网盘手动下载源（含提取码），第三方无认证徽标
    from src import netdisk as nd_yakuza  # noqa: E402
    from src.models import PatchType  # noqa: E402
    assert nd_yakuza.classify_url(
        "https://pan.baidu.com/s/1Q-fg2QHFQ95PU5TqVRdH3A?pwd=t4w8"
    ) == ("netdisk", "pan.baidu.com")
    window.select_game("638970")
    app.processEvents()
    assert not window.items["638970"].isHidden(), "如龙0 汉化补丁应在一般向档可见"
    card_yakuza = next(iter(window.cards.values()))
    p_yakuza = card_yakuza.patch
    assert p_yakuza.is_netdisk and p_yakuza.source_label == "百度网盘"
    assert "pwd=t4w8" in p_yakuza.url and p_yakuza.local_file == ""
    assert p_yakuza.category is PatchCategory.LANGUAGE and p_yakuza.type is PatchType.INSTALLER, \
        "如龙0 应以 3DM 安装器（installer 类型）为准"
    assert p_yakuza.cert_kind == "" and card_yakuza.findChild(QLabel, "certBadge") is None, \
        "如龙0 是第三方补丁，不应显示认证徽标"
    assert p_yakuza.alt_urls == [] and len(p_yakuza.all_urls) == 1, \
        "只需单一百度网盘来源，不登记其它备用下载地址"
    assert card_yakuza.netdisk_button.text() == "复制链接并打开下载页"
    assert card_yakuza.install_button.text() == "选择文件并安装"
    assert card_yakuza.install_button.isEnabled(), "手动下载源按钮应始终可用"
    game_yakuza = next(g for g in window.games if g.appid == "638970")
    assert "t4w8" in game_yakuza.notes and "只需下载 3DM 汉化安装器" in game_yakuza.notes, \
        "配置说明应写清提取码与只需下载 3DM 安装器"
    window.grab().save(str(ROOT / "assets" / "preview_yakuza0_638970.png"), "PNG")
    print("如龙0：百度网盘手动下载源 + 提取码 + 无认证徽标验证通过")

    # 选中一个 wknet1988 补丁，确认仍是绿底白勾的「官方认证」
    window.select_game("1414250")
    app.processEvents()
    official_badge = next(iter(window.cards.values())).findChild(QLabel, "certBadge")
    assert official_badge is not None, "官方补丁缺少认证徽标"
    assert official_badge.property("certKind") == CERT_OFFICIAL, "官方补丁应显示绿勾"
    print("卡片实测：官方认证绿勾 / 厂商认证蓝勾均正确")

    # ---- 头图来源链：本地 → Steam → SteamDB → 其他第三方 ----
    from src import header_sources as hs  # noqa: E402
    from src.downloader import adopt_local_image, fetch_image  # noqa: E402
    from src.ui import workers  # noqa: E402

    assert hs.classify_url("https://cdn.cloudflare.steamstatic.com/steam/apps/730/header.jpg") == hs.LEVEL_STEAM
    assert hs.classify_url("https://shared.fastly.steamstatic.com/store_item_assets/a.jpg") == hs.LEVEL_STEAMDB
    assert hs.classify_url("https://example.com/a.jpg") == hs.LEVEL_THIRD

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cache, cfg = tmp / "cache", tmp / "config"
        (cache / "headers").mkdir(parents=True)
        (cfg / "headers").mkdir(parents=True)
        own = cfg / "headers" / "730.png"
        own.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 600)

        plan = hs.header_plan("730", "", cache_root=cache, config_root=cfg, root=tmp)
        assert plan[0].level == hs.LEVEL_LOCAL and plan[0].path == own, "本地头图应排第一"
        rank = {hs.LEVEL_STEAM: 1, hs.LEVEL_STEAMDB: 2, hs.LEVEL_THIRD: 3}
        remote_levels = [c.level for c in plan if c.path is None]
        assert remote_levels == sorted(remote_levels, key=rank.get), "远程来源级别顺序不对"
        assert set(remote_levels) == set(rank), "应包含 Steam / SteamDB / 其他第三方三级"
        urls = [c.url for c in plan if c.url]
        assert len(set(urls)) == len(urls), "候选 URL 未去重"

        custom_url = "https://example.com/my.jpg"
        with_custom = hs.remote_candidates("730", custom_url)
        idx = next(i for i, c in enumerate(with_custom) if c.url == custom_url)
        assert idx == min(i for i, c in enumerate(with_custom) if c.level == hs.LEVEL_THIRD), \
            "自定义第三方 URL 应排在该级最前"
        steam_custom = hs.remote_candidates(
            "730", "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/730/header_schinese.jpg"
        )
        assert steam_custom[0].level == hs.LEVEL_STEAM and steam_custom[0].url.endswith("header_schinese.jpg")

        # 本地文件被采纳为缓存；有效缓存直接命中，不再联网
        dest = cache / "headers" / "730.jpg"
        assert adopt_local_image(own, dest) == dest
        assert dest.read_bytes().startswith(b"\x89PNG")
        assert fetch_image("https://example.com/never.jpg", dest) == dest

        # 网页 / 错误页不会污染缓存；真图片才写入
        bad = tmp / "bad.jpg"
        html = mock.Mock(headers={"Content-Type": "text/html"}, content=b"<html>" + b"x" * 2000)
        html.raise_for_status.return_value = None
        with mock.patch("src.downloader.requests.get", return_value=html):
            assert fetch_image("https://example.com/a.jpg", bad) is None
            assert not bad.exists(), "HTML 不应写入头图缓存"
        jpg = b"\xff\xd8\xff" + b"0" * 1000
        ok_resp = mock.Mock(headers={"Content-Type": "image/jpeg"}, content=jpg)
        ok_resp.raise_for_status.return_value = None
        with mock.patch("src.downloader.requests.get", return_value=ok_resp):
            assert fetch_image("https://example.com/a.jpg", bad) == bad
        assert bad.read_bytes() == jpg

        # 后台线程：Steam 三级失败后回退到 SteamDB，命中即停止
        calls: list[str] = []
        loader_dest = tmp / "loader.jpg"

        def fake_fetch(url, dest_path, **_kw):
            calls.append(url)
            if "fastly" in url:
                Path(dest_path).write_bytes(jpg)
                return Path(dest_path)
            return None

        with mock.patch.object(workers, "fetch_image", side_effect=fake_fetch):
            loader = workers.HeaderLoader([("730", hs.remote_candidates("730"), loader_dest)])
            got = []
            loader.loaded.connect(lambda a, p, s: got.append((a, p, s)))
            loader.run()
        assert len(got) == 1 and got[0][2] == hs.LEVEL_STEAMDB, "应在 SteamDB 级命中"
        assert len(calls) == 4 and "fastly" in calls[-1], "应按顺序回退且命中后停止"

        # 本地缓存存在时完全不联网
        with mock.patch.object(workers, "fetch_image") as no_net:
            loader2 = workers.HeaderLoader([("730", hs.header_plan(
                "730", "", cache_root=cache, config_root=cfg, root=tmp), tmp / "loader2.jpg")])
            got2 = []
            loader2.loaded.connect(lambda a, p, s: got2.append((a, p, s)))
            loader2.run()
        assert got2 and got2[0][2] == hs.LEVEL_LOCAL and not no_net.called
    print("头图来源链：本地 → Steam → SteamDB → 其他第三方 顺序与回退验证通过")

    # ---- 头图懒加载：只排队可视区域，滚动重排优先级，旧任务让位 ----
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        keys = [f"id{i}" for i in range(8)]
        lazy_items = []
        for k in keys + ["new"]:
            (tmp / f"{k}.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 300)
        for k in keys:
            lazy_items.append((
                k, [hs.HeaderCandidate(hs.LEVEL_LOCAL, path=tmp / f"{k}.png")], tmp / f"{k}.jpg"
            ))
        lazy = workers.HeaderLoader(lazy_items, persistent=True)
        assert lazy._order == [], "懒加载启动时不该排队任何游戏"
        lazy.set_visible(["id5", "id6"])
        assert lazy._order == ["id5", "id6"], "懒加载只应排队当前可视区，未看过的游戏不排队"
        lazy.set_visible(["id2"])
        assert lazy._order == ["id2", "id5", "id6"], \
            "新可视区应插到队首，看过的区域降到队尾而非丢弃"

        seen: list[str] = []

        def fake_lazy_try(cand, dest, proxies):
            seen.append(dest.stem)
            if len(seen) == 2:
                lazy.stop()       # 处理完两个可视区任务就结束，避免常驻 wait
            return dest

        with mock.patch.object(workers.HeaderLoader, "_try", staticmethod(fake_lazy_try)):
            lazy.set_visible(["id7"])
            lazy.run()
        assert seen == ["id7", "id2"], f"应按可视区优先级处理，实际 {seen}"
        assert len(seen) < len(keys), "懒加载不应把整库游戏都跑一遍"

        # 已滚出视口、且队列里有可视区任务时，网络候选之间让位
        yielder_items = [
            ("old", [
                hs.HeaderCandidate(hs.LEVEL_STEAM, url="https://example.com/a.jpg"),
                hs.HeaderCandidate(hs.LEVEL_STEAMDB, url="https://example.com/b.jpg"),
            ], tmp / "old.jpg"),
            ("new", [hs.HeaderCandidate(hs.LEVEL_LOCAL, path=tmp / "new.png")], tmp / "new.jpg"),
        ]
        yielder = workers.HeaderLoader(yielder_items, persistent=True)
        yield_order: list[str] = []

        def fake_yield_try(cand, dest, proxies):
            if dest.stem == "old":
                yield_order.append("old-try")
                yielder.set_visible(["new"])   # 用户滚动，新游戏进入视口
                return None
            yield_order.append("new-done")
            yielder.stop()
            return dest

        with mock.patch.object(workers.HeaderLoader, "_try", staticmethod(fake_yield_try)):
            yielder.set_visible(["old"])
            yielder.run()
        assert yield_order == ["old-try", "new-done"], f"旧任务应让位给新可视区：{yield_order}"
        assert yielder._cursor.get("old") == 1, "让位应记录候选进度，回来不重复请求"
    print("头图懒加载：可视区优先、队尾保序、旧任务让位验证通过")

    # 窗口可视区域计算：R18 Only 档列表可滚动，上下滚动应得到不同的 APPID 集合
    switch.btn_r18.click()
    app.processEvents()
    bar = window.game_scroll.verticalScrollBar()
    assert bar.maximum() > 0, "R18 Only 档列表应可滚动"
    bar.setValue(0)
    app.processEvents()
    top_ids = window._visible_appids()
    assert top_ids and top_ids[0] == window.current_appid, "选中游戏应排最前"
    assert len(top_ids) < len(window.games), "可视区域不该包含整库游戏"
    bar.setValue(bar.maximum())
    app.processEvents()
    bottom_ids = window._visible_appids()
    assert set(top_ids) != set(bottom_ids), "滚动后可视区域应变化"
    assert bottom_ids[0] == window.current_appid, "详情大图始终最优先"
    bar.setValue(0)
    switch.btn_all.click()
    app.processEvents()
    print(f"可视区域：顶部 {len(top_ids)} 项 / 底部 {len(bottom_ids)} 项，共 {len(window.games)} 款游戏")

    # ---- Archive.org 条目页：自动解析直链 + 手动下载兜底 ----
    from src import archiveorg, netdisk  # noqa: E402
    from src.downloader import DownloadError, DownloadResult  # noqa: E402
    from src.ui import workers as wu  # noqa: E402

    assert archiveorg.is_archive_item("https://archive.org/details/king_exit_cn_patch") == "king_exit_cn_patch"
    assert archiveorg.is_archive_item("https://archive.org/download/king_exit_cn_patch/") == "king_exit_cn_patch"
    assert archiveorg.is_archive_item("https://archive.org/download/id/patch.zip") is None
    assert archiveorg.is_archive_item("https://example.com/details/id") is None
    assert netdisk.classify_url("https://archive.org/details/king_exit_cn_patch") == ("netdisk", "archive.org")
    assert netdisk.provider_name("https://archive.org/details/king_exit_cn_patch") == "Internet Archive"

    meta_resp = mock.Mock()
    meta_resp.raise_for_status.return_value = None
    meta_resp.json.return_value = {"files": [
        {"name": "_meta.xml", "size": "100", "source": "metadata"},
        {"name": "cover.jpg", "size": "100", "source": "original"},
        {"name": "King_Exit_CN_mac.zip", "size": "999999999", "source": "original"},
        {"name": "King Exit CN Patch v1.20 win.zip", "size": "296000000", "source": "original"},
        {"name": "old_patch.7z", "size": "100", "source": "original"},
        {"name": "derived.zip", "size": "999999999", "source": "derivative"},
        {"name": "secret.zip", "size": "999", "source": "original", "private": "true"},
    ]}
    with mock.patch("src.archiveorg.requests.get", return_value=meta_resp):
        links = archiveorg.resolve_direct_urls("https://archive.org/details/king_exit_cn_patch")
    assert len(links) == 2, "应只剩两个合格的 Windows 原始压缩包"
    assert "win.zip" in links[0] and "%20" in links[0], "Windows 包应排第一且文件名已编码"
    assert all("mac" not in u.lower() and "derived" not in u and "_meta" not in u
               and ".jpg" not in u and "secret" not in u for u in links)
    with mock.patch("src.archiveorg.requests.get", side_effect=OSError("offline")):
        assert archiveorg.resolve_direct_urls("https://archive.org/details/x") == []
    print("Archive.org 直链解析：元数据筛选、Windows 优先、URL 编码、离线回退通过")

    archive_ids = ["4466620", "712840", "1794780", "720240", "680320"]
    for aid in archive_ids:
        g = next(x for x in window.games if x.appid == aid)
        p = g.patches[0]
        assert p.is_archive_item and not p.is_netdisk, f"{aid} 应能自动解析且不是手动来源"
        assert p.source_label == "Archive.org" and p.cert_kind == "", f"{aid} 来源标签/认证不对"
        assert g.is_r18_game, f"{aid} 应归属 R18 Only 档"
        assert p.url.startswith("https://archive.org/details/"), f"{aid} 主地址应为条目页"
    # 用户确认：king_exit_cn_patch 同样是 R18 补丁，5 个 Archive.org 条目统一归 R18 Only 档
    assert all(
        next(x for x in window.games if x.appid == aid).patches[0].category is PatchCategory.R18
        for aid in archive_ids
    ), "5 个 Archive.org 补丁应全部为 R18 分类"

    switch.btn_r18.click()
    app.processEvents()
    window.select_game("4466620")
    app.processEvents()
    card = next(iter(window.cards.values()))
    assert not card.netdisk_button.isHidden(), "Archive.org 卡片应保留打开下载页的手动入口"
    assert card.install_button.text() == "安装补丁", "Archive.org 应走自动下载而非手动选文件"
    window.grab().save(str(ROOT / "assets" / "preview_archive.png"), "PNG")

    # King Exit：用户确认 king_exit_cn_patch 也是 R18 补丁，卡片徽标应显示「R18 包」
    window.select_game("712840")
    app.processEvents()
    king_card = next(iter(window.cards.values()))
    king_tag = king_card.findChild(QLabel, "patchTag")
    assert king_tag is not None and king_tag.text() == "R18 包", \
        "King Exit 卡片应显示「R18 包」徽标"
    assert not king_card.isHidden(), "R18 Only 档下 King Exit 补丁卡片应可见"
    window.grab().save(str(ROOT / "assets" / "preview_king_exit.png"), "PNG")
    print("King Exit：king_exit_cn_patch 已按 R18 补丁显示")

    switch.btn_all.click()
    app.processEvents()
    print("Archive.org：5 款新游戏配置、来源标签、无认证与卡片按钮验证通过")

    # 用户按说明把 url 改成单文件直链时，不能被误判成「手动下载源」
    from src.models import PatchEntry  # noqa: E402
    direct_patch = PatchEntry(
        id="d", name="d",
        url="https://archive.org/download/king_exit_cn_patch/King_Exit_CN.zip",
    )
    assert not direct_patch.is_netdisk and not direct_patch.is_archive_item
    assert direct_patch.source_label == "Archive.org"
    assert direct_patch.all_urls == [direct_patch.url]

    # 「复制链接并打开下载页」手动入口：全部 mock，不碰剪贴板也不启动浏览器
    with mock.patch.object(netdisk, "copy_to_clipboard", return_value=True), \
         mock.patch.object(netdisk.os, "startfile") as opener:
        result = netdisk.handle_netdisk(
            "https://archive.org/details/king_exit_cn_patch", log_cb=lambda _m: None
        )
    assert result["ok"] and result["provider"] == "Internet Archive" and opener.called
    assert netdisk.classify_url("https://pan.baidu.com/s/abc?pwd=1234") == ("netdisk", "pan.baidu.com")
    print("Archive.org：单文件直链边界与手动打开下载页入口验证通过")

    # 安装队列确实把条目页换成解析出的直链，且不把 HTML 页面当补丁包
    with tempfile.TemporaryDirectory() as td:
        tmp2 = Path(td)
        a_patch = next(x for x in window.games if x.appid == "4466620").patches[0]
        worker = wu.PatchWorker(
            a_patch, tmp2, tmp2 / "cache", tmp2 / "downloads", root=tmp2, reuse=False
        )
        seen: list[str] = []

        def fake_download(url, _dest, **_kw):
            seen.append(url)
            return DownloadResult(path=tmp2 / "fake.zip", size=1, filename="fake.zip")

        direct = [
            "https://archive.org/download/si-ni-sistar-2-patch-v-1-3-0-win/Patch_win.zip",
            "https://archive.org/download/si-ni-sistar-2-patch-v-1-3-0-win/Patch_win.7z",
        ]
        with mock.patch.object(wu, "resolve_direct_urls", return_value=direct), \
             mock.patch.object(wu, "download", side_effect=fake_download):
            worker._resolve_package("4466620", tmp2 / "downloads" / "4466620")
        assert seen and seen[0] == direct[0], "应优先下载解析出的第一条直链"
        assert all("details" not in u for u in seen), "条目页 HTML 不应进入下载队列"

        with mock.patch.object(wu, "resolve_direct_urls", return_value=[]):
            try:
                worker._resolve_package("4466620", tmp2 / "downloads" / "4466620")
            except DownloadError as exc:
                assert "Archive.org" in str(exc)
            else:
                raise AssertionError("解析失败时应提示改用手动下载")
    print("Archive.org 安装队列：直链替换与解析失败回退验证通过")

    # 金山文档（kdocs.cn）手动下载源 + 需手动跑 cmd 脚本的汉化补丁
    assert netdisk.classify_url("https://www.kdocs.cn/l/cnJBmdQaQ8K3") == ("netdisk", "kdocs.cn")
    assert netdisk.provider_name("https://www.kdocs.cn/l/cmUOpQrgltuz") == "金山文档"
    with mock.patch.object(netdisk, "copy_to_clipboard", return_value=True), \
         mock.patch.object(netdisk.os, "startfile") as kd_opener:
        kd_result = netdisk.handle_netdisk(
            "https://www.kdocs.cn/l/cnJBmdQaQ8K3", log_cb=lambda _m: None
        )
    assert kd_result["ok"] and kd_result["provider"] == "金山文档" and kd_opener.called
    for aid, script in (("609150", "install.cmd"), ("645730", "INSTALL.cmd")):
        g = next(x for x in window.games if x.appid == aid)
        p = g.patches[0]
        assert p.category is PatchCategory.LANGUAGE and not g.is_r18_game, \
            f"{aid} 应为一般向汉化补丁"
        assert p.is_netdisk and p.source_label == "金山文档", f"{aid} 来源识别不对"
        assert p.url.startswith("https://www.kdocs.cn/l/"), f"{aid} 下载页不对"
        assert p.strip_root is False, f"{aid} 必须保留补丁文件夹供 cmd 脚本使用"
        assert p.post_note and script in p.post_note, f"{aid} 缺少运行脚本的提示"
        assert p.cert_kind == "" and p.local_file == "", f"{aid} 不应预填本地包路径"
        assert not window.items[aid].isHidden(), f"{aid} 应在一般向档可见"
    assert visible_count() == len(general), "一般向档可见数量应与一般向游戏数一致"
    assert not window.items["609150"].isHidden() and not window.items["645730"].isHidden(), \
        "两款金山文档汉化补丁应在一般向档可见"
    window.select_game("609150")
    app.processEvents()
    kd_card = next(iter(window.cards.values()))
    assert not kd_card.netdisk_button.isHidden(), "金山文档卡片应显示打开下载页按钮"
    assert kd_card.install_button.text() == "选择文件并安装"
    window.grab().save(str(ROOT / "assets" / "preview_kdocs.png"), "PNG")
    print("金山文档：2 款汉化补丁、手动下载源、脚本提示与一般向档可见验证通过")

    # 手动下载源新流程：选文件 -> 移动到归档目录 -> 再进入安装队列
    from PySide6.QtWidgets import QFileDialog  # noqa: E402
    kd_game = next(x for x in window.games if x.appid == "609150")
    kd_patch = kd_game.patches[0]
    window.select_game("609150")
    app.processEvents()
    with tempfile.TemporaryDirectory() as td:
        tmp4 = Path(td)
        user_dir = tmp4 / "user_downloads"
        user_dir.mkdir()
        payload = b"PK\x03\x04fake-patch"
        src = user_dir / "SO4-CN-Delta-r2.zip"
        src.write_bytes(payload)
        drop_root = tmp4 / "downloads"

        with mock.patch.object(window, "downloads_root", drop_root), \
             mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(src), "")):
            dest = window._choose_local_package(kd_patch, kd_game)
        assert dest == drop_root / "609150" / "SO4-CN-Delta-r2.zip"
        assert dest.exists() and dest.read_bytes() == payload
        assert not src.exists(), "应移动补丁包而不是保留源文件"
        assert kd_patch.local_file == str(dest), "应写入归档后的路径供安装队列使用"

        # 文件已在归档目录时不重复移动
        with mock.patch.object(window, "downloads_root", drop_root), \
             mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(dest), "")):
            assert window._choose_local_package(kd_patch, kd_game) == dest
        assert dest.exists()

        # 取消选择不进队列；确认选择后才进队列
        with mock.patch.object(window, "downloads_root", drop_root), \
             mock.patch.object(QFileDialog, "getOpenFileName", return_value=("", "")), \
             mock.patch.object(window, "_start_queue") as cancel_queue:
            window._install_one(kd_patch.id)
            assert not cancel_queue.called, "取消选择不应进入安装队列"

        payload2 = b"PK\x03\x04second-patch"
        src2 = user_dir / "SO4-CN-Delta-r2.zip"
        src2.write_bytes(payload2)
        with mock.patch.object(window, "downloads_root", drop_root), \
             mock.patch.object(QFileDialog, "getOpenFileName", return_value=(str(src2), "")), \
             mock.patch.object(window, "_start_queue") as one_queue:
            window._install_one(kd_patch.id)
            assert one_queue.called and one_queue.call_args[0][0][0] is kd_patch
            files = sorted((drop_root / "609150").iterdir())
            assert len(files) == 2, "同名包应另取名字，不应互相覆盖"
            assert {f.read_bytes() for f in files} == {payload, payload2}

        # 批量安装：手动下载源选好文件后与其它补丁一起进队列
        src3 = user_dir / "SO4-CN-Delta-r2.zip"
        src3.write_bytes(payload)
        # 批量安装：手动下载源选好文件后与其它补丁一起进队列。
        # 同一游戏可能有多个手动下载补丁，逐个弹文件选择会消耗临时文件（第二个就选不到了，
        # 还会弹「文件无效」模态框卡住无人值守的测试），这里直接替掉选择逻辑。
        with mock.patch.object(window, "downloads_root", drop_root), \
             mock.patch.object(window, "_choose_local_package",
                               return_value=drop_root / "609150" / "picked.zip") as chooser, \
             mock.patch.object(window, "_start_queue") as all_queue:
            window._install_all()
            assert all_queue.called and kd_patch in all_queue.call_args[0][0]
            assert chooser.called, "批量安装应逐个为手动下载补丁选择文件"
    print("手动下载源：选择文件 -> 移动归档 -> 继续安装（单个 / 批量 / 取消）验证通过")

    # ---- 本地添加向导：选补丁 → 反查 APPID → 自动刮削 → 生成配置 ----
    from PySide6.QtWidgets import QDialog  # noqa: E402
    from src import local_add as la  # noqa: E402
    from src import steam as steam_mod  # noqa: E402
    from src.ui import main_window as mw_mod_add  # noqa: E402
    from src.ui.add_local_dialog import AddLocalDialog  # noqa: E402
    from src.ui.help_text import CONFIG_HELP  # noqa: E402

    topbar_button_texts = [b.text() for b in topbar.findChildren(QPushButton)]
    assert "本地添加…" not in topbar_button_texts, "顶栏不应再出现「本地添加」按钮（已收进设置）"
    assert "add_local" in settings_dlg_tools, "设置里缺少「本地添加」入口"
    assert "本地添加向导" in CONFIG_HELP, "配置说明里缺少本地添加向导章节"

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        wizard_root = tmp / "app"
        (wizard_root / "config").mkdir(parents=True)
        user_dir = tmp / "dl"
        user_dir.mkdir()
        pkg_a = user_dir / "MyGame_简体中文汉化补丁.zip"
        pkg_a.write_bytes(b"PK\x03\x04wizard-a")
        pkg_b = user_dir / "MyGame_R18_Uncensored.7z"
        pkg_b.write_bytes(b"7z\xbc\xaf\x27\x1cwizard-b")

        lib = tmp / "steamlib"
        apps = lib / "steamapps"
        game_dir = apps / "common" / "My Game"
        game_dir.mkdir(parents=True)
        (apps / "appmanifest_889900.acf").write_text(
            '"AppState"\n{\n  "appid"  "889900"\n  "name"  "My Game"\n'
            '  "installdir"  "My Game"\n}\n', encoding="utf-8"
        )

        dlg = AddLocalDialog(wizard_root, steam_mod.SteamInfo(lib, [lib]), window)
        with mock.patch.object(QFileDialog, "getOpenFileNames",
                               return_value=([str(pkg_a), str(pkg_b)], "")):
            dlg._add_files()
        assert len(dlg._specs) == 2 and dlg.file_table.rowCount() == 2, "补丁未加入表格"
        assert dlg._specs[0].category == "language", "汉化包应自动识别为语言包"
        assert dlg._specs[1].category == "r18", "R18 包应自动识别"
        assert dlg.btn_ok.isEnabled() is False, "还没定位游戏时不应允许生成"

        # 用户可覆盖自动识别结果
        dlg.file_table.item(0, 1).setText("我的汉化包")
        cat_combo = dlg.file_table.cellWidget(1, 3)
        cat_combo.setCurrentIndex(cat_combo.findData("other"))

        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=str(game_dir)):
            dlg._browse_dir()
        assert dlg.appid_edit.text() == "889900", "安装目录未反查到 APPID"
        assert "appmanifest" in dlg.detect_label.text(), "未显示反查来源"
        assert dlg.btn_ok.isEnabled(), "定位完成后生成按钮应可用"

        store_fake = la.GameMeta(
            appid="889900", name="刮削来的中文游戏名",
            header_url="https://cdn.cloudflare.steamstatic.com/steam/apps/889900/header.jpg",
            description="商店简介",
        )

        def fake_header(url, dest, **_kw):
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b"\xff\xd8\xff" + b"0" * 600)
            return Path(dest)

        with mock.patch.object(la, "fetch_store_meta", return_value=store_fake), \
             mock.patch.object(la, "fetch_image", side_effect=fake_header), \
             mock.patch.object(la.steam, "locate_game", return_value=steam_mod.GamePathResult(
                 game_dir, "已从游戏库自动定位", "My Game")):
            dlg._on_generate()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and dlg.result is None:
                app.processEvents()
                time.sleep(0.01)
            if dlg._worker is not None:
                dlg._worker.wait(5000)
            app.processEvents()

        assert dlg.result is not None and dlg.result.ok, "向导未成功生成配置"
        assert dlg.result.appid == "889900" and not dlg.result.appended
        import json  # noqa: E402
        generated = json.loads(dlg.result.config_path.read_text(encoding="utf-8"))
        assert generated["name"] == "刮削来的中文游戏名", "游戏名未写入刮削结果"
        assert generated["installDir"] == str(game_dir), "安装目录未写入配置"
        assert len(generated["patches"]) == 2, "两个补丁都应写进配置"
        assert generated["patches"][0]["name"] == "我的汉化包", "用户改过的名称应保留"
        assert generated["patches"][1]["category"] == "other", "用户改过的分类应保留"
        assert all(p["url"] == "" and p["localFile"] for p in generated["patches"]), \
            "本地补丁应只写 localFile"
        assert not pkg_a.exists() and not pkg_b.exists(), "补丁包应被移动到归档目录"
        assert all((wizard_root / p["localFile"]).exists() for p in generated["patches"])
        assert (wizard_root / "cache" / "headers" / "889900.jpg").exists(), "头图未被刮削缓存"
        assert any("刮削" in line for line in dlg.log_view.toPlainText().splitlines())
        config_check = window.store.__class__(wizard_root / "config").reload()
        assert not config_check.errors and len(config_check.games) == 1, \
            "向导生成的配置应能被程序直接扫描加载"
        assert config_check.games[0].patches[0].has_local
        dlg.grab().save(str(ROOT / "assets" / "preview_add_local.png"), "PNG")
        dlg.close()

    # 主窗口接入：向导返回后写日志、重载并选中新条目（不改动真实配置）
    fake_result = la.AddEntryResult(
        ok=True, appid="696180", config_path=ROOT / "config" / "696180.json",
        added_count=1, meta=la.GameMeta(appid="696180", name="Bullet Witch"),
        logs=["[本地添加] 集成测试日志"], hidden_in_all_age=False,
    )

    class FakeAddDialog:
        def __init__(self, *_args, **_kwargs):
            self.result = fake_result
            self.final_summary = "集成测试摘要"

        def exec(self):
            return QDialog.Accepted

    with mock.patch.object(mw_mod_add, "AddLocalDialog", FakeAddDialog):
        window._show_add_local()
        app.processEvents()
    assert "[本地添加] 集成测试日志" in window.log_view.toPlainText(), "日志未回写主窗口"
    assert window.current_appid == "696180", "生成后未自动选中新条目"
    print("本地添加：向导生成配置、自动刮削、APPID 反查与主窗口接入验证通过")

    # 可能需要代理网络：蓝色地球徽标、悬浮提示与手动/自动识别
    from src.models import GameConfig  # noqa: E402
    from src.ui.widgets import PatchCard, make_proxy_badge  # noqa: E402
    import json  # noqa: E402

    globe = make_proxy_badge()
    pm = globe.pixmap()
    assert globe.objectName() == "proxyBadge", "地球徽标 objectName 不正确"
    assert globe.property("proxyGlobe") is True, "地球徽标属性不正确"
    assert globe.toolTip() == "可能需要代理网络", "地球徽标悬浮提示不符"
    assert pm is not None and not pm.isNull(), "地球徽标图标未绘制"
    img = pm.toImage()
    has_blue = any(
        (c := img.pixelColor(x, y)).alpha() > 200
        and c.blue() > c.red() + 40 and c.blue() > 120
        for y in range(img.height()) for x in range(img.width())
    )
    assert has_blue, "代理提示应为蓝色地球图标（而非旧的琥珀色三角警告）"

    def proxy_cfg(appid):
        p = ROOT / "config" / f"{appid}.json"
        return GameConfig.from_dict(json.loads(p.read_text(encoding="utf-8")), p)

    cb = proxy_cfg("1145360")  # CodeBay 汉化：配置里显式 needsProxy
    assert cb.patches[0].needs_proxy is True and cb.patches[0].proxy_recommended, \
        "CodeBay 补丁应标记为可能需要代理"
    cb_card = PatchCard(cb.patches[0])
    cb_warns = cb_card.findChildren(QLabel, "proxyBadge")
    assert len(cb_warns) == 1, "CodeBay 卡片应显示 1 个 地球徽标"
    assert cb_warns[0].toolTip() == "可能需要代理网络"

    gd = proxy_cfg("1011940")  # Google Drive：按海外域名自动识别
    assert gd.patches[0].proxy_recommended, "Google Drive 应自动识别为可能需要代理"
    bd = proxy_cfg("638970")   # 百度网盘：国内来源不标
    assert not any(p.proxy_recommended for p in bd.patches), "百度网盘不应打代理标"
    print("代理提示：CodeBay 手动标 / Google Drive 自动标 / 国内源不标 / 地球徽标与悬浮提示验证通过")

    # ---- 游戏库标题旁的小刷新按钮 ----
    refresh = window.btn_library_refresh
    assert refresh.objectName() == "libraryRefresh", "小刷新按钮 objectName 不正确"
    assert refresh.text() == "", "小刷新按钮应是纯图标，不带文字"
    assert refresh.width() <= 24 and refresh.height() <= 24, "小刷新按钮应保持小尺寸"
    assert not refresh.icon().isNull(), "小刷新按钮应有自绘刷新图标"
    assert refresh.isVisible() and refresh.isEnabled(), "小刷新按钮应可见可用"
    assert "重新扫描" in refresh.toolTip(), "小刷新按钮缺少悬浮说明"
    # 标题行不能被挤爆：刷新按钮在标题与三档开关之间，右侧开关与计数仍在侧栏内
    sidebar = window.mode_switch.parentWidget()
    assert refresh.x() > 0 and refresh.x() + refresh.width() <= window.mode_switch.x(), \
        "小刷新按钮与三档开关重叠"
    assert window.library_count.x() + window.library_count.width() <= sidebar.width() - 6, \
        "加入刷新按钮后游戏库计数被挤出侧栏"
    before = len(window.games)
    with mock.patch.object(window, "reload_configurations", wraps=window.reload_configurations) as reloaded:
        refresh.click()
        app.processEvents()
        assert reloaded.call_count == 1, "点击小刷新按钮应触发一次重新扫描"
    assert len(window.games) == before, "刷新后游戏数应保持不变"
    assert "已重新扫描 config/" in window.log_view.toPlainText(), "刷新后应写入日志反馈"
    print(f"游戏库小刷新按钮：{refresh.width()}x{refresh.height()} 纯图标、标题行未溢出、"
          f"点击重扫 {before} 款游戏验证通过")

    # 冒烟测试不应改动用户的真实设置
    if original_settings is None:
        settings_path.unlink(missing_ok=True)
    else:
        settings_path.write_bytes(original_settings)
    backup_path.unlink(missing_ok=True)

    window.grab().save(str(out), "PNG")
    # 前面若干用例会留下「任务进行中」的状态，closeEvent 遇到它会弹模态确认框，
    # 无人值守跑测试时就会永久卡在对话框上。关窗前先把状态清干净。
    if getattr(window, "_busy", False):
        window._cancel_current()
        app.processEvents()
        window._busy = False
    for attr in ("_worker", "_header_loader", "_repo_sync", "_update_checker", "_update_dl"):
        worker = getattr(window, attr, None)
        if worker is not None and hasattr(worker, "isRunning") and worker.isRunning():
            for stop_name in ("cancel", "stop"):
                if hasattr(worker, stop_name):
                    getattr(worker, stop_name)()
                    break
            worker.wait(3000)
    window.close()

    # Steam Deck 布局回归：Linux 通用按钮规则不能把简繁胶囊撑爆，
    # 也不能通过样式表级联把设置对话框撑到比 800px 屏幕还高。
    from types import SimpleNamespace
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    from src.ui import theme as ui_theme
    from src.ui.settings_dialog import SettingsDialog
    from src.ui.widgets import LangSwitch
    from steamos.ui.deck_theme import deck_qss
    from steamos.ui.linux_layout import _tune_lang_switch

    deck = SimpleNamespace(
        touch_first=True, compact=True, height=800, width=1280, scale=1.0,
        label=lambda: "Deck 游戏模式", desktop_env="kde", session="game")
    host = QWidget()
    host.setStyleSheet(deck_qss(ui_theme.QSS, deck))
    root = QWidget(host)
    root.setObjectName("root")
    row = QVBoxLayout(root)
    switch = LangSwitch(parent=root)
    row.addWidget(switch)
    _tune_lang_switch(SimpleNamespace(lang_switch=switch), deck)
    host.show()
    app.processEvents()
    switch.ensurePolished()
    for btn in (switch.btn_hans, switch.btn_hant):
        assert btn.y() >= 0 and btn.y() + btn.height() <= switch.height(), \
            "Deck 上简/繁按钮溢出胶囊"
        assert btn.height() >= 18, "Deck 上简/繁按钮被压得太扁"
    dlg = SettingsDialog(window.root, host)
    dlg.show()
    app.processEvents()
    dlg.ensurePolished()
    assert dlg.height() <= 720, f"Deck 上设置对话框过高：{dlg.height()}px"
    assert all(b.height() <= 42 for b in dlg.tool_buttons.values()), \
        "设置对话框按钮被主窗口样式撑高"
    print(f"Deck 布局：简繁胶囊 {switch.width()}x{switch.height()} 不溢出、"
          f"设置对话框 {dlg.width()}x{dlg.height()} 不被撑高 验证通过")
    dlg.close()
    host.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
