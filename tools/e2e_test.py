"""端到端测试：本地 HTTP 服务 + 真实 zip/7z，验证下载、校验、解压、备份、回滚、越界防护。"""
from __future__ import annotations

import functools
import hashlib
import http.server
import io
import os
import shutil
import sys
import threading
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from src import local_add as la  # noqa: E402
from src.downloader import DownloadError, download, resolve_local_path  # noqa: E402
from src.installer import install_archive, restore_backup  # noqa: E402
from src.models import GameConfig, PatchEntry  # noqa: E402
from src.ui.workers import AddEntryWorker, PatchWorker  # noqa: E402

WORK = ROOT / "cache" / "e2e"
PASS = 0


def check(label: str, condition: bool) -> None:
    global PASS
    if not condition:
        raise AssertionError(f"FAIL: {label}")
    PASS += 1
    print(f"  [ok] {label}")


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args) -> None:  # noqa: N802
        pass


def make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def main() -> int:
    # 配置同步已永久停用（配置随安装包分发）：自动与手动入口一律不发起网络请求。
    # UI 里按钮是否显示由设置对话框按开关决定，冒烟里单独断言。
    from src import settings as st  # noqa: E402
    check("自动同步遵循全局停用开关",
          st.config_sync_allowed(user_enabled=True) is (not st.CONFIG_SYNC_PAUSED))
    check("用户关闭时一律不发起自动同步",
          st.config_sync_allowed(user_enabled=False) is False)
    check("手动同步同样被硬闸拦下", st.config_sync_allowed(manual=True) is False)
    check("停用原因文案可用于界面提示", bool(st.CONFIG_SYNC_PAUSE_REASON.strip()))

    if WORK.exists():
        shutil.rmtree(WORK, ignore_errors=True)
    web = WORK / "web"
    game = WORK / "game"
    cache = WORK / "cache"
    for path in (web, game, cache):
        path.mkdir(parents=True, exist_ok=True)

    # 补丁包：顶层目录 + 覆盖一个已有文件 + 新增两个文件
    patch_bytes = make_zip({
        "HK-Chinese-Pack/data.txt": b"PATCHED",
        "HK-Chinese-Pack/localization/zh.json": b'{"lang":"zh-CN"}',
        "HK-Chinese-Pack/readme.txt": b"hello",
    })
    (web / "langpack.zip").write_bytes(patch_bytes)
    digest = hashlib.sha256(patch_bytes).hexdigest()

    handler = functools.partial(QuietHandler, directory=str(web))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    print(f"测试 HTTP 服务: {base}")

    try:
        (game / "data.txt").write_text("ORIGINAL", encoding="utf-8")
        config = GameConfig(appid="367520", name="Hollow Knight")
        patch = PatchEntry(
            id="hk-zh", name="中文语言包", url=f"{base}/langpack.zip",
            sha256=digest, game=config,
        )

        print("\n[1] 下载 + SHA256 校验")
        result = download(
            patch.url, cache / "downloads" / "367520" / "hk-zh",
            sha256=patch.sha256, log_cb=lambda m: print("   ", m),
        )
        check("下载文件存在", result.path.exists())
        check("大小正确", result.path.stat().st_size == len(patch_bytes))
        check("SHA256 校验通过", hashlib.sha256(result.path.read_bytes()).hexdigest() == digest)

        print("\n[2] 缓存复用")
        cached = download(
            patch.url, cache / "downloads" / "367520" / "hk-zh",
            sha256=patch.sha256, log_cb=lambda m: print("   ", m),
        )
        check("命中缓存，未重新下载", cached.reused_cache)

        print("\n[3] 错误校验值应被拒绝")
        try:
            download(
                patch.url, cache / "downloads" / "367520" / "bad",
                sha256="0" * 64, log_cb=lambda m: None,
            )
            raise AssertionError("FAIL: 错误 sha256 竟然通过了")
        except DownloadError as exc:
            check(f"正确报错：{str(exc)[:40]}…", "SHA256" in str(exc))

        print("\n[4] 解压安装（剥离顶层目录 + 自动备份）")
        installed = install_archive(
            patch, game, result.path, cache, log_cb=lambda m: print("   ", m)
        )
        check("覆盖了 data.txt", (game / "data.txt").read_text(encoding="utf-8") == "PATCHED")
        check("新增 localization/zh.json", (game / "localization" / "zh.json").exists())
        check("没有多余的顶层目录", not (game / "HK-Chinese-Pack").exists())
        check(f"写入 {installed.files_written} 个文件", installed.files_written == 3)
        check("生成了备份目录", installed.backup_dir is not None and installed.backup_dir.exists())
        backup = installed.backup_dir
        check("备份里保存了原始文件",
              (backup / "data.txt").read_text(encoding="utf-8") == "ORIGINAL")

        print("\n[5] 回滚")
        count = restore_backup(backup, log_cb=lambda m: print("   ", m))
        check(f"还原 {count} 个文件", count == 1)
        check("data.txt 已还原", (game / "data.txt").read_text(encoding="utf-8") == "ORIGINAL")

        print("\n[6] 压缩包路径越界防护")
        evil = make_zip({"../../evil.txt": b"ESCAPED", "safe.txt": b"OK"})
        (web / "evil.zip").write_bytes(evil)
        evil_result = download(f"{base}/evil.zip", cache / "downloads" / "evil",
                               log_cb=lambda m: None)
        install_archive(patch, game, evil_result.path, cache, log_cb=lambda m: None)
        check("越界文件没有写到游戏目录之外", not (game.parent / "evil.txt").exists())

        print("\n[7] 配置文件解析（四种组合）")
        raw = {
            "appid": "413150", "name": "Stardew Valley",
            "patches": [
                {"id": "a", "name": "语言包", "category": "language", "type": "archive",
                 "url": "https://example.com/a.zip"},
                {"id": "b", "name": "R18 示例", "category": "r18", "type": "archive",
                 "url": "https://example.com/b.zip"},
                {"id": "c", "name": "安装向导", "category": "other", "type": "installer",
                 "url": "https://example.com/c.exe"},
            ],
        }
        parsed = GameConfig.from_dict(raw, WORK / "413150.json")
        check("解析出 3 个补丁", len(parsed.patches) == 3)
        check("category 分类正确",
              [p.category.value for p in parsed.patches] == ["language", "r18", "other"])
        check("type 类型正确",
              [p.type.value for p in parsed.patches] == ["archive", "archive", "installer"])

        print("\n[8] 配置解析：localFile 单独存在 / 别名 / 非法值")
        local_only = GameConfig.from_dict({
            "appid": "367520", "name": "Hollow Knight",
            "patches": [
                {"id": "offline", "name": "离线包", "type": "archive",
                 "category": "language", "localFile": "downloads/367520/pack.zip"},
                {"id": "alias", "name": "别名字段", "localPath": "D:/p.zip"},
            ],
        }, WORK / "local.json")
        check("只有 localFile 也能解析", len(local_only.patches) == 2)
        check("has_local 标记正确", all(p.has_local for p in local_only.patches))
        check("来源标签正确", local_only.patches[0].source_label == "本地文件 · 可复用")
        try:
            GameConfig.from_dict(
                {"appid": "1", "patches": [{"id": "x", "name": "x"}]}, WORK / "1.json"
            )
            raise AssertionError("FAIL: 空源竟然通过了")
        except ValueError as exc:
            check("url/localFile 都为空被拒绝", "至少要填一个" in str(exc))
        try:
            GameConfig.from_dict({"appid": "1", "patches": [
                {"id": "x", "name": "x", "localFile": "https://x/p.zip"}]}, WORK / "1.json")
            raise AssertionError("FAIL: 网络地址写进 localFile 竟然通过了")
        except ValueError:
            check("localFile 拒绝网络地址", True)

        print("\n[9] resolve_local_path：绝对路径 / 相对 / 环境变量")
        local_dir = WORK / "local"
        local_dir.mkdir(exist_ok=True)
        local_zip = local_dir / "local-pack.zip"
        local_zip.write_bytes(patch_bytes)
        check("绝对路径可解析", resolve_local_path(str(local_zip), WORK) == local_zip.resolve())
        check("相对程序根目录可解析（WORK 视作程序根目录）",
              resolve_local_path("local/local-pack.zip", WORK) == local_zip.resolve())
        check("相对 ROOT 的长路径可解析",
              resolve_local_path("cache/e2e/local/local-pack.zip", ROOT) == local_zip.resolve())
        check("不存在的文件返回 None", resolve_local_path("no/such/pack.zip", WORK) is None)
        os.environ["SPH_TEST_DIR"] = str(local_dir)
        check("环境变量可展开",
              resolve_local_path("%SPH_TEST_DIR%/local-pack.zip", WORK) == local_zip.resolve())

        print("\n[10] 复用开关：本地文件优先 / 关闭复用强制联网")
        QApplication.instance() or QApplication([])
        downloads = WORK / "downloads"
        app_dir = downloads / "367520"
        app_dir.mkdir(parents=True, exist_ok=True)

        def worker_for(patch: PatchEntry, reuse: bool) -> PatchWorker:
            w = PatchWorker(patch, game, cache, downloads, reuse=reuse, root=WORK)
            w.log.connect(lambda m: print("   ", m))
            return w

        net_patch = PatchEntry(id="net", name="网络+本地", url=f"{base}/langpack.zip",
                               local_file=str(local_zip), sha256=digest, game=config)
        offline_patch = PatchEntry(id="offline", name="仅本地", url="",
                                   local_file=str(local_zip), game=config)

        path, source = worker_for(offline_patch, True)._resolve_package("367520", app_dir)
        check("只有 localFile 也能取得补丁包", path == local_zip.resolve())
        check("来源标记为本地文件", source == "本地文件")
        check("本地文件没有产生联网归档", not any(app_dir.iterdir()))

        path2, source2 = worker_for(net_patch, True)._resolve_package("367520", app_dir)
        check("同时配置时优先本地文件", path2 == local_zip.resolve() and source2 == "本地文件")

        path3, source3 = worker_for(net_patch, False)._resolve_package("367520", app_dir)
        check("关闭复用后忽略本地文件", path3 != local_zip.resolve())
        check("下载结果按 APPID 归档", path3.parent == app_dir)
        check("归档文件存在", path3.exists() and path3.stat().st_size == len(patch_bytes))

        try:
            worker_for(offline_patch, False)._resolve_package("367520", app_dir)
            raise AssertionError("FAIL: 无 url 且关闭复用竟然通过了")
        except DownloadError as exc:
            check("无 url 且关闭复用时正确报错", "没有可用的补丁包" in str(exc))

        bad_local = PatchEntry(id="bad", name="错校验", url="", local_file=str(local_zip),
                               sha256="0" * 64, game=config)
        try:
            worker_for(bad_local, True)._resolve_package("367520", app_dir)
            raise AssertionError("FAIL: 本地文件错误校验值竟然通过了")
        except DownloadError as exc:
            check("本地文件也走 SHA256 校验", "SHA256" in str(exc))

        print("\n[11] 本地添加：补丁猜测 / APPID 反查 / 刮削 / 配置生成")
        import json  # noqa: E402
        from src import steam as steam_mod  # noqa: E402

        add_root = WORK / "addlocal"
        if add_root.exists():
            shutil.rmtree(add_root)
        (add_root / "config").mkdir(parents=True)
        src_dir = add_root / "user_downloads"
        src_dir.mkdir()

        # --- 文件名自动识别类型 / 分类 ---
        lang = la.guess_patch_spec(Path("D:/dl/ED63Trans_简体中文汉化补丁.zip"))
        adult = la.guess_patch_spec(Path("D:/dl/Game_R18_Uncensored_Patch.7z"))
        setup = la.guess_patch_spec(Path("D:/dl/ModPack_Setup.exe"))
        other = la.guess_patch_spec(Path("D:/dl/Heroes_FixPack.rar"))
        check("汉化包名识别为语言包", lang.category == "language" and lang.type == "archive")
        check("R18 包名识别为 R18 包", adult.category == "r18" and adult.type == "archive")
        check("exe 识别为安装包", setup.type == "installer")
        check("普通补丁不会被误判成 R18", other.category != "r18")
        two = [la.guess_patch_spec(Path("D:/dl/same.zip")), la.guess_patch_spec(Path("D:/dl/same.zip"))]
        la.unique_ids(two)
        check("同名补丁 id 自动去重", two[0].id != two[1].id and two[1].id.endswith("-2"))

        # --- 安装目录 → APPID 反查（appmanifest_*.acf） ---
        lib = add_root / "steamlib"
        apps = lib / "steamapps"
        game_folder = apps / "common" / "Demo Game"
        (game_folder / "sub").mkdir(parents=True)
        (game_folder / "game.exe").write_text("exe", encoding="utf-8")
        (apps / "appmanifest_123456.acf").write_text(
            '"AppState"\n{\n  "appid"  "123456"\n  "name"  "Demo Game CN"\n'
            '  "installdir"  "Demo Game"\n}\n', encoding="utf-8"
        )
        match = la.detect_appid_from_dir(game_folder, [lib])
        check("游戏根目录反查到 APPID", match.ok and match.appid == "123456")
        check("顺带刮到清单里的游戏名", match.name == "Demo Game CN")
        deep = la.detect_appid_from_dir(game_folder / "sub", [lib])
        check("选到游戏子目录也能反查", deep.appid == "123456")
        check("选择库目录本身被拒绝",
              not la.detect_appid_from_dir(apps, [lib]).ok
              and "具体" in la.detect_appid_from_dir(apps, [lib]).reason)
        check("不存在的目录不会崩", not la.detect_appid_from_dir(add_root / "nope", [lib]).ok)

        # --- 按目录名搜索 APPID（网络全部 mock） ---
        search_resp = mock.Mock()
        search_resp.raise_for_status.return_value = None
        search_resp.json.return_value = [
            {"appid": "654321", "name": "Demo Game"},
            {"appid": "777777", "name": "Demo Game 2"},
        ]
        with mock.patch.object(la.requests, "get", return_value=search_resp):
            found = la.search_appid_by_name("Demo Game")
        check("目录名精确匹配到 APPID", found == ("654321", "Demo Game"))
        with mock.patch.object(la, "detect_appid_from_dir", return_value=la.DirMatch(reason="无清单")), \
             mock.patch.object(la, "search_appid_by_name", return_value=("654321", "Demo Game")):
            appid_from_dir, source = la.resolve_appid("", str(game_folder))
        check("APPID 留空时按目录名反查", appid_from_dir == "654321" and "搜索" in source)
        with mock.patch.object(la, "detect_appid_from_dir", return_value=la.DirMatch(reason="无清单")), \
             mock.patch.object(la, "search_appid_by_name", return_value=None):
            try:
                la.resolve_appid("", str(game_folder))
                raise AssertionError("FAIL: 反查失败竟然通过了")
            except ValueError as exc:
                check("反查失败提示手动填 APPID", "手动" in str(exc))
        check("手填 APPID 优先", la.resolve_appid("999", "", [lib])[0] == "999")

        # --- Steam 商店刮削 ---
        store_resp = mock.Mock()
        store_resp.raise_for_status.return_value = None
        store_resp.json.return_value = {"123456": {"success": True, "data": {
            "name": "示例游戏 简体中文",
            "header_image": "https://cdn.cloudflare.steamstatic.com/steam/apps/123456/header.jpg",
            "short_description": "<p>这是一款 <b>好游戏</b>。</p>",
            "required_age": 0, "content_descriptors": {"ids": [], "notes": ""}, "genres": [],
        }}}
        with mock.patch.object(la.requests, "get", return_value=store_resp):
            store_meta = la.fetch_store_meta("123456")
        check("刮削到中文游戏名", store_meta.name == "示例游戏 简体中文")
        check("刮削到头图地址", store_meta.header_url.endswith("header.jpg"))
        check("简介去掉 HTML 标签", "好游戏" in store_meta.description and "<" not in store_meta.description)
        check("普通游戏不误判成人", not store_meta.r18)
        check("required_age 18 判为成人", la._looks_adult({"required_age": 18}))
        check("成人关键词判为成人", la._looks_adult({"name": "Hentai Adventure"}))
        with mock.patch.object(la.requests, "get", side_effect=OSError("offline")):
            check("商店不可达时返回空资料", not la.fetch_store_meta("123456").found_store_data)
        no_cn = mock.Mock()
        no_cn.raise_for_status.return_value = None
        no_cn.json.return_value = {"123456": {"success": False}}
        english = mock.Mock()
        english.raise_for_status.return_value = None
        english.json.return_value = {"123456": {"success": True, "data": {
            "name": "English Name", "header_image": "", "short_description": "desc",
        }}}
        with mock.patch.object(la.requests, "get", side_effect=[no_cn, english]):
            fallback = la.fetch_store_meta("123456")
        check("区域受限时回退英文商店资料", fallback.name == "English Name")

        blocked = mock.Mock()
        blocked.raise_for_status.side_effect = OSError("store api blocked")
        community_html = (
            '<html><head><title>Steam 社区 :: 空洞骑士</title>'
            '<meta property="og:description" content="在《空洞骑士》中冒险。">'
            '<meta property="og:image" content="https://example.com/header.jpg">'
            '</head><body><div class="apphub_AppName ellipsis">空洞骑士</div></body></html>'
        )
        community_resp = mock.Mock()
        community_resp.raise_for_status.return_value = None
        community_resp.text = community_html
        with mock.patch.object(la.requests, "get", side_effect=[blocked, blocked, community_resp]):
            comm = la.fetch_store_meta("367520")
        check("商店 API 被墙时改刮 Steam 社区页", comm.name == "空洞骑士")
        check("社区页补到中文简介与备用头图",
              "空洞骑士" in comm.description and comm.header_extra == "https://example.com/header.jpg")
        check("社区页来源已记录", "Steam 社区应用页" in comm.sources)
        err_resp = mock.Mock()
        err_resp.raise_for_status.return_value = None
        err_resp.text = '<html><head><title>Steam 社区 :: 错误</title></head></html>'
        with mock.patch.object(la.requests, "get", side_effect=[blocked, blocked, err_resp]):
            error_page = la.fetch_store_meta("1177380")
        check("成人游戏错误页不会被刮成游戏名",
              error_page.name == "" and not error_page.sources)

        def fake_header(url, dest, **_kw):
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b"\xff\xd8\xff" + b"0" * 600)
            return Path(dest)

        with mock.patch.object(la, "fetch_store_meta", return_value=store_meta), \
             mock.patch.object(la, "fetch_image", side_effect=fake_header):
            scraped = la.scrape_game(
                "123456", cache_root=add_root / "cache",
                steam_info=steam_mod.SteamInfo(None, []),
            )
        check("头图落到 cache/headers/<APPID>.jpg",
              scraped.header_file.endswith("123456.jpg") and Path(scraped.header_file).exists())
        check("刮削来源写入说明", any("Steam 商店资料" in s for s in scraped.sources))

        with mock.patch.object(la, "fetch_store_meta", return_value=la.GameMeta(appid="123456")), \
             mock.patch.object(la, "fetch_image", return_value=None), \
             mock.patch.object(la.steam, "locate_game", return_value=steam_mod.GamePathResult(
                 game_folder, "已从游戏库自动定位", "清单里的中文名")):
            offline = la.scrape_game("123456", install_dir=str(game_folder),
                                     steam_info=steam_mod.SteamInfo(None, []))
        check("商店不可达时退回 appmanifest 游戏名", offline.name == "清单里的中文名")

        # --- 补丁归档：移动 / 复制 / 同名防覆盖 ---
        p1 = src_dir / "pack.zip"
        p1.write_bytes(b"PK\x03\x04one")
        p2 = add_root / "another" / "pack.zip"
        p2.parent.mkdir()
        p2.write_bytes(b"PK\x03\x04two")
        s1 = la.LocalPatchSpec(source=p1, name="包一")
        s2 = la.LocalPatchSpec(source=p2, name="包二")
        la.archive_patches([s1], "123456", add_root, move_files=True)
        check("补丁移动到 downloads/<APPID>/", not p1.exists() and Path(add_root / s1.local_file).exists())
        la.archive_patches([s2], "123456", add_root, move_files=False)
        check("同名补丁不覆盖并保留原文件",
              p2.exists() and s2.local_file.endswith("pack_2.zip")
              and Path(add_root / s2.local_file).read_bytes() == b"PK\x03\x04two")

        # --- 配置生成 / 追加合并 ---
        cfg = add_root / "config"
        first = {
            "appid": "123456", "name": "原名", "header": "", "installDir": "",
            "notes": "原备注", "r18": False,
            "patches": [{"id": "one", "name": "一", "type": "archive",
                         "category": "language", "localFile": "downloads/123456/pack.zip"}],
        }
        path, appended, added = la.write_config(cfg, "123456", first)
        check("首次生成配置", path.exists() and not appended and added == 1)
        second = {
            "appid": "123456", "name": "刮削来的新名", "header": "https://x/header.jpg",
            "installDir": "D:/Demo", "notes": "新备注", "r18": True,
            "patches": [
                {"id": "one", "name": "撞 id", "type": "archive", "category": "r18",
                 "localFile": "downloads/123456/pack_2.zip"},
                {"id": "dup", "name": "重复包", "type": "archive", "category": "other",
                 "localFile": "downloads/123456/pack.zip"},
            ],
        }
        path2, appended2, added2 = la.write_config(cfg, "123456", second)
        merged = json.loads(path2.read_text(encoding="utf-8"))
        check("已存在配置改为追加", appended2 and added2 == 1 and len(merged["patches"]) == 2)
        check("追加时保留原游戏名 / 备注 / r18",
              merged["name"] == "原名" and merged["notes"] == "原备注" and merged["r18"] is False)
        check("追加时补齐空白 installDir", merged["installDir"] == "D:/Demo")
        check("撞 id 自动改名", merged["patches"][-1]["id"] == "one-2")
        check("同一本地包不重复登记",
              sum(1 for p in merged["patches"] if p["localFile"].endswith("pack.zip")) == 1)
        broken = cfg / "777777.json"
        broken.write_text("{not json", encoding="utf-8")
        try:
            la.write_config(cfg, "777777", {"appid": "777777", "patches": []})
            raise AssertionError("FAIL: 损坏的现有配置竟然被覆盖了")
        except ValueError as exc:
            check("损坏的现有配置不会被覆盖", "不会覆盖" in str(exc))
        check("报错后原配置内容未变", broken.read_text(encoding="utf-8") == "{not json")

        # --- 完整 perform_add（全部网络 mock，不碰真实 config） ---
        root2 = WORK / "addroot"
        if root2.exists():
            shutil.rmtree(root2)
        (root2 / "user").mkdir(parents=True)
        pkg = root2 / "user" / "MyGame_汉化补丁_v1.zip"
        pkg.write_bytes(b"PK\x03\x04real-patch")
        spec = la.guess_patch_spec(pkg)
        logs: list[str] = []
        fake_meta = la.GameMeta(appid="123456", name="刮削来的中文名",
                                header_url="https://cdn.cloudflare.steamstatic.com/steam/apps/123456/header.jpg",
                                description="商店简介")
        with mock.patch.object(la, "fetch_store_meta", return_value=fake_meta), \
             mock.patch.object(la, "fetch_image", side_effect=fake_header):
            result = la.perform_add(
                la.AddEntryRequest(
                    root=root2, appid="123456", patches=[spec],
                    steam_info=steam_mod.SteamInfo(None, [lib]),
                ),
                sink=logs,
            )
        check("perform_add 成功", result.ok and result.appid == "123456")
        check("配置写在 root/config/<APPID>.json",
              result.config_path == root2 / "config" / "123456.json" and result.config_path.exists())
        raw_cfg = json.loads(result.config_path.read_text(encoding="utf-8"))
        parsed_cfg = GameConfig.from_dict(raw_cfg, result.config_path)
        check("生成的配置能被正常解析", len(parsed_cfg.patches) == 1)
        check("游戏名来自刮削", parsed_cfg.name == "刮削来的中文名")
        check("补丁是本地文件且不用联网",
              parsed_cfg.patches[0].has_local and parsed_cfg.patches[0].source_label == "本地文件 · 可复用")
        check("localFile 相对路径可解析到归档文件",
              resolve_local_path(parsed_cfg.patches[0].local_file, root2) is not None)
        check("原补丁包已移动", not pkg.exists())
        check("头图同时写入缓存", (root2 / "cache" / "headers" / "123456.jpg").exists())
        check("生成日志含刮削与归档步骤",
              any("刮削" in x for x in logs) and any("归档" in x for x in logs))
        check("一般向新条目归一般向档", not result.hidden_in_all_age)

        pkg2 = root2 / "user" / "MyGame_R18_Patch.7z"
        pkg2.write_bytes(b"7z\xbc\xaf\x27\x1c")
        with mock.patch.object(la, "fetch_store_meta", return_value=fake_meta), \
             mock.patch.object(la, "fetch_image", side_effect=fake_header):
            result2 = la.perform_add(
                la.AddEntryRequest(root=root2, appid="123456",
                                   patches=[la.guess_patch_spec(pkg2)],
                                   steam_info=steam_mod.SteamInfo(None, [lib])),
            )
        check("第二次添加为追加", result2.appended and result2.added_count == 1)
        cfg2 = json.loads(result2.config_path.read_text(encoding="utf-8"))
        check("追加后共 2 个补丁", len(cfg2["patches"]) == 2)
        check("R18 补丁被正确分类", cfg2["patches"][-1]["category"] == "r18")

        # --- 三档内容模式：本地添加要按「最终落盘配置」判定新条目归属 ---
        existing_r18 = root2 / "config" / "888888.json"
        existing_r18.write_text(json.dumps({
            "appid": "888888", "name": "已有 R18 游戏", "r18": True,
            "patches": [{"id": "old", "name": "旧补丁", "type": "archive",
                         "category": "r18", "url": "https://example.com/old.zip"}],
        }, ensure_ascii=False), encoding="utf-8")
        pkg3 = root2 / "user" / "AdultGame_汉化.zip"
        pkg3.write_bytes(b"PK\x03\x04chs")
        with mock.patch.object(la, "fetch_store_meta", return_value=fake_meta), \
             mock.patch.object(la, "fetch_image", side_effect=fake_header):
            result3 = la.perform_add(
                la.AddEntryRequest(root=root2, appid="888888",
                                   patches=[la.guess_patch_spec(pkg3)],
                                   steam_info=steam_mod.SteamInfo(None, [lib])),
            )
        check("追加到已有 R18 游戏后归 R18 侧（一般向档隐藏）", result3.hidden_in_all_age)
        check("追加补丁不改写原有 r18 标记",
              json.loads(result3.config_path.read_text(encoding="utf-8"))["r18"] is True)

        # --- 内容模式三档持久化 + 旧版 settings.json 兼容 ---
        from src.settings import (  # noqa: E402
            DEFAULT_LANGUAGE, LANG_HANS, LANG_HANT, MODE_ALL, MODE_GENERAL, MODE_R18,
            Settings, detect_system_language, normalize_language,
        )
        sroot = WORK / "settingsroot"
        sroot.mkdir(parents=True, exist_ok=True)
        spath = sroot / "settings.json"

        Settings(content_mode=MODE_ALL).save(sroot)
        check("全部档写入 content_mode=all",
              Settings.load(sroot).content_mode == MODE_ALL)
        check("全部档的兼容字段 r18_mode 为 false",
              json.loads(spath.read_text(encoding="utf-8"))["r18_mode"] is False)
        Settings(content_mode=MODE_R18).save(sroot)
        check("R18 Only 档写回兼容字段 r18_mode=true",
              Settings.load(sroot).r18_mode is True
              and json.loads(spath.read_text(encoding="utf-8"))["r18_mode"] is True)
        Settings(content_mode=MODE_GENERAL).save(sroot)
        check("一般向档持久化", Settings.load(sroot).content_mode == MODE_GENERAL)
        spath.write_text(json.dumps({"r18_mode": True, "proxy_enabled": False}),
                         encoding="utf-8")
        check("旧版 settings.json（仅 r18_mode: true）自动推导为 r18",
              Settings.load(sroot).content_mode == MODE_R18)
        spath.write_text(json.dumps({"r18_mode": False}), encoding="utf-8")
        check("旧版 settings.json 默认推导为 general",
              Settings.load(sroot).content_mode == MODE_GENERAL)
        spath.write_text(json.dumps({"content_mode": "bogus", "r18_mode": False}),
                         encoding="utf-8")
        check("非法 content_mode 回退为 general",
              Settings.load(sroot).content_mode == MODE_GENERAL)
        Settings(content_mode=MODE_ALL, proxy_enabled=True,
                 proxy_host="127.0.0.1", proxy_port=7890).save(sroot)
        loaded = Settings.load(sroot)
        check("代理设置在「全部」档下仍保留",
              loaded.is_proxy_configured() and loaded.content_mode == MODE_ALL)

        # --- 界面语言：顶栏开关落盘，下次启动沿用；手写值归一 ---
        spath.write_text(json.dumps({"content_mode": MODE_GENERAL, "language": LANG_HANT}),
                         encoding="utf-8")
        check("繁体选择落盘后重新加载仍是繁体（重启沿用）",
              Settings.load(sroot).language == LANG_HANT)
        st = Settings.load(sroot)
        st.content_mode = MODE_ALL          # 模拟「又切了别的设置再保存」
        st.save(sroot)
        check("保存其它设置不会把界面语言改回简体",
              Settings.load(sroot).language == LANG_HANT)
        for alias in ("zh-TW", "zh_HK", "zh-Hant-HK", "繁體", "繁体", "traditional"):
            spath.write_text(json.dumps({"language": alias}), encoding="utf-8")
            check(f"手写语言值 {alias} 归一为繁体",
                  Settings.load(sroot).language == LANG_HANT)
        for alias in ("zh-CN", "zh_Hans", "zh_SG", "简体"):
            spath.write_text(json.dumps({"language": alias}), encoding="utf-8")
            check(f"手写语言值 {alias} 归一为简体",
                  Settings.load(sroot).language == LANG_HANS)
        spath.write_text(json.dumps({"language": "klingon"}), encoding="utf-8")
        check("认不出的语言值回退默认",
              Settings.load(sroot).language == DEFAULT_LANGUAGE)
        check("标准标签归一后保持不变",
              normalize_language(LANG_HANT) == LANG_HANT
              and normalize_language(LANG_HANS) == LANG_HANS)
        check("系统语言探测结果合法",
              detect_system_language() in (LANG_HANS, LANG_HANT))

        # --- 后台线程：成功 / 失败 / 取消 ---
        worker_req = la.AddEntryRequest(root=root2, appid="123456", patches=[])
        with mock.patch.object(la, "perform_add", return_value=result):
            worker = AddEntryWorker(worker_req)
            got: list[tuple] = []
            worker.done.connect(lambda ok, msg, aid: got.append((ok, msg, aid)))
            worker.run()
        check("后台线程回报成功与 APPID", len(got) == 1 and got[0][0] and got[0][2] == "123456")
        with mock.patch.object(la, "perform_add", side_effect=ValueError("APPID 不合法")):
            worker2 = AddEntryWorker(worker_req)
            got2: list[tuple] = []
            worker2.done.connect(lambda ok, msg, aid: got2.append((ok, msg, aid)))
            worker2.run()
        check("后台线程把参数错误回报给界面",
              len(got2) == 1 and not got2[0][0] and "生成配置失败" in got2[0][1])
        with mock.patch.object(la, "perform_add", side_effect=la.AddEntryCancelled()):
            worker3 = AddEntryWorker(worker_req)
            got3: list[tuple] = []
            worker3.done.connect(lambda ok, msg, aid: got3.append((ok, msg, aid)))
            worker3.run()
        check("取消不会留下半成品配置",
              len(got3) == 1 and not got3[0][0] and "已取消" in got3[0][1])

        # --- 如龙0：百度网盘手动下载源（真实 config/638970.json） ---
        import json  # noqa: E402
        from src import netdisk as nd  # noqa: E402
        cfg_y_path = ROOT / "config" / "638970.json"
        cfg_y = json.loads(cfg_y_path.read_text(encoding="utf-8"))
        g_yakuza = GameConfig.from_dict(cfg_y, cfg_y_path)
        # 库里后来追加了社区汉化补丁，这里只锁定 3DM 安装器那条（按 id 取，别按下标）
        p_yakuza = next(
            (x for x in g_yakuza.patches if x.id == "yakuza0-3dm-chs-installer"),
            g_yakuza.patches[0],
        )
        check("如龙0 配置能正常解析（3DM 安装器条目仍在库）",
              g_yakuza.appid == "638970" and p_yakuza.id == "yakuza0-3dm-chs-installer")
        check("如龙0 主源是百度网盘且带提取码",
              p_yakuza.url.startswith("https://pan.baidu.com/s/1Q-fg2QHFQ95PU5TqVRdH3A")
              and "pwd=t4w8" in p_yakuza.url)
        check("如龙0 百度网盘被识别为手动下载源",
              nd.classify_url(p_yakuza.url) == ("netdisk", "pan.baidu.com")
              and p_yakuza.is_netdisk)
        check("如龙0 来源标签正确", p_yakuza.source_label == "百度网盘")
        check("如龙0 只保留单一百度网盘来源，无备用地址",
              p_yakuza.alt_urls == [] and len(p_yakuza.all_urls) == 1)
        check("如龙0 是语言类安装器补丁（3DM 安装器为准）",
              p_yakuza.category.value == "language" and p_yakuza.type.value == "installer")
        check("如龙0 第三方来源无认证徽标",
              p_yakuza.cert_kind == "" and not p_yakuza.is_certified)
        check("如龙0 是一般向游戏", not g_yakuza.is_r18_game and not g_yakuza.r18)
        check("如龙0 手动源不预填 localFile", p_yakuza.local_file == "")
        check("如龙0 说明含提取码并明确只下 3DM 安装器",
              "t4w8" in g_yakuza.notes and "只需下载 3DM 汉化安装器" in g_yakuza.notes
              and "Ctrl+Alt+F2" in g_yakuza.notes)
        check("如龙0 描述写明安装向导与不代跑",
              "安装向导" in p_yakuza.description
              and "不会代替你点击向导" in p_yakuza.description)
        check("如龙0 installer 类型不使用 postNote", p_yakuza.post_note == "")
        check("如龙0 头图指向 Steam CDN", "steam/apps/638970/header.jpg" in g_yakuza.header_url)
        check("游民星空详情页不再登记为下载源",
              "down.gamersky.com" not in nd.PROVIDERS)
        # --- Saikey Studios 官网补丁页（真实 config/5055990.json） ---
        cfg_sk_path = ROOT / "config" / "5055990.json"
        cfg_sk = json.loads(cfg_sk_path.read_text(encoding="utf-8"))
        g_sk = GameConfig.from_dict(cfg_sk, cfg_sk_path)
        p_sk = g_sk.patches[0]
        check("Saikey 官网补丁页被识别为手动下载源",
              nd.classify_url(p_sk.url) == ("netdisk", "saikeystudios.com")
              and p_sk.is_netdisk and p_sk.source_label == "Saikey Studios 官网")
        check("Saikey 官方补丁打厂商认证且归类 R18",
              p_sk.cert_kind == "vendor" and p_sk.vendor_name == "Saikey Studios"
              and p_sk.category.value == "r18")
        check("Saikey ZIP 内安装器按脚本安装型配方处理",
              p_sk.type.value == "archive" and p_sk.target.startswith("SaikeyPatch_")
              and not p_sk.strip_root and not p_sk.backup
              and ".exe" in p_sk.post_note)
        check("Saikey 试玩补丁未混入配置",
              all("demo" not in p.url.lower() for p in g_sk.patches)
              and p_sk.url.startswith("https://saikeystudios.com/zh-hans/patches/?patch_product="))
        check("城通网盘正牌域名与 /file/ 老域名都识别为手动源",
              nd.provider_name("https://url93.ctfile.com/f/2014893-406461200")
              == "城通网盘"
              and nd.provider_name("https://u2014893.ctfile.com/f/2014893-485049175-0e0add")
              == "城通网盘"
              and nd.provider_name("https://545c.com/file/2014893-406461200")
              == "城通网盘"
              and nd.provider_name("https://474b.com/file/2014893-453288054")
              == "城通网盘"
              and nd.classify_url("https://545c.com/file/2014893-406461200")[0] == "netdisk")

        # 真实队列：百度网盘手动源 + installer 类型 -> 弹窗确认后交给用户，不解压 exe
        from src.models import PatchType  # noqa: E402
        from src.ui import workers as wu  # noqa: E402
        fake_exe = WORK / "cache" / "3DMGAME-Yakuza0.CHS.Patch.exe"
        fake_exe.parent.mkdir(parents=True, exist_ok=True)
        fake_exe.write_bytes(b"MZ fake installer")
        inst_patch = PatchEntry(
            id="yakuza0-installer", name="3DM 安装器", url=p_yakuza.url,
            type=PatchType.INSTALLER, local_file=str(fake_exe), game=g_yakuza,
        )
        w_installer = PatchWorker(inst_patch, WORK / "game", WORK / "cache",
                                  WORK / "downloads", root=WORK)
        ready: list[tuple[str, str]] = []
        done: list[tuple[bool, str]] = []
        states: list[str] = []
        w_installer.installer_ready.connect(
            lambda pid, path: (ready.append((pid, path)), w_installer.user_decision.set())
        )
        w_installer.finished.connect(lambda ok, msg: done.append((ok, msg)))
        w_installer.state.connect(lambda pid, st, msg: states.append(st))
        with mock.patch.object(wu, "install_archive") as unpack:
            w_installer.run()
        check("3DM 安装器走弹窗确认流程",
              len(ready) == 1 and ready[0][0] == "yakuza0-installer"
              and ready[0][1] == str(fake_exe))
        check("3DM 安装器没有被当压缩包解压", not unpack.called)
        check("3DM 安装器任务正常完成",
              len(done) == 1 and done[0][0] and "安装包已就绪" in done[0][1])
        check("3DM 安装器状态含等待用户",
              "waiting_user" in states and states[-1] == "done")

        print(f"\n全部通过：{PASS} 项断言")
        return 0
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
