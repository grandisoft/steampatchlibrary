"""R18 补丁语言核对回归测试（语言归一 / Steam 清单解析 / 安装前拦截）。

运行： QT_QPA_PLATFORM=offscreen python tools/language_test.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch as mock_patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import language as L  # noqa: E402
from src.models import GameConfig, PatchCategory, PatchEntry  # noqa: E402

PASS = 0


def check(label: str, condition: bool) -> None:
    global PASS
    if not condition:
        raise AssertionError(f"FAIL: {label}")
    PASS += 1
    print(f"  [ok] {label}")


MANIFEST_JP = """\"AppState\"
{
\t\"appid\"\t\t\"123\"
\t\"name\"\t\t\"某游戏\"
\t\"installdir\"\t\t\"SomeGame\"
\t\"UserConfig\"
\t{
\t\t\"language\"\t\t\"japanese\"
\t}
\t\"MountedConfig\"
\t{
\t\t\"language\"\t\t\"japanese\"
\t}
}
"""

MANIFEST_NO_LANG = """\"AppState\"
{
\t\"appid\"\t\t\"456\"
\t\"name\"\t\t\"没设过语言的游戏\"
\t\"installdir\"\t\t\"NoLang\"
}
"""

LOCALCONFIG = """\"UserLocalConfigStore\"
{
\t\"Software\"
\t{
\t\t\"Valve\"
\t\t{
\t\t\t\"Steam\"
\t\t\t{
\t\t\t\t\"apps\"
\t\t\t\t{
\t\t\t\t\t\"456\"
\t\t\t\t\t{
\t\t\t\t\t\t\"LastPlayed\"\t\t\"1700000000\"
\t\t\t\t\t\t\"Language\"\t\t\"schinese\"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
"""


def patch_entry(**extra) -> dict:
    data = {
        "id": "r18-1",
        "name": "R18 补丁",
        "url": "https://example.com/r18.zip",
        "category": "r18",
        "type": "archive",
    }
    data.update(extra)
    return data


def game_config(patches: list[dict], **extra) -> dict:
    data = {
        "appid": "123",
        "name": "某游戏",
        "header": "https://cdn.cloudflare.steamstatic.com/steam/apps/123/header.jpg",
        "patches": patches,
    }
    data.update(extra)
    return data


def test_normalize() -> None:
    print("\n[语言写法归一]")
    check("Steam 代码原样识别", L.normalize_language("schinese") == "schinese")
    check("大小写与空格容错", L.normalize_language("  Japanese ") == "japanese")
    check("两字母代码 jp → japanese", L.normalize_language("jp") == "japanese")
    check("ja → japanese", L.normalize_language("ja") == "japanese")
    check("中文「日文」→ japanese", L.normalize_language("日文") == "japanese")
    check("中文「简体中文」→ schinese", L.normalize_language("简体中文") == "schinese")
    check("zh-TW → tchinese", L.normalize_language("zh-TW") == "tchinese")
    check("带括号说明也能取到语言", L.normalize_language("japanese (uncensored)") == "japanese")
    check("未知写法归零（不参与比对）", L.normalize_language("klingon") == "")
    check("「不限语言」不算限定", L.normalize_language("multi") == "")
    check("空串不参与比对", L.normalize_language("") == "")
    check("标签给中文名", L.language_label("japanese") == "日语")
    check("标签识别别名", L.language_label("简体中文") == "简体中文")
    check("识别不了的写法原样显示", L.language_label("Klingon") == "Klingon")


def test_vdf() -> None:
    print("\n[Steam 清单解析]")
    check("UserConfig.language", L.manifest_language(MANIFEST_JP) == "japanese")
    check("没有语言字段时返回空", L.manifest_language(MANIFEST_NO_LANG) == "")
    mounted_only = MANIFEST_JP.replace('"UserConfig"', '"Unused"')
    check("UserConfig 缺失时退回 MountedConfig",
          L.manifest_language(mounted_only) == "japanese")
    check("localconfig.vdf 取到应用语言",
          L.local_config_language(LOCALCONFIG, "456") == "schinese")
    check("localconfig 里没有该 APPID 时返回空",
          L.local_config_language(LOCALCONFIG, "999") == "")
    check("VDF 花括号嵌套不会错位",
          L.parse_vdf(LOCALCONFIG)["UserLocalConfigStore"]["Software"]["Valve"]["Steam"]
          ["apps"]["456"]["Language"] == "schinese")


def test_detect() -> None:
    print("\n[游戏语言探测]")
    with tempfile.TemporaryDirectory(prefix="spl-lang-") as td:
        lib = Path(td) / "SteamLibrary"
        (lib / "steamapps").mkdir(parents=True)
        (lib / "steamapps" / "appmanifest_123.acf").write_text(
            MANIFEST_JP.replace('"123"', '"123"'), encoding="utf-8")
        check("从 appmanifest 读到 japanese", L.detect_game_language("123", [lib]) == "japanese")
        check("清单里没有该 APPID 时返回空", L.detect_game_language("777", [lib]) == "")
        check("override 优先于清单",
              L.detect_game_language("123", [lib], override="简体中文") == "schinese")

        # userdata 兜底：清单里没写过语言，但本地配置里有
        (lib / "steamapps" / "appmanifest_456.acf").write_text(
            MANIFEST_NO_LANG, encoding="utf-8")
        check("清单无语言字段时返回空", L.detect_game_language("456", [lib]) == "")
        account = lib / "userdata" / "12345678" / "config"
        account.mkdir(parents=True)
        (account / "localconfig.vdf").write_text(LOCALCONFIG, encoding="utf-8")
        check("清单读不到时用 userdata 兜底",
              L.detect_game_language("456", [lib], steam_path=lib) == "schinese")
        check("路径不可读不会抛异常（返回空串）",
              L.detect_game_language("456", [Path(td) / "不存在"]) == "")


def test_models() -> None:
    print("\n[配置字段]")
    entry = PatchEntry.from_dict(patch_entry(language="日文"), 0)
    check("补丁 language 字段被读入", entry.language == "日文")
    check("补丁别名 lang 也能读", PatchEntry.from_dict(patch_entry(lang="jp"), 1).language == "jp")
    check("未声明语言时为空串", PatchEntry.from_dict(patch_entry(), 2).language == "")
    check("默认不做强制核对（非 R18）",
          PatchEntry.from_dict(patch_entry(category="language", language="japanese"),
                               3).require_language is False)
    check("requireLanguage 可开启强制核对",
          PatchEntry.from_dict(patch_entry(category="language", language="japanese",
                                           requireLanguage=True), 4).require_language is True)
    check("requireLanguage 字符串写法也认",
          PatchEntry.from_dict(patch_entry(category="language", language="japanese",
                                           requireLanguage="true"), 5).require_language is True)
    check('requireLanguage: "false" 不会误判为真',
          PatchEntry.from_dict(patch_entry(category="language", language="japanese",
                                           requireLanguage="false"), 6).require_language is False)
    cfg = GameConfig.from_dict(game_config([patch_entry(language="japanese")],
                                           language="tchinese"), Path("123.json"))
    check("游戏级 language 被读入", cfg.language == "tchinese")
    check("补丁仍然持有自己的语言", cfg.patches[0].language == "japanese")
    check("分类仍是 R18", cfg.patches[0].category is PatchCategory.R18)

    # 分享串 / 配置包都要把语言字段带过去，否则对方导入后核对就失效
    from src import config_share as cs  # noqa: E402
    token = cs.encode_game("123", game_config([patch_entry(language="japanese",
                                                          requireLanguage=True)],
                                              language="tchinese"))
    decoded = dict(cs.decode_share(token))["123"]
    check("分享串保留补丁语言", decoded["patches"][0]["language"] == "japanese")
    check("分享串保留强制核对标记", decoded["patches"][0]["requireLanguage"] is True)
    check("分享串保留游戏语言", decoded["language"] == "tchinese")


def test_ui_guard() -> None:
    print("\n[安装前拦截]")
    from PySide6.QtWidgets import QApplication
    from src.ui import main_window as mw

    app = QApplication.instance() or QApplication(sys.argv)

    class Dummy:
        """只为这段逻辑存在的哑窗口：不建整库窗口，语言走配置里的 override。"""

        def __init__(self, game: GameConfig):
            self.steam_info = Mock(libraries=[], steam_path=None)
            self.current_appid = game.appid
            self._busy = False
            self.logs: list[str] = []
            self.games = [game]
            # 与真实窗口一致的取语言入口（未绑定方法，复用被调用方的实现）
            self._current_game_language = (
                lambda g: mw.SteamPatchWindow._current_game_language(self, g)
            )

        def log(self, message):
            self.logs.append(message)

        def _current_game(self):
            return self.games[0]

    with tempfile.TemporaryDirectory(prefix="spl-lang-ui-") as td:
        src = game_config(
            [
                patch_entry(id="jpn", name="日文 R18 补丁", language="japanese"),
                patch_entry(id="eng", name="英文 R18 补丁", language="english"),
                patch_entry(id="lang", name="简体中文语言包", category="language"),
            ],
            language="japanese",
        )
        cfg_path = Path(td) / "123.json"
        cfg_path.write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
        gobj = GameConfig.from_dict(src, cfg_path)
        dummy = Dummy(gobj)
        r18, eng, lang_pack = gobj.patches

        # 语言一致：不弹窗，原样放行
        with mock_patch.object(mw, "QMessageBox") as box_cls:
            kept = mw.SteamPatchWindow._confirm_patch_languages(dummy, gobj, [r18])
            check("语言一致时不弹窗", not box_cls.called and kept == [r18])
        check("一致时日志说明核对结果",
              any("一致" in x for x in dummy.logs))

        # 语言不一致且用户选择继续：补丁保留
        dummy.logs.clear()
        with mock_patch.object(mw, "QMessageBox") as box_cls:
            box = box_cls.return_value
            go_on, skip = Mock(), Mock()
            box.addButton.side_effect = [go_on, skip]
            box.clickedButton.return_value = go_on
            kept = mw.SteamPatchWindow._confirm_patch_languages(dummy, gobj, [eng])
            check("不一致时弹出确认窗口", box.exec.called)
            check("提示里写明游戏语言与补丁语言",
                  "日语" in box.setInformativeText.call_args[0][0]
                  and "英语" in box.setInformativeText.call_args[0][0])
            check("用户选「仍然继续」时补丁保留", kept == [eng])

        # 语言不一致且用户选择跳过：补丁剔除，其它补丁不受影响
        dummy.logs.clear()
        with mock_patch.object(mw, "QMessageBox") as box_cls:
            box = box_cls.return_value
            go_on, skip = Mock(), Mock()
            box.addButton.side_effect = [go_on, skip]
            box.clickedButton.return_value = skip
            kept = mw.SteamPatchWindow._confirm_patch_languages(
                dummy, gobj, [r18, eng, lang_pack])
            check("用户选「跳过」时只剔除语言不符的补丁", kept == [r18, lang_pack])
            check("跳过会写进日志", any("跳过" in x for x in dummy.logs))

        # 语言包补丁不参与核对：即使声明了别的语言也不打扰
        lang_pack.language = "english"
        with mock_patch.object(mw, "QMessageBox") as box_cls:
            kept = mw.SteamPatchWindow._confirm_patch_languages(dummy, gobj, [lang_pack])
            check("语言包不触发语言核对", not box_cls.called and kept == [lang_pack])

        # 但显式 requireLanguage: true 的普通补丁（如日文原版游戏的汉化包）要核对
        lang_pack.require_language = True
        dummy.logs.clear()
        with mock_patch.object(mw, "QMessageBox") as box_cls:
            box = box_cls.return_value
            go_on, skip = Mock(), Mock()
            box.addButton.side_effect = [go_on, skip]
            box.clickedButton.return_value = skip
            kept = mw.SteamPatchWindow._confirm_patch_languages(dummy, gobj, [lang_pack])
            check("requireLanguage 的普通补丁同样弹窗", box.exec.called)
            check("普通补丁的提示语不写成 R18",
                  "R18" not in box.setText.call_args[0][0])
            check("跳过时该补丁被剔除", kept == [])
        lang_pack.require_language = False
        lang_pack.language = ""

        # 读不到游戏语言：不弹窗，提示后放行（不能把探测失败当成不一致）
        gobj.language = ""
        dummy.steam_info = Mock(libraries=[], steam_path=None)
        with mock_patch.object(mw, "QMessageBox") as box_cls:
            kept = mw.SteamPatchWindow._confirm_patch_languages(dummy, gobj, [eng])
            check("读不到游戏语言时放行且不弹窗", not box_cls.called and kept == [eng])
        check("读不到语言会写日志提示",
              any("读不到" in x for x in dummy.logs))

        # _start_queue 的接线：全部被跳过时不启动队列
        gobj.language = "japanese"
        with mock_patch.object(mw.steam, "locate_game") as locate, \
             mock_patch.object(mw, "QMessageBox") as box_cls:
            locate.return_value = Mock(found=True, path=Path(td))
            box = box_cls.return_value
            go_on, skip = Mock(), Mock()
            box.addButton.side_effect = [go_on, skip, go_on, skip]
            box.clickedButton.return_value = skip
            fake_self = Mock()
            fake_self._busy = False
            fake_self.steam_info = dummy.steam_info
            fake_self.current_appid = "123"
            fake_self.chk_cache.isChecked.return_value = True
            fake_self._current_game.return_value = gobj
            fake_self._current_game_language = lambda _g: "japanese"
            fake_self._confirm_patch_languages = lambda g, ps: (
                mw.SteamPatchWindow._confirm_patch_languages(fake_self, g, ps)
            )
            mw.SteamPatchWindow._start_queue(fake_self, [eng])
            check("全部补丁被跳过时任务不启动", not fake_self._start_next.called)
            check("进度栏给出「已跳过」提示",
                  "已跳过" in fake_self.progress_label.setText.call_args[0][0])

    app.processEvents()
    print(f"\n语言核对回归：{PASS} 项全部通过")
    return 0


def main() -> int:
    print("R18 补丁语言核对回归")
    test_normalize()
    test_vdf()
    test_detect()
    test_models()
    return test_ui_guard()


if __name__ == "__main__":
    raise SystemExit(main())
