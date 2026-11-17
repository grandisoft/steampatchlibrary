"""分卷补丁回归测试（配置解析 / 分卷命名 / 合并 / 一次性下载流程）。

运行： QT_QPA_PLATFORM=offscreen python tools/multipart_test.py
"""
from __future__ import annotations

import json
import os
import sys
import hashlib
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import multipart  # noqa: E402
from src.downloader import DownloadResult  # noqa: E402
from src.models import GameConfig  # noqa: E402

PASS = 0


def check(label: str, condition: bool) -> None:
    global PASS
    if not condition:
        raise AssertionError(f"FAIL: {label}")
    PASS += 1
    print(f"  [ok] {label}")


def _raises(fn) -> bool:
    try:
        fn()
    except Exception:
        return True
    return False


PART1 = "https://example.com/dl/Big_Pack.7z.001"
PART2 = "https://example.com/dl/Big_Pack.7z.002"


def config(parts=None, url="", extra=None) -> dict:
    patch = {"id": "p1", "name": "分卷包", "type": "archive", "category": "language",
             "url": url}
    if parts is not None:
        patch["parts"] = parts
    if extra:
        patch.update(extra)
    return {"appid": "1", "name": "测试游戏", "patches": [patch]}


def load(raw: dict):
    return GameConfig.from_dict(raw, Path("config/1.json"))


print("[1] 配置解析")
game = load(config([PART1, PART2], url=PART1))
check("两卷识别为分卷补丁", game.patches[0].is_multipart)
check("parts 原样保留", game.patches[0].parts == [PART1, PART2])
check("单卷不算分卷", not load(config([PART1], url=PART1)).patches[0].is_multipart)
check("没写 parts 时不是分卷", not load(config(url=PART1)).patches[0].is_multipart)

game = load(config([PART1, PART2]))
check("只写 parts 时 url 取首卷", game.patches[0].url == PART1)

game = load(config([PART2], url=PART1))
check("url 不在 parts 里时补到最前", game.patches[0].parts == [PART1, PART2])

game = load(config([PART1, PART1, PART2], url=PART1))
check("parts 去重", game.patches[0].parts == [PART1, PART2])

try:
    load(config(["ftp://example.com/x.7z.001"]))
    check("parts 非 http 地址应报错", False)
except ValueError:
    check("parts 非 http 地址应报错", True)

game = load(config([PART1, PART2], url=PART1))
check("all_urls 不混入分卷", game.patches[0].all_urls == [PART1])
check("分卷不触发代理徽标", not game.patches[0].proxy_recommended)

print("[2] 分卷命名")
check("首卷去掉编号得成品名", multipart.joined_name([PART1, PART2]) == "Big_Pack.7z")
check("带转义的地址可解码", multipart.url_filename(
    "https://example.com/a/My%20Pack.7z.001") == "My Pack.7z.001")
check("不认识的命名退化为 .merged",
      multipart.joined_name(["https://example.com/x/big.bin"]) == "big.bin.merged")
check("地址没有文件名时按序号补名",
      multipart.part_name_from_url("https://example.com/", 1) == "part002")
check("空 parts 抛错", _raises(lambda: multipart.joined_name([])))

print("[3] 合并")


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    p1 = root / "Big_Pack.7z.001"
    p2 = root / "Big_Pack.7z.002"
    p1.write_bytes(b"A" * 1000)
    p2.write_bytes(b"B" * 500)
    dest = root / "out" / "Big_Pack.7z"
    seen: list[tuple[int, int]] = []
    size = multipart.join_files([p1, p2], dest, progress_cb=lambda d, t: seen.append((d, t)))
    check("合并后体积正确", size == 1500 and dest.stat().st_size == 1500)
    check("内容顺序正确", dest.read_bytes() == b"A" * 1000 + b"B" * 500)
    check("进度回调汇报总量", seen and seen[-1] == (1500, 1500))
    check("合并后不留 .part", not (root / "out" / "Big_Pack.7z.part").exists())

    dest2 = root / "out" / "cancel.7z"
    try:
        multipart.join_files([p1, p2], dest2, cancel_cb=lambda: True)
        check("取消时抛 MultipartCancelled", False)
    except multipart.MultipartCancelled:
        check("取消时抛 MultipartCancelled", True)
    check("取消后不留半成品", not dest2.exists()
          and not (root / "out" / "cancel.7z.part").exists())

    try:
        multipart.join_files([p1, root / "nope.7z.002"], root / "out" / "missing.7z")
        check("缺卷时报错", False)
    except multipart.MultipartError:
        check("缺卷时报错", True)

    try:
        multipart.join_files([], root / "out" / "empty.7z")
        check("空 sources 报错（不生成 0 字节假成品）", False)
    except multipart.MultipartError:
        check("空 sources 报错（不生成 0 字节假成品）", True)
    check("空 sources 不留文件", not (root / "out" / "empty.7z").exists())

    try:
        multipart.ensure_part_order([p1], [PART1, PART2])
        check("ensure_part_order 缺卷报错", False)
    except multipart.MultipartError:
        check("ensure_part_order 缺卷报错", True)

    # 传入顺序被打乱时，仍按 parts 配置顺序拼（按文件名匹配而非按索引）
    ordered = multipart.ensure_part_order([p2, p1], [PART1, PART2])
    check("ensure_part_order 按配置顺序重排", ordered == [p1, p2])

print("[4] 一次性下载并合并（worker 流程）")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
from src.ui import workers  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    dest_dir = root / "downloads" / "999"
    dest_dir.mkdir(parents=True)
    # 假下载写出的内容：第 1 卷 700 字节 Y，第 2 卷 300 字节 Z
    body1, body2 = b"Y" * 700, b"Z" * 300
    merged_body = body1 + body2
    good_digest = hashlib.sha256(merged_body).hexdigest()
    game = load(config([PART1, PART2], url=PART1,
                       extra={"sha256": good_digest}))
    patch = game.patches[0]
    calls: list[str] = []

    def fake_download(url, dest, *, progress_cb=None, cancel_cb=None, log_cb=None,
                      sha256="", filename_hint="", force=False, proxies=None,
                      prefer_aria2=True):
        calls.append(url)
        target = Path(dest) / (filename_hint or url.rsplit("/", 1)[-1])
        target.write_bytes(body1 if url.endswith("001") else body2)
        if progress_cb:
            progress_cb(target.stat().st_size, target.stat().st_size, 0.0)
        return DownloadResult(target, target.stat().st_size, False, target.name)

    original = workers.download
    workers.download = fake_download
    try:
        worker = workers.PatchWorker(patch, root / "game", root / "cache",
                                     root / "downloads", reuse=False, root=root)
        merged, source = worker._resolve_package("999", dest_dir)
        check("两卷都下载了", calls == [PART1, PART2])
        check("返回合并后的成品", merged.name == "Big_Pack.7z")
        check("来源写明分卷合并", "分卷" in source)
        check("成品内容为两卷拼接", merged.read_bytes() == merged_body)
        check("合并后清掉各分卷",
              not (dest_dir / "Big_Pack.7z.001").exists()
              and not (dest_dir / "Big_Pack.7z.002").exists())

        # sha256 与配置不符：应报错并删掉成品
        calls.clear()
        bad = load(config([PART1, PART2], url=PART1,
                          extra={"sha256": "0" * 64})).patches[0]
        worker2 = workers.PatchWorker(bad, root / "game", root / "cache",
                                      root / "downloads", reuse=False, root=root)
        try:
            worker2._resolve_package("999", dest_dir)
            check("sha256 不符时报错", False)
        except workers.DownloadError:
            check("sha256 不符时报错", True)
        check("校验失败后不留成品", not (dest_dir / "Big_Pack.7z").exists())
    finally:
        workers.download = original

    # 某一卷下载失败时，错误信息要指明是第几卷
    calls.clear()
    original = workers.download

    def failing_download(url, dest, **kwargs):
        if url.endswith("002"):
            raise workers.DownloadError("连接超时")
        return fake_download(url, dest, **kwargs)

    workers.download = failing_download
    try:
        failing = load(config([PART1, PART2], url=PART1)).patches[0]
        worker4 = workers.PatchWorker(failing, root / "game", root / "cache",
                                      root / "downloads", reuse=False, root=root)
        try:
            worker4._resolve_package("999", dest_dir)
            check("某卷下载失败时报错", False)
        except workers.DownloadError as exc:
            check("某卷下载失败时报错", True)
            check("错误信息指明卷号",
                  "第 2/2 卷" in str(exc) and "Big_Pack.7z.002" in str(exc))
    finally:
        workers.download = original

    # 已合并且校验通过时直接复用，不再请求网络
    with tempfile.TemporaryDirectory() as tmp2:
        root2 = Path(tmp2)
        dest2 = root2 / "downloads" / "999"
        dest2.mkdir(parents=True)
        merged_file = dest2 / "Big_Pack.7z"
        merged_file.write_bytes(merged_body)
        good = load(config([PART1, PART2], url=PART1,
                           extra={"sha256": good_digest})).patches[0]
        calls.clear()
        original = workers.download
        workers.download = fake_download
        try:
            worker3 = workers.PatchWorker(good, root2 / "game", root2 / "cache",
                                          root2 / "downloads", reuse=True, root=root2)
            path, source = worker3._resolve_package("999", dest2)
            check("成品校验通过时复用", path == merged_file and calls == [])
            check("复用来源标记", source == "已下载副本")
        finally:
            workers.download = original

print("[5] 分享串保留 parts")
from src import config_share as cs  # noqa: E402

raw = config([PART1, PART2], url=PART1)
token = cs.encode_game("1", raw)
decoded = dict(cs.decode_share(token))["1"]
check("分享串带出 parts", decoded["patches"][0]["parts"] == [PART1, PART2])
check("分享串带出 url", decoded["patches"][0]["url"] == PART1)

print(f"\n分卷补丁回归：{PASS} 项全部通过")
