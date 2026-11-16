"""配置分享码（SPL2 专属混淆 / 可逆压缩 / 纯白图标 / 小窗口 / 同 APPID 并集）离线回归测试。

运行： QT_QPA_PLATFORM=offscreen python tools/config_share_test.py
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import zlib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import config_bundle as cb  # noqa: E402
from src import config_share as cs  # noqa: E402
from src.config_store import ConfigStore  # noqa: E402

PASS = 0


def check(label: str, condition: bool) -> None:
    global PASS
    if not condition:
        raise AssertionError(f"FAIL: {label}")
    PASS += 1
    print(f"  [ok] {label}")


def patch(pid: str, name: str, url: str, **extra) -> dict:
    data = {
        "id": pid, "name": name, "category": "language", "type": "archive",
        "url": url, "version": "1.0", "stripRoot": True, "backup": True,
    }
    data.update(extra)
    return data


def game(appid: str, name: str, patches: list[dict], **extra) -> dict:
    data = {
        "appid": appid, "name": name,
        "header": f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
        "patches": patches,
    }
    data.update(extra)
    return data


def write(cfg: Path, data: dict) -> None:
    (cfg / f"{data['appid']}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def read(cfg: Path, appid: str) -> dict:
    return json.loads((cfg / f"{appid}.json").read_text(encoding="utf-8"))


def crafted_token(envelope: dict) -> str:
    """绕过 encode_game 直接造 **v1** token，用于测试旧格式兼容与防护分支。"""
    plain = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    packed = hashlib.sha256(plain).digest()[:4] + zlib.compress(plain, 9)
    masked = cs._mask(packed)
    return f"SPL1.{hashlib.sha256(masked).hexdigest()[:8]}.{cs._b64encode(masked)}"


def old_v1_token(appid: str, config: dict) -> str:
    """复刻上一版格式，用来量化新格式到底短了多少。"""
    plain = json.dumps({"v": 1, "appid": appid, "config": config},
                       ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    masked = cs._mask(hashlib.sha256(plain).digest()[:4] + zlib.compress(plain, 9))
    return f"SPL1.{hashlib.sha256(masked).hexdigest()[:8]}.{cs._b64encode(masked)}"


def crafted_v2(envelope: dict, algo: int | None = None) -> str:
    """绕过 encode_game 直接造 **v2** token（可指定压缩算法），测异常载荷。"""
    packed = cs._pack(envelope)
    if algo == 0:
        blob = b"\x00" + zlib.compress(packed, 9)
    elif algo == 1:
        blob = b"\x01" + cs._bz2.compress(packed, 9)
    elif algo == 2:
        blob = b"\x02" + cs._lzma.compress(
            packed, format=cs._lzma.FORMAT_RAW,
            filters=[{"id": cs._lzma.FILTER_LZMA2, "preset": 6}],
        )
    else:
        blob = cs._compress(packed)
    checksum = hashlib.sha256(cs._DIGEST_SALT + blob).hexdigest()[:8]
    return f"SPL2.{checksum}.{cs._to_digits(cs._scramble(blob, checksum))}"


def expect_error(label: str, text: str, keyword: str = "") -> None:
    try:
        cs.decode_share(text)
    except cs.ShareError as exc:
        check(label, not keyword or keyword in str(exc))
    else:
        check(label, False)


def main() -> int:
    src = game("367520", "虚空骑士", [
        patch("hk-zh", "简体中文补丁", "https://example.com/hk-zh.zip"),
        patch("hk-voice", "日语语音包", "https://example.com/hk-voice.zip"),
    ], notes="本机备注")
    token = cs.encode_game("367520", src)

    # -------------------------------------------------------------- 编解码
    check("分享串以 SPL2 开头且为单行纯 ASCII",
          token.startswith("SPL2.") and token.isascii() and "\n" not in token)
    check("分享串含 8 位校验位", len(token.split(".")) == 3
          and len(token.split(".")[1]) == 8)
    check("明文网址 / 字段名不可见",
          "https://" not in token and "patches" not in token and "虚空骑士" not in token)
    check("同一份配置生成同一个分享串", cs.encode_game("367520", src) == token)
    items = cs.decode_share(token)
    check("解码后配置与原配置逐字段一致",
          len(items) == 1 and items[0][0] == "367520" and items[0][1] == src)
    check("从本机文件编码也一致",
          cs.decode_share(cs.encode_game("367520", json.dumps(src, ensure_ascii=False))) == items)

    # ------------------------------------------- 专属格式：更短 / 非标准编码
    body = token.split(".")[2]
    b64_chars = set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_+/="
    )
    check("密文全部来自专属字符表", all(c in cs.ALPHABET for c in body))
    check("密文里含标准 base64 字符表之外的符号（在线解码器解不出）",
          any(c not in b64_chars for c in body))
    check("专属字符表 83 位、无重复、不含句点与空白",
          cs._BASE == 83 and len(set(cs.ALPHABET)) == 83
          and not (set(cs.ALPHABET) & set(". \t\r\n:;,'\"\\/")))
    check("字符串池 / 字段字典覆盖真实高频键名",
          all(k in cs._KEY_INDEX for k in
              ("appid", "name", "patches", "id", "url", "category", "localFile", "notes"))
          and "" in cs._POOL_SEED and "archive" in cs._POOL_SEED)
    old = old_v1_token("367520", src)
    check("比旧 SPL1 分享串至少短 15%",
          len(token) < len(old) * 0.85 and len(old) > len(token))
    check("压缩算法自适应且编号写在载荷首字节",
          cs._compress(cs._pack({"v": 2, "appid": "367520", "config": src}))[0] in (0, 1, 2))
    blob = b"\x00\x01\x02SPL2-scramble-probe" * 7
    checksum = hashlib.sha256(cs._DIGEST_SALT + blob).hexdigest()[:8]
    check("校验和派生的扰乱层（异或 + 位置置换）可逆",
          cs._unscramble(cs._scramble(blob, checksum), checksum) == blob)
    for algo in (0, 1, 2):
        if algo == 1 and cs._bz2 is None:
            continue
        if algo == 2 and cs._lzma is None:
            continue
        forced = crafted_v2({"v": 2, "appid": "367520", "config": src}, algo=algo)
        check(f"压缩算法 {algo} 生成的分享串可还原",
              cs.decode_share(forced) == items)
    complex_cfg = {
        "appid": "999001", "name": "复杂字段测试", "patches": [],
        "weirdField": {"嵌套": [1, -2, 3.5, None, True, "🚀", ""]},
        "bigInt": 2 ** 70, "neg": -(2 ** 60), "zero": 0,
        "emptyList": [], "emptyDict": {}, "float": 1.25,
    }
    check("嵌套 / 非 BMP 字符 / 大整数 / 浮点 / 空值 / 字典外键名可完整往返",
          cs.decode_share(cs.encode_game("999001", complex_cfg))[0][1] == complex_cfg)
    check("结构化序列化本身可逆", cs._unpack(cs._pack(complex_cfg)) == complex_cfg)
    legacy = crafted_token({"v": 1, "appid": "367520", "config": src})
    check("旧 SPL1 分享串仍可导入（只读兼容）", cs.decode_share(legacy) == items)
    check("v1 / v2 混贴一次全部识别",
          len(cs.decode_share(legacy + "\n" + token)) == 2)

    # --------------------------------------------------- 容错 / 反篡改 / 安全
    broken = token[:60] + "\n  " + token[60:200] + "\r\n" + token[200:]
    check("空白 / 换行 / 缩进不影响解码", cs.decode_share("  说明：\n" + broken + "\n  ") == items)
    token2 = cs.encode_game("413150", game("413150", "星露谷", [
        patch("sv-zh", "中文", "https://example.com/sv.zip")
    ]))
    token3 = cs.encode_game("730", game("730", "反恐精英", [
        patch("cs-zh", "中文", "https://example.com/cs.zip")
    ]))
    check("一次粘贴多段（含相邻无分隔）可全部解出",
          len(cs.decode_share(token + "\n" + token2 + " 另一份：" + token3)) == 3)
    check("完全相同的分享串去重", len(cs.decode_share(token + " " + token)) == 1)
    check("尾部跟中文说明文字也能自动截断",
          cs.decode_share(token + " 另一份：这是给朋友的说明，可以直接粘贴。") == items)
    expect_error("没有 SPL2 前缀时明确报错", "这是一段普通文字", "没有识别到")
    expect_error("校验位不符被拒绝", "SPL2.00000000." + token.split(".")[2], "校验")
    head, digest, body = token.split(".")
    changed = body[:20] + (cs.ALPHABET[0] if body[20] != cs.ALPHABET[0]
                           else cs.ALPHABET[1]) + body[21:]
    expect_error("内容被改一个字符被拒绝", f"{head}.{digest}.{changed}", "校验")
    expect_error("密文里混入中文被拒绝", token[:30] + "中" + token[30:], "")
    expect_error("截断的分享串被拒绝", token[: len(token) // 2], "")
    expect_error("不完整的分享串被拒绝", "SPL2.deadbeef.abc", "不完整")
    expect_error("超大文本被拒绝", "x" * (cs.MAX_TEXT_CHARS + 1), "过长")
    expect_error("超过份数上限被拒绝", " ".join([token] * (cs.MAX_TOKENS + 1)), "最多")
    bad_cfg = game("888888", "坏配置", [
        {"id": "x", "name": "x", "url": "ftp://not-http"}
    ])
    expect_error("v1 非法字段配置在解码阶段被挡下",
                 crafted_token({"v": 1, "appid": "888888", "config": bad_cfg}), "不合法")
    expect_error("v1 不支持的版本被拒绝",
                 crafted_token({"v": 99, "appid": "888888", "config": src}), "版本")
    expect_error("v1 解压炸弹被拒绝",
                 crafted_token({"v": 1, "appid": "888888",
                                "config": {"appid": "888888", "name": "x" *
                                           (cs.MAX_JSON_BYTES + 64), "patches": []}}),
                 "过大")
    expect_error("v2 非法字段配置在解码阶段被挡下",
                 crafted_v2({"v": 2, "appid": "888888", "config": bad_cfg}), "不合法")
    expect_error("v2 不支持的版本被拒绝",
                 crafted_v2({"v": 99, "appid": "888888", "config": src}), "版本")
    expect_error("v2 解压炸弹被拒绝",
                 crafted_v2({"v": 2, "appid": "888888",
                             "config": {"appid": "888888", "name": "x" *
                                        (cs.MAX_JSON_BYTES + 64), "patches": []}}),
                 "过大")
    expect_error("v2 非法 APPID 被拒绝",
                 crafted_v2({"v": 2, "appid": "abc", "config": src}), "APPID")

    with tempfile.TemporaryDirectory(prefix="spl-share-") as td:
        work = Path(td)
        cfg = work / "config"
        cfg.mkdir()
        share_file = work / "367520.json"
        share_file.write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
        check("encode_config_file 读本机文件", cs.decode_share(
            cs.encode_config_file(share_file)) == items)
        bad_name = work / "notes.json"
        bad_name.write_text("{}", encoding="utf-8")
        try:
            cs.encode_config_file(bad_name)
        except cs.ShareError:
            check("文件名不是 APPID 时拒绝", True)
        else:
            check("文件名不是 APPID 时拒绝", False)

    # ------------------------------------------------------------- 导入并集
    with tempfile.TemporaryDirectory(prefix="spl-share-import-") as td:
        work = Path(td)
        cfg = work / "config"
        cfg.mkdir()
        local = game("367520", "本机游戏名", [
            patch("local-only", "本机独有补丁", "https://example.com/local.zip"),
        ], notes="本机备注不能被覆盖")
        write(cfg, local)

        shared = game("367520", "分享版名字", [
            patch("local-only", "本机已有（id 相同）", "https://example.com/local.zip"),
            patch("shared-same-name", "本机独有补丁", "https://example.com/shared-a.zip"),
            patch("shared-new", "朋友新增补丁", "https://example.com/shared-b.zip"),
        ], notes="分享版备注")
        share_token = cs.encode_game("367520", shared)

        r1 = cs.import_shared(share_token, cfg)
        check("同 APPID 导入只追加新补丁（取并集）",
              r1.merged_games == 1 and r1.added_games == 0
              and r1.added_patches == 2 and r1.skipped_patches == 1)
        merged = read(cfg, "367520")
        check("本机补丁 + 分享补丁 = 并集",
              [p["id"] for p in merged["patches"]]
              == ["local-only", "shared-same-name", "shared-new"])
        check("同名但下载点不同的补丁不会被误判为重复",
              any(p["id"] == "shared-same-name" for p in merged["patches"]))
        check("游戏级字段保留本机值",
              merged["name"] == "本机游戏名" and merged["notes"] == "本机备注不能被覆盖")
        check("合并前原配置有备份",
              r1.backup_dir is not None
              and (r1.backup_dir / "367520.json").is_file()
              and read(r1.backup_dir, "367520") == local)
        check("导入结果能被 ConfigStore 正确加载",
              len(ConfigStore(cfg).reload().games) == 1
              and not ConfigStore(cfg).reload().errors)
        check("日志行写明取并集", any("并集" in w for w in r1.warnings))

        before = {p.name: p.read_bytes() for p in cfg.glob("*.json")}
        r2 = cs.import_shared(share_token, cfg)
        check("重复导入没有任何改动",
              not r2.changed and r2.added_patches == 0 and r2.skipped_patches == 3)
        check("重复导入不碰磁盘文件",
              before == {p.name: p.read_bytes() for p in cfg.glob("*.json")})

        # 多段分享串里同一个 APPID 出现两次：依次合并，不互相覆盖
        extra = game("367520", "另一份", [
            patch("third", "第三个补丁", "https://example.com/third.zip")
        ])
        r3 = cs.import_shared(share_token + "\n" + cs.encode_game("367520", extra), cfg)
        check("一次导入多段同 APPID 依次取并集",
              r3.added_patches == 1 and len(read(cfg, "367520")["patches"]) == 4)

        # 全新 APPID 直接整份写入
        fresh = game("413150", "星露谷物语", [
            patch("sv-zh", "中文补丁", "https://example.com/sv.zip")
        ], r18=True)
        r4 = cs.import_shared(cs.encode_game("413150", fresh), cfg)
        check("本机没有的 APPID 整份写入",
              r4.added_games == 1 and r4.added_patches == 1
              and read(cfg, "413150")["r18"] is True)
        check("两次导入后库里共 2 款游戏",
              len(ConfigStore(cfg).reload().games) == 2)

        try:
            cs.import_shared("这不是分享串", cfg)
        except cs.ShareError:
            check("导入非法字符串抛 ShareError", True)
        else:
            check("导入非法字符串抛 ShareError", False)
        check("非法导入不写坏文件", len(list(cfg.glob("[0-9]*.json"))) == 2)

        # 严格并集 vs 配置包的名称去重：两条通道语义各守各的
        name_clash = game("367520", "别的名字", [
            patch("brand-new-id", "本机独有补丁", "https://example.com/never-seen.zip")
        ])
        clash_bytes = json.dumps(name_clash, ensure_ascii=False).encode("utf-8")
        zipped = cb.import_entries([("367520", clash_bytes)], cfg)
        check("配置包通道仍按名称判定重复（老行为不变）",
              zipped.added_patches == 0 and zipped.skipped_patches == 1)
        strict = cs.import_shared(cs.encode_game("367520", name_clash), cfg)
        check("分享通道按强标识取并集，同名不同地址会追加",
              strict.added_patches == 1 and strict.skipped_patches == 0)

    # ------------------------------------------------------------ UI / 图标
    from PySide6.QtGui import QImage  # noqa: E402
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton  # noqa: E402

    app = QApplication.instance() or QApplication(sys.argv)
    from src.ui.icons import import_icon, share_icon  # noqa: E402
    from src.ui.share_dialog import (  # noqa: E402
        SHARE_HINT, ImportShareDialog, ShareConfigDialog,
    )
    from src.ui.widgets import GameItemWidget  # noqa: E402
    from src.models import GameConfig  # noqa: E402

    icon = share_icon(24)
    img = icon.pixmap(24, 24).toImage().convertToFormat(QImage.Format_ARGB32)
    opaque = [
        (x, y) for y in range(img.height()) for x in range(img.width())
        if (img.pixel(x, y) >> 24) & 0xFF
    ]
    check("分享图标非空且所有墨迹都是纯白",
          not icon.isNull() and len(opaque) > 40
          and all(img.pixelColor(x, y).getRgb()[:3] == (255, 255, 255)
                  for x, y in opaque))
    check("分享图标带缓存避免上千列表项重复绘制", share_icon(24) is share_icon(24))

    inbox = import_icon(24)
    inbox_img = inbox.pixmap(24, 24).toImage().convertToFormat(QImage.Format_ARGB32)
    inbox_opaque = [
        (x, y) for y in range(inbox_img.height()) for x in range(inbox_img.width())
        if (inbox_img.pixel(x, y) >> 24) & 0xFF
    ]
    check("顶栏导入图标是纯白 📥（非空、墨迹全白）",
          not inbox.isNull() and len(inbox_opaque) > 40
          and all(inbox_img.pixelColor(x, y).getRgb()[:3] == (255, 255, 255)
                  for x, y in inbox_opaque))
    check("导入图标带缓存", import_icon(24) is import_icon(24))

    dlg = ShareConfigDialog("虚空骑士", token)
    check("分享小窗提示语精确", SHARE_HINT == "可以把这段字符串用于分享。"
          and any(w.text() == SHARE_HINT for w in dlg.findChildren(type(dlg.status))
                  if w.objectName() == "shareHint"))
    check("分享小窗展示完整混淆字符串且只读",
          dlg.text_box.toPlainText() == token and dlg.text_box.isReadOnly())
    dlg._copy()
    check("复制按钮写入剪贴板并给出反馈",
          QApplication.clipboard().text() == token and "已复制" in dlg.status.text())

    imp = ImportShareDialog()
    imp._accept()
    check("空粘贴框不会直接导入", imp.result() != QDialog.Accepted
          and "请先粘贴" in imp.status.text())
    imp.text_box.setPlainText(token)
    imp._accept()
    check("粘贴后点导入可通过", imp.result() == QDialog.Accepted and imp.text() == token)
    imp.deleteLater()
    dlg.deleteLater()

    cfg_obj = GameConfig.from_dict(src, Path("367520.json"))
    item = GameItemWidget(cfg_obj)
    check("列表行不再显示分享按钮（分享入口只在详情区）",
          not hasattr(item, "share_button")
          and not any(b.objectName() == "gameShare" for b in item.findChildren(QPushButton)))
    item.deleteLater()

    # 主窗口两个回调的接线（用哑对象调未绑定方法，避免为这点逻辑建整库窗口）
    from unittest.mock import patch as mock_patch  # noqa: E402
    from src.ui import main_window as mw  # noqa: E402

    class Dummy:
        def __init__(self, cfg):
            self._busy = False
            self.config_dir = cfg
            self.current_appid = "367520"
            self.logs: list[str] = []
            self.reloaded = 0

        def log(self, message):
            self.logs.append(message)

        def reload_configurations(self, *args, **kwargs):
            self.reloaded += 1

    with tempfile.TemporaryDirectory(prefix="spl-share-ui-") as td:
        ui_cfg = Path(td) / "config"
        ui_cfg.mkdir()
        ui_file = ui_cfg / "367520.json"
        ui_file.write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
        gobj = GameConfig.from_dict(src, ui_file)
        dummy = Dummy(ui_cfg)
        dummy.games = [gobj]
        with mock_patch.object(mw, "ShareConfigDialog") as share_cls, \
             mock_patch.object(mw.QMessageBox, "information") as info, \
             mock_patch.object(mw.QMessageBox, "warning"):
            mw.SteamPatchWindow._share_game(dummy, "367520")
            check("详情区分享按钮调用编码并弹出小窗",
                  share_cls.called and share_cls.call_args[0][1] == token
                  and share_cls.return_value.exec.called
                  and any("分享配置" in x for x in dummy.logs))
            info.reset_mock()
            new_token = cs.encode_game("367520", game("367520", "分享版", [
                patch("ui-new", "朋友新增补丁", "https://example.com/ui-new.zip")
            ]))
            with mock_patch.object(mw, "ImportShareDialog") as import_cls:
                dlg_inst = import_cls.return_value
                dlg_inst.exec.return_value = QDialog.Accepted
                dlg_inst.text.return_value = new_token
                mw.SteamPatchWindow._import_share_string(dummy)
                check("顶栏「📥」把分享串写回本机并触发重扫",
                      dummy.reloaded == 1 and info.called
                      and any("并集" in x or "分享配置" in x for x in dummy.logs)
                      and len(read(ui_cfg, "367520")["patches"]) == 3)
            # 无效字符串：警告后窗口保留内容，让用户可以改正后重试
            with mock_patch.object(mw, "ImportShareDialog") as import_cls, \
                 mock_patch.object(mw.QMessageBox, "warning") as warn:
                dlg_inst = import_cls.return_value
                dlg_inst.exec.side_effect = [QDialog.Accepted, QDialog.Rejected]
                dlg_inst.text.return_value = "不是分享串"
                mw.SteamPatchWindow._import_share_string(dummy)
                check("无效分享串给出警告且保留粘贴内容",
                      warn.called and dlg_inst.set_status.called
                      and dlg_inst.exec.call_count == 2)
    app.processEvents()

    print(f"\n配置分享回归：{PASS} 项全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
