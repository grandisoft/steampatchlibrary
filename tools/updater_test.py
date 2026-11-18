"""仅配置包（`_config`）更新回归测试。

背景：只改配置库、不动程序时不再升版本号，而是发一个名字带 ``_config`` 的 7z，
版本号写成 ``<当前版本>_fixN``。本测试盯住实现语义：

  1. 版本比较：``1.2.0 < 1.2.0_fix1 < 1.2.0_fix2 < 1.3.0``；
  2. 资产识别：带 ``_config`` 的 7z 才是仅配置包，完整包 / zip 都不算；
  3. 平台无关：Windows 与 Linux 都能拿到同一个仅配置包，且排在完整包之前；
  4. 适用性：仅配置包只覆盖**同主版本**，老客户端要继续拿到完整包；
  5. fetch_latest：最新一条只是仅配置包时，会往前翻到上一个完整包；
     version.json 的 ``full`` 块同样能兜住老客户端；
  6. 就地应用：解出 config / cache/headers 覆盖到程序目录，旧文件先备份，
     包里没有的文件（用户自建）不动，且记下已应用的配置包版本；
  7. 包里没有配置时拒绝应用（防止把错包铺进程序目录）。

注意：这条通道**线上已停用**（`src/updater.py::CONFIG_UPDATE_ENABLED=False`，代码留着备用），
下面这些用例运行时会临时把它打开，末尾再切回停用状态验证「回到只发完整包的旧机制」。

运行： python tools/updater_test.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import updater  # noqa: E402

PASS = 0


def check(label: str, cond: bool, detail=None) -> None:
    global PASS
    if not cond:
        raise AssertionError(f"FAIL: {label} -> {detail!r}")
    PASS += 1
    print(f"  [ok] {label}")


CONFIG_PKG = "SteamPatchLibrary_config_v1.2.0_fix1.7z"
CONFIG_PKG2 = "SteamPatchLibrary_config_v1.2.0_fix2.7z"
WIN_PKG = "SteamPatchLibrary-windows-x64-v1.2.0.7z"
LIN_PKG = "SteamPatchLibrary-linux-x64-v1.2.0.7z"


def release(tag: str, names: list[str], description: str = "") -> dict:
    """拼一份 GitLab 形态的 Release（assets.links）。"""
    return {
        "tag_name": tag,
        "name": tag,
        "description": description,
        "released_at": "2026-11-18T00:00:00Z",
        "assets": {
            "count": len(names),
            "links": [
                {"name": n, "url": f"https://example.com/{n}", "direct_asset_url":
                 f"https://example.com/{n}"}
                for n in names
            ],
        },
    }


# --------------------------------------------------------------- 假网络
class FakeResp:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise AssertionError(f"unexpected HTTP {self.status_code}")


class FakeSession:
    """按 URL 子串返回预置响应；没匹配上的返回 404。"""

    def __init__(self, routes: dict[str, FakeResp]):
        self.routes = routes
        self.headers: dict[str, str] = {}

    def get(self, url: str, **_kw):
        for key, resp in self.routes.items():
            if key in url:
                return resp
        return FakeResp(404)

    def close(self) -> None:
        pass


def fetch_with(releases: list[dict], version_json: dict | None, local: str,
               platform: str = "windows"):
    """在假网络上跑一次 fetch_latest。"""
    routes = {
        "/releases": FakeResp(200, releases),
        "version.json": FakeResp(200, version_json) if version_json else FakeResp(404),
    }
    original_session = updater.make_session
    original_platform = updater.current_platform
    updater.make_session = lambda _proxies=None: FakeSession(routes)
    updater.current_platform = lambda: platform
    try:
        return updater.fetch_latest(local=local)
    finally:
        updater.make_session = original_session
        updater.current_platform = original_platform


# --------------------------------------------------------------- 造包
def build_config_package(path: Path, files: dict[str, str]) -> Path:
    """把 {包内路径: 内容} 打成 7z，模拟发布出来的仅配置包。"""
    import py7zr

    staging = path.parent / "staging"
    for name, text in files.items():
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with py7zr.SevenZipFile(path, mode="w") as archive:
        archive.writeall(str(staging), arcname="SteamPatchLibrary")
    return path


def main() -> None:
    # 通道已按用户要求停用（src/updater.py::CONFIG_UPDATE_ENABLED=False）：代码留着备用，
    # 这里显式打开，让备用逻辑继续被测到；末尾再切回停用状态验证「回到旧机制」。
    updater.CONFIG_UPDATE_ENABLED = True
    print("版本比较（仅配置包的 _fixN）")
    check("1.2.0 解析成 (1,2,0)", updater.parse_version("1.2.0") == (1, 2, 0))
    check("_fix 不污染主版本", updater.parse_version("1.2.0_fix3") == (1, 2, 0))
    check("split_version 拆出修订号",
          updater.split_version("v1.2.0_fix3") == ((1, 2, 0), 3))
    check("无 _fix 记 0", updater.split_version("1.2.0") == ((1, 2, 0), 0))
    check("fix1 高于本体", updater.is_newer("1.2.0_fix1", "1.2.0"))
    check("本体不高于 fix1", not updater.is_newer("1.2.0", "1.2.0_fix1"))
    check("fix2 高于 fix1", updater.is_newer("1.2.0_fix2", "1.2.0_fix1"))
    check("同 fix 不算新", not updater.is_newer("1.2.0_fix1", "1.2.0_fix1"))
    check("主版本优先于修订号", updater.is_newer("1.3.0", "1.2.0_fix9"))
    check("1.2 与 1.2.0 视为同版本",
          not updater.is_newer("1.2", "1.2.0") and not updater.is_newer("1.2.0", "1.2"))
    check("max_version 认得出 fix",
          updater.max_version("1.2.0", "1.2.0_fix2") == "1.2.0_fix2")
    check("max_version 跨主版本", updater.max_version("1.3.0", "1.2.0_fix9") == "1.3.0")
    check("max_version 忽略空值", updater.max_version("", "1.2.0") == "1.2.0")

    print("资产识别")
    check("_config 7z 是仅配置包", updater.is_config_package(CONFIG_PKG))
    check("-config 写法也认",
          updater.is_config_package("SteamPatchLibrary-config-v1.2.0_fix1.7z"))
    check("完整包不是", not updater.is_config_package(WIN_PKG))
    check("zip 不认", not updater.is_config_package("SteamPatchLibrary_config_v1.2.0.zip"))
    check("名字里带 configuration 不算",
          not updater.is_config_package("SteamPatchLibrary_configuration-v1.7z"))

    print("平台判定与优先级")
    for plat in ("windows", "linux"):
        check(f"{plat} 都认仅配置包",
              updater._asset_rank(CONFIG_PKG, plat) > 0)
    check("仅配置包排在完整包前",
          updater._asset_rank(CONFIG_PKG, "windows")
          > updater._asset_rank(WIN_PKG, "windows"))
    check("它平台的完整包仍被排除",
          updater._asset_rank(LIN_PKG, "windows") < 0)

    print("Release 解析")
    payload = release("v1.2.0_fix1", [CONFIG_PKG])
    info = updater.parse_release(payload, platform="windows")
    check("解析出仅配置包标记", bool(info and info.is_config_only), )
    check("版本号保留 _fix", info.version == "1.2.0_fix1")
    both = updater.parse_release(
        release("v1.2.0_fix1", [WIN_PKG, CONFIG_PKG]), platform="windows")
    check("同一 Release 同时挂了完整包时优先仅配置包",
          both and both.asset_name == CONFIG_PKG and both.is_config_only)
    full = updater.parse_release(release("v1.2.0", [WIN_PKG]), platform="windows")
    check("完整包不被误标", full and not full.is_config_only)

    print("适用性（update_kind）")
    fix1 = updater.ReleaseInfo(version="1.2.0_fix1", asset_name=CONFIG_PKG,
                               asset_url="https://example.com/a.7z", is_config_only=True)
    check("同主版本 → 配置更新", updater.update_kind(fix1, "1.2.0") == "config")
    check("已应用同一 fix → 不再提示", updater.update_kind(fix1, "1.2.0_fix1") == "")
    check("老主版本 → 不给配置包", updater.update_kind(fix1, "1.1.9") == "")
    check("新主版本 → 不给配置包", updater.update_kind(fix1, "1.3.0") == "")
    full_info = updater.ReleaseInfo(version="1.2.0", asset_name=WIN_PKG,
                                    asset_url="https://example.com/b.7z")
    check("完整包走高版本路径", updater.update_kind(full_info, "1.1.9") == "full")
    check("同版本完整包不提示", updater.update_kind(full_info, "1.2.0") == "")
    check("has_applicable_update 跟随同一判据",
          updater.has_applicable_update(fix1, "1.2.0")
          and not updater.has_applicable_update(fix1, "1.1.9"))

    print("fetch_latest：最新一条是仅配置包")
    result = fetch_with([release("v1.2.0_fix1", [CONFIG_PKG])],
                        {"version": "1.2.0_fix1", "package": "https://example.com/c.7z",
                         "package_name": CONFIG_PKG}, local="1.2.0")
    check("1.2.0 客户端能拿到配置包",
          result.ok and result.info and result.info.is_config_only)
    check("来源是 Release 列表", result.source == "GitLab API", result.source)

    result = fetch_with([release("v1.2.0_fix1", [CONFIG_PKG]), release("v1.2.0", [WIN_PKG])],
                        {"version": "1.2.0_fix1", "package": "https://example.com/c.7z",
                         "package_name": CONFIG_PKG}, local="1.1.9")
    check("1.1.9 客户端往前翻到完整包",
          result.ok and result.info and result.info.version == "1.2.0"
          and not result.info.is_config_only, result.info)
    check("完整包路径被判为 full",
          updater.update_kind(result.info, "1.1.9") == "full")

    # 同一条 Release 同时挂了配置包与完整包：配置包不适用的客户端别被卡在这一条
    result = fetch_with([release("v1.2.0_fix1", [WIN_PKG, CONFIG_PKG])], None, local="1.1.9")
    check("同 Release 双资产时老客户端拿到完整包",
          result.ok and result.info and result.info.asset_name == WIN_PKG
          and not result.info.is_config_only, result.info)
    result = fetch_with([release("v1.2.0_fix1", [WIN_PKG, CONFIG_PKG])], None, local="1.2.0")
    check("同 Release 双资产时同版本客户端拿配置包",
          result.ok and result.info and result.info.is_config_only, result.info)

    # 线上真实布局：配置包 Release 里还挂着基版本的三个完整包（见 tools/config_release.py），
    # ≤1.2.0 的老客户端只认列表第一条、也不认识 `_config`，靠这几个链接才不会装错包。
    print("真实布局：配置包 Release 附带基版本完整包")
    LIN_TGZ = "SteamPatchLibrary-linux-x64-v1.2.0.tar.gz"
    LIN_APP = "SteamPatchLibrary-linux-x64-v1.2.0.AppImage"
    mixed = [release("v1.2.0_fix1", [CONFIG_PKG, WIN_PKG, LIN_TGZ, LIN_APP])]
    result = fetch_with(mixed, None, local="1.2.0")
    check("同版本客户端仍挑配置包",
          result.ok and result.info and result.info.is_config_only
          and result.info.asset_name == CONFIG_PKG, result.info)
    result = fetch_with(mixed, None, local="1.1.9")
    check("老版本客户端在这条里改拿完整包",
          result.ok and result.info and result.info.asset_name == WIN_PKG
          and updater.update_kind(result.info, "1.1.9") == "full", result.info)
    result = fetch_with(mixed, None, local="1.2.0", platform="linux")
    check("Linux 同版本客户端也拿配置包",
          result.ok and result.info and result.info.is_config_only, result.info)
    result = fetch_with(mixed, None, local="1.1.9", platform="linux")
    check("Linux 老版本不会被配置包误导", result.ok and result.info is None, result)

    result = fetch_with([release("v1.2.0_fix1", [CONFIG_PKG])],
                        {"version": "1.2.0_fix1", "package": "https://example.com/c.7z",
                         "package_name": CONFIG_PKG, "package_size": 900000,
                         "package_sha256": "c" * 64}, local="1.2.0_fix1")
    check("同一 fix 不再提示", result.ok and result.info is None, result)
    check("空结果给出原因", "仅配置包" in (result.message or ""), result.message)

    full_block = {"version": "1.2.0", "package": "https://example.com/b.7z",
                  "package_name": WIN_PKG, "package_size": 1234, "package_sha256": "d" * 64}
    result = fetch_with([], {"version": "1.2.0_fix1",
                             "package": "https://example.com/c.7z",
                             "package_name": CONFIG_PKG},
                        local="1.1.9")
    check("没有 Release 时仅配置包对老客户端无效",
          result.ok and result.info is None, result)

    routes_payload = {"version": "1.2.0_fix1", "package": "https://example.com/c.7z",
                      "package_name": CONFIG_PKG, "full": full_block}
    result = fetch_with([], routes_payload, local="1.1.9")
    check("version.json 的 full 块兜住老客户端",
          result.ok and result.info and result.info.version == "1.2.0"
          and not result.info.is_config_only, result.info)
    check("full 块带来的体积/摘要可用",
          result.info.asset_size == 1234 and result.info.asset_sha256 == "d" * 64)

    result = fetch_with([], routes_payload, local="1.2.0")
    check("新客户端仍优先拿配置包",
          result.ok and result.info and result.info.is_config_only)

    print("仅配置包：资产名里的平台标识不影响取包")
    version_file = updater.parse_version_file(
        {"version": "1.2.0_fix1", "package": "https://example.com/c.7z",
         "package_name": "SteamPatchLibrary_linux-x64_config_v1.2.0_fix1.7z"},
        platform="windows")
    check("标了 linux 的配置包 Windows 也留地址",
          version_file and version_file.has_asset and version_file.is_config_only)

    print("就地应用配置包")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        package = build_config_package(work / "pkg" / CONFIG_PKG, {
            "config/100.json": '{"appid": "100", "name": "新版"}',
            "config/200.json": '{"appid": "200", "name": "新增"}',
            "cache/headers/100.jpg": "fake-jpeg",
            "README.txt": "不该被铺出去",
        })
        root = work / "app"
        (root / "config").mkdir(parents=True)
        (root / "config" / "100.json").write_text('{"name": "旧版"}', encoding="utf-8")
        (root / "config" / "999.json").write_text('{"name": "用户自建"}', encoding="utf-8")

        stats = updater.apply_config_package(package, root, "1.2.0_fix1",
                                            log=lambda _m: None)
        check("覆盖 1 份、新增 2 份（配置 + 头图）",
              stats["updated"] == 1 and stats["added"] == 2, stats)
        check("没有写入错误", not stats["errors"], stats["errors"])
        check("旧配置被覆盖",
              json.loads((root / "config" / "100.json").read_text(encoding="utf-8"))["name"]
              == "新版")
        check("新配置落地", (root / "config" / "200.json").exists())
        check("用户自建配置保留", (root / "config" / "999.json").exists())
        check("头图缓存跟着落盘", (root / "cache" / "headers" / "100.jpg").exists())
        check("包里的无关文件不铺出去", not (root / "README.txt").exists())
        backups = list((root / "backups").glob("config-update-*/config/100.json"))
        check("覆盖前留了备份", len(backups) == 1, backups)
        check("备份内容是旧的",
              "旧版" in backups[0].read_text(encoding="utf-8"))
        check("记下已应用的配置包版本",
              updater.read_config_version(root) == "1.2.0_fix1")
        check("包体用完后删除", not package.exists())

        again = updater.apply_config_package(
            build_config_package(work / "pkg2" / CONFIG_PKG, {
                "config/100.json": '{"appid": "100", "name": "新版"}'}),
            root, "1.2.0_fix1", log=lambda _m: None)
        check("再次应用不会凭空算新增", again["added"] == 0 and again["updated"] == 1, again)
        check("同一版本不重复备份目录爆炸",
              len(list((root / "backups").glob("config-update-*"))) == 2)

        empty = build_config_package(work / "pkg3" / "bad.7z", {"README.txt": "x"})
        try:
            updater.apply_config_package(empty, root, log=lambda _m: None)
        except updater.UpdateError as exc:
            check("包里没有配置就拒绝", "没有 config" in str(exc), exc)
        else:
            raise AssertionError("FAIL: 空包应当被拒绝")

        bad = work / "not-a-package.7z"
        bad.write_bytes(b"not a real 7z")
        try:
            updater.apply_config_package(bad, root, log=lambda _m: None)
        except updater.UpdateError:
            check("坏包只报 UpdateError", True)
        else:
            raise AssertionError("FAIL: 坏包应当抛 UpdateError")

    print("已应用版本参与比较")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        check("没记录时读空串", updater.read_config_version(root) == "")
        updater.mark_config_version(root, "1.2.0_fix3")
        check("读回记录", updater.read_config_version(root) == "1.2.0_fix3")
        check("与程序版本取较新",
              updater.max_version("1.2.0", updater.read_config_version(root)) == "1.2.0_fix3")

    print("通道停用（线上默认状态）：等价于「只发完整包」的旧机制")
    updater.CONFIG_UPDATE_ENABLED = False
    try:
        check("配置包不再算更新",
              updater.update_kind(fix1, "1.2.0") == "")
        check("has_applicable_update 跟着关掉",
              not updater.has_applicable_update(fix1, "1.2.0"))
        check("配置包仍认得出来（只是不适用）",
              updater.parse_release(release("v1.2.0_fix1", [CONFIG_PKG]),
                                    platform="windows").is_config_only)
        result = fetch_with([release("v1.2.0_fix1", [CONFIG_PKG])], None, local="1.2.0")
        check("只发配置包 → 不提示升级", result.ok and result.info is None, result)
        check("日志说清「通道已停用」",
              "配置更新通道已停用" in (result.message or ""), result.message)
        result = fetch_with([release("v1.2.0_fix1", [CONFIG_PKG]),
                             release("v1.2.0", [WIN_PKG])], None, local="1.1.9")
        check("老客户端照旧往前翻到完整包",
              result.ok and result.info and result.info.version == "1.2.0"
              and not result.info.is_config_only, result.info)
        result = fetch_with([release("v1.2.0_fix1", [CONFIG_PKG, WIN_PKG])],
                            None, local="1.2.0")
        check("同一条里只认完整包（版本相同 → 不提示）",
              result.ok and result.info is None, result)
        info = updater.parse_version_file(
            {"version": "1.2.0_fix1", "package": "https://example.com/c.7z",
             "package_name": CONFIG_PKG}, platform="windows")
        check("version.json 指向配置包时也不当作更新",
              info is not None and info.is_config_only
              and not updater.has_applicable_update(info, "1.2.0"), info)
        result = fetch_with([], {"version": "1.2.0_fix1",
                                 "package": "https://example.com/c.7z",
                                 "package_name": CONFIG_PKG, "full": full_block},
                            local="1.1.9")
        check("仍有 full 块可拿完整包",
              result.ok and result.info and result.info.version == "1.2.0", result.info)
    finally:
        updater.CONFIG_UPDATE_ENABLED = False

    print(f"\n全部通过：{PASS} 项")


if __name__ == "__main__":
    main()
