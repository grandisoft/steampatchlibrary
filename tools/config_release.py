"""发布「仅配置包」（`_config`）：只更新配置库时不升版本号，版本写成 `<当前版本>_fixN`。

为什么单独一条通道
  只改配置（新增收录、修链接、改游戏名）时，走完整包发版要重打 exe + 重跑 CI 打
  Linux 两包，用户还得下载 68 MB 换程序。仅配置包只含 `config/` 与 `cache/headers/`，
  几 MB，客户端就地覆盖配置即可，不替换程序、不需要重启，且**全平台通用**。

版本号规则
  基版本取 `version.env`（不许改动它），修订号按已有 Release 里的 `v<基版本>_fixN`
  自动 +1；也可以 `--fix N` 指定。形如 `1.2.0_fix1`、`1.2.0_fix2`。
  比较语义：`1.2.0 < 1.2.0_fix1 < 1.2.0_fix2 < 1.3.0`（见 `src/updater.py`）。

产物
  `dist/SteamPatchLibrary_config_v<版本>_fix<N>.7z`，包内布局
  `SteamPatchLibrary/config/<APPID>.json` + `SteamPatchLibrary/cache/headers/<APPID>.jpg`。
  文件名必须带 `_config`，客户端据此认定「仅配置包」。

发布动作（全部经 GitLab API，令牌同 `tools/release.py`）
  1. 上传到 Generic Package Registry —— **目录用基版本**（`…/steampatchlibrary/1.2.0/`），
     免得 GitLab 对 `1.2.0_fix1` 这种版本串挑格式；同一版本下文件名不同，不会冲突。
  2. 建 tag `v<版本>_fix<N>` 与 Release，说明末尾照旧写 `SPL_META`（客户端靠它取体积 + sha256）。
     tag 指向当前 main 的提交，**不会再触发 build-steamos 重打 Linux 包**（配置包不需要）。
     同一条 Release 里还会挂上基版本三个完整包的链接（不重传，只是 asset link）：
     ≤1.2.0 的客户端只认 Release 列表第一条、又不认识「仅配置包」，只挂配置包会让
     它们把 4 MB 的配置 7z 当完整包下载，解压时找不到 exe 而报「更新失败」。
  3. 改写 `version.json`：顶层指向这个配置包，并把上一份完整包的信息存进 `full` 块，
     让还没升到该主版本的老客户端仍能从 `version.json` 拿到完整包
     （`fetch_latest` 对 `full` 有专门兜底；GitLab API 那条路会自动往前翻 Release）。

当前状态（2026-11-18）
  用户决定回到「只发完整包」的旧机制，客户端开关 `src/updater.py::CONFIG_UPDATE_ENABLED=False`，
  整条通道停用、代码原样留着备用。恢复时只需把那个开关改成 True 并随完整版发布，
  本脚本与客户端其余代码都不用动；开关没打开时运行会被拒绝（`--force` 可强行发布）。

用法：

    python tools/config_release.py --notes 说明.md --token glpat-xxx
    python tools/config_release.py --fix 2 --notes 说明.md
    python tools/config_release.py --dry-run                 # 只打包、打印将要发布的版本
    python tools/config_release.py --package dist/xxx.7z     # 用现成的包

维护者脚本（不参与打包、不进 CI）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import release as rel  # noqa: E402  —— 复用令牌 / 上传 / tag / Release 逻辑

DIST = ROOT / "dist"
CONFIG_DIR = ROOT / "config"
HEADER_DIR = ROOT / "cache" / "headers"
VERSION_FILE = ROOT / "version.json"
#: 包内顶层目录，与完整包保持一致（客户端只按目录名挑文件，不依赖这一层）
ARC_ROOT = "SteamPatchLibrary"


def package_name(version: str) -> str:
    """`1.2.0_fix1` -> `SteamPatchLibrary_config_v1.2.0_fix1.7z`（`_config` 是识别标记）。"""
    return f"SteamPatchLibrary_config_v{version}.7z"


def base_version() -> str:
    """基版本：只认 `version.env`，改版本号必须走 bump_version。"""
    return rel.source_version()


def existing_fixes(session, base: str) -> list[int]:
    """已有 Release / tag 里的 `_fixN` 序号（远程查得到才准，查不到就看本地 dist）。"""
    fixes: set[int] = set()
    pattern = re.compile(rf"^v{re.escape(base)}_fix(\d+)$", re.I)
    try:
        resp = session.get(f"{rel.API}/releases", params={"per_page": 100}, timeout=60)
        if resp.status_code == 200:
            for item in resp.json():
                match = pattern.match(str(item.get("tag_name") or ""))
                if match:
                    fixes.add(int(match.group(1)))
    except Exception:                       # noqa: BLE001 —— 查不到就只靠本地文件
        pass
    for path in DIST.glob(f"SteamPatchLibrary_config_v{base}_fix*.7z"):
        match = re.search(rf"_fix(\d+)\.7z$", path.name, re.I)
        if match:
            fixes.add(int(match.group(1)))
    return sorted(fixes)


def config_files() -> list[Path]:
    """要打进配置包的文件：`config/<APPID>.json`（只认纯数字名，模板等不进包）。"""
    return sorted(p for p in CONFIG_DIR.glob("*.json") if p.stem.isdigit())


def header_files() -> list[Path]:
    """头图缓存；本机没有就跳过（客户端会自动补抓）。"""
    if not HEADER_DIR.is_dir():
        return []
    return sorted(p for p in HEADER_DIR.iterdir()
                  if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png"))


def build_package(out: Path) -> Path:
    """把配置与头图打成 7z；包内路径带 `config/` / `cache/headers/` 目录名。"""
    import py7zr

    configs, headers = config_files(), header_files()
    if not configs:
        raise SystemExit("config/ 里没有可发布的配置，先确认工作区是否完整")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    with py7zr.SevenZipFile(out, "w") as archive:
        for path in configs:
            archive.write(path, arcname=f"{ARC_ROOT}/config/{path.name}")
        for path in headers:
            archive.write(path, arcname=f"{ARC_ROOT}/cache/headers/{path.name}")
    print(f"已打包 {out.name}（{len(configs)} 份配置、{len(headers)} 张头图，"
          f"{out.stat().st_size / 1048576:.1f} MB）")
    return out


def verify_package(path: Path) -> None:
    """用客户端的挑选逻辑复核一遍：解出来的必须正好是 config / cache/headers。"""
    import py7zr

    from src import updater

    with py7zr.SevenZipFile(path, "r") as archive:
        names = archive.getnames()
    wanted = updater._config_members(names)
    configs = [v for v in wanted.values() if v.startswith("config/")]
    headers = [v for v in wanted.values() if v.startswith("cache/headers/")]
    if not configs:
        raise SystemExit("包内没有客户端认得出来的配置，别发布")
    if len(wanted) != len(names):
        ignored = sorted(set(names) - set(wanted))
        print(f"提示：{len(ignored)} 个条目客户端会忽略，例如 {ignored[:3]}")
    print(f"包内核对：{len(configs)} 份配置、{len(headers)} 张头图，"
          f"客户端可识别 {len(wanted)} 个文件")


def write_version_json(version: str, tag: str, asset: dict, notes: str) -> Path:
    """顶层指向配置包，上一份完整包挪进 `full` 块（老客户端靠它升级）。"""
    try:
        payload = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload = {}

    full_keys = ("version", "tag", "title", "release", "package_name", "package",
                 "package_size", "package_sha256", "date")
    previous = payload.get("full") if isinstance(payload.get("full"), dict) else None
    if not previous and payload.get("package"):
        previous = {key: payload[key] for key in full_keys if payload.get(key)}
        # 完整包的版本号不能带 _fix，落到「上一份完整包」才是对的
        if "_fix" in str(previous.get("version") or "").lower():
            previous = None

    payload.update({
        "version": version,
        "tag": tag,
        "title": f"v{version}",
        "date": time.strftime("%Y-%m-%d"),
        "notes": notes.strip()[:1500],
        "release": f"{rel.REPO_URL}/-/releases/{tag}",
        "package_name": asset["name"],
        "package": asset["url"],
        "package_size": asset["size"],
        "package_sha256": asset["sha256"],
    })
    if previous:
        payload["full"] = previous
    VERSION_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    print(f"已写入 {VERSION_FILE.relative_to(ROOT)}（顶层指向配置包"
          + ("，full 块保留完整包" if previous else "") + "）")
    return VERSION_FILE


def full_package_assets(session, base: str) -> list[dict]:
    """基版本已上传的完整包（Win 7z / AppImage / tar.gz），一并挂到配置包的 Release 上。

    为什么必须挂：1.2.0 及更早的客户端只看 Release 列表**第一条**，也没有「仅配置
    包」这个概念。配置包独占一条 Release 时，它们会把几 MB 的配置 7z 当完整包下载，
    解压时找不到 exe → 报「更新失败」而且反复提示。同一条 Release 里带上完整包链接
    后，老客户端按老规则挑到 7z 完整包，正常升到基版本；新客户端仍然优先拿配置包
    （``_asset_rank`` 里仅配置包排最前）。

    不重传：直接按 Generic Package 的版本目录拼出直链，只多几条 asset link。
    查不到（权限 / 网络 / 老版本没有包）就返回空列表——宁可退化成「只挂配置包」，
    也不能挡住发布本身。
    """
    from src import updater          # 只是复用「仅配置包」的识别规则

    params = {"package_type": "generic", "package_name": rel.PACKAGE_NAME,
              "per_page": 100}
    try:
        resp = session.get(f"{rel.API}/packages", params=params, timeout=60)
        if resp.status_code != 200:
            print(f"提示：列不出 v{base} 的完整包（HTTP {resp.status_code}），"
                  "本次只挂配置包")
            return []
        target = next((item for item in resp.json()
                       if str(item.get("version") or "") == base), None)
        if not target:
            print(f"提示：Generic Package 里没有 v{base}，本次只挂配置包")
            return []
        files = session.get(f"{rel.API}/packages/{target.get('id')}/package_files",
                            params={"per_page": 100}, timeout=60)
        if files.status_code != 200:
            print(f"提示：列不出 v{base} 的包内文件（HTTP {files.status_code}），"
                  "本次只挂配置包")
            return []
        out: list[dict] = []
        for item in files.json():
            name = str(item.get("file_name") or "")
            if not name or updater.is_config_package(name):
                continue             # 配置包与自己同在基版本目录下，别重复挂
            out.append({
                "name": name,
                "url": f"{rel.API}/packages/generic/{rel.PACKAGE_NAME}/{base}/{name}",
                "size": int(item.get("size") or 0),
                "sha256": "",
            })
    except Exception as exc:         # noqa: BLE001 —— 挂不上也不该中断发布
        print(f"提示：列完整包失败（{type(exc).__name__}），本次只挂配置包")
        return []
    if out:
        print(f"v{base} 的完整包 {len(out)} 个会一并挂到本次 Release"
              "（≤1.2.0 的客户端靠它们升级）")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="发布仅配置包（不升版本号，版本为 <当前版本>_fixN）")
    parser.add_argument("--fix", type=int, default=0, help="修订号；默认按已有 Release 自动 +1")
    parser.add_argument("--package", default="", help="用现成的 7z（默认现场打包）")
    parser.add_argument("--notes", default="", help="发布说明文件（Markdown）")
    parser.add_argument("--token", default="", help="GitLab PAT；也可用 GITLAB_TOKEN")
    parser.add_argument("--proxy", default=os.environ.get("GITLAB_PROXY", ""),
                        help="可选代理，例如 http://127.0.0.1:7890")
    parser.add_argument("--dry-run", action="store_true", help="只打包并打印计划，不联网")
    parser.add_argument("--force", action="store_true",
                        help="客户端通道已停用时仍然发布（默认拒绝）")
    args = parser.parse_args()

    from src import updater
    if not updater.CONFIG_UPDATE_ENABLED and not args.force:
        raise SystemExit(
            "客户端仅配置包通道已停用（src/updater.py::CONFIG_UPDATE_ENABLED=False）：\n"
            "  现在发出去的配置包，客户端一律不会提示、也不会安装。\n"
            "要恢复整条通道：把开关改成 True 并随下一个完整版发布；\n"
            "只是想把包装上仓库备用，加 --force。")

    base = base_version()
    token = "" if args.dry_run else rel.gitlab_token(args.token)
    session = rel.make_session(token, args.proxy) if token else None

    fix = args.fix or (max(existing_fixes(session, base), default=0) + 1 if session else 1)
    if fix < 1:
        raise SystemExit("--fix 必须是正整数")
    version = f"{base}_fix{fix}"
    tag = f"v{version}"
    print(f"基版本 {base} → 本次配置包版本 {version}（tag {tag}）")

    package = Path(args.package) if args.package else DIST / package_name(version)
    if args.package:
        if not package.is_file():
            raise SystemExit(f"找不到 {package}")
        print(f"使用现成包 {package}")
    else:
        package = build_package(package)
    verify_package(package)
    digest = rel.sha256_of(package)

    if not args.notes:
        print("提示：没给 --notes，发布说明会只写一行默认文案")
    notes = (Path(args.notes).read_text(encoding="utf-8").strip() if args.notes
             else f"仅配置包 {version}：只更新配置库，不替换程序、无需重启。")

    if args.dry_run:
        print(f"dry-run：{package.name}  sha256={digest}  "
              f"size={package.stat().st_size}")
        # 顺手把「会一并挂上的完整包」列出来：发布列表是公开的，没令牌也能查
        try:
            probe = rel.make_session("", args.proxy or None)
            extras = full_package_assets(probe, base)
            probe.close()
            if not extras:
                print("注意：查不到基版本完整包，发布后老客户端只能看到配置包")
        except Exception as exc:      # noqa: BLE001 —— 离线 dry-run 不该因联网失败而报错
            print(f"提示：离线，没核对基版本完整包（{type(exc).__name__}）")
        print("未上传、未建 tag、未改 version.json")
        return 0

    # 上传：Generic Package 的版本目录沿用基版本，避免 GitLab 对 _fix 版本串挑剔
    asset = rel.upload_package(session, base, package)
    print(f"上传完成：{asset['url']}")

    # 同一条 Release 再挂基版本完整包，让不认「仅配置包」的老客户端也能升上来
    extras = full_package_assets(session, base)
    rel.ensure_tag(session, tag)
    rel.ensure_release(session, tag, version, notes, [asset, *extras])
    rel.link_assets(session, tag, [asset, *extras])

    write_version_json(version, tag, asset, notes)
    print("\n下一步：")
    print(f"  1. git add version.json && git commit -m \"release: {version}（仅配置包）\"")
    print("  2. git -c http.proxy= push gitlab main")
    print(f"  3. 打开 {rel.REPO_URL}/-/releases/{tag} 核对资产与说明")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
