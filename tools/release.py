"""发布 Release（GitLab）：上传安装包、创建 Release / asset link、刷新 version.json。

默认只发完整包，产物名带平台与版本（Windows 主程序 exe 例外，固定名）：

  - `SteamPatchLibrary-windows-x64-v<版本>.7z` —— 主程序 + 全部配置，7z 极限压缩。
  - `--with-linux` 时再带上 dist 里的 `...-linux-x64-v<版本>.AppImage` / `.tar.gz`
    （v1.1.7 起 SteamOS 产物也挂 Release；这两个包只供手动下载，客户端不拿它们自更新）。

裸 exe（`SteamPatchLibrary.exe`，按约定不带平台与版本号）只在 `--with-exe` 时额外挂一份
（给只认 .exe 的老客户端救急，v1.1.1 起不再发）。客户端优先下 7z 完整包
（`parse_release` 挑 .7z，`version.json` 里读 `package`），没有 .7z 才退回 `asset`。

`--attach <tag>` 是增量模式：Release 已发过 Windows 包后，用它把 CI 回拷的 Linux 产物补挂上去。
同名资产不会重传（Generic Package Registry 拒绝同版本同名覆盖），SPL_META 主包校验值原样保留。

只改配置库、不动程序时**不要**用本脚本升版本重发完整包，改用 `tools/config_release.py`
发一个名字带 `_config` 的仅配置包（版本写成 `<当前版本>_fixN`，全平台通用，客户端就地
覆盖配置、不需要重启）。注意 `write_version_json` 写完整包时会清掉 `full` 兜底块。

配置库自 2026-11-15 起**不进 git 仓库**，只随完整包分发（仓库仅留 `config/_template.json`）。
本脚本先 `upload_package` 上传 7z，再 `ensure_tag` 建 tag；tag 会触发 CI 的 `build-steamos`，
该 job 从刚上传的 7z 里解出 `<APPID>.json` 注入 `config/` 后才打 Linux 包。
**所以顺序不能反**：7z 未上传就建 tag，CI 会因配置数量不足直接失败，不会产出空配置包。
发版流程与回拷 Linux 产物的步骤见根目录 README「发布（维护者）」。

与 GitHub 版的区别
  - GitLab 不会随 Release 自动建 tag，脚本先调 Repository Tags API 确保 tag 存在；
  - 资产不是上传成二进制，而是传到 Generic Package Registry（失败则退回 project uploads），
    再把下载直链挂成 Release asset link；
  - GitLab 的 asset link 不带体积与摘要，脚本把两者写进发布说明末尾的 `SPL_META` 块，
    客户端 `parse_release()` 从中读取，体积 + SHA256 两道校验不降级。

令牌：`--token` 或环境变量 `GITLAB_TOKEN`，scope 需要 `api` + `write_repository`。
      git 凭据管理器里那份 `oauth2` 令牌**只能 git push**，调 API 会 403。

维护者脚本（不参与打包）。用法：

    python tools/release.py                                    # 自动用 dist 里当前版本的 7z
    python tools/release.py --package dist/xxx.7z              # 指定完整包
    python tools/release.py --package ... --with-exe           # 完整包 + 裸 exe 一起发
    python tools/release.py --package ... --notes 更新说明.txt --token glpat-xxx
    python tools/release.py --delete v1.2.0                    # 删掉某个标签的 Release
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
PROJECT_ID = "88943995"
PROJECT_PATH = "wknet1988/steampatchlibrary"
REPO_URL = f"https://gitlab.com/{PROJECT_PATH}"
API = f"https://gitlab.com/api/v4/projects/{PROJECT_ID}"
PACKAGE_NAME = "steampatchlibrary"      # Generic Package Registry 里的包名
VERSION_FILE = ROOT / "version.json"
APP_VERSION_FILE = ROOT / "version.env"


def default_artifacts() -> tuple[Path, Path]:
    """当前版本的默认产物：(裸 exe, 7z 完整包)。

    exe 固定叫 SteamPatchLibrary.exe（不带平台/版本），7z 名由 version.env 决定。
    """
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from src.version import artifact_name

    return DIST / "SteamPatchLibrary.exe", DIST / artifact_name("windows", ".7z")


def source_version() -> str:
    """版本号唯一来源：仓库根 ``version.env``（代码里不再硬编码）。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from src.version import FALLBACK_VERSION, read_version

    version = read_version()
    if not version or version == FALLBACK_VERSION:
        raise SystemExit(f"读不到 {APP_VERSION_FILE} 里的版本号")
    return version


def gitlab_token(explicit: str = "") -> str:
    token = (explicit or os.environ.get("GITLAB_TOKEN") or "").strip()
    if not token:
        raise SystemExit(
            "需要 GitLab Personal Access Token（scope: api + write_repository）：\n"
            "  用 --token 传入，或设置环境变量 GITLAB_TOKEN。\n"
            "  注意 git credential fill 里那份 oauth2 令牌只能用于 git push，调 API 会 403。"
        )
    return token


def make_session(token: str, proxy: str | None) -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "PRIVATE-TOKEN": token,
        "Accept": "application/json",
        "User-Agent": "SteamPatchLibrary-release-tool",
    })
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    else:
        session.trust_env = False
    return session


def api(session: requests.Session, method: str, path: str, **kw):
    resp = session.request(method, API + path, timeout=120, **kw)
    if resp.status_code >= 300:
        raise SystemExit(f"{method} {path} -> {resp.status_code}\n{resp.text[:800]}")
    return resp.json() if resp.content else {}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_release(session: requests.Session, tag: str):
    resp = session.get(f"{API}/releases/{tag}", timeout=60)
    return resp.json() if resp.status_code == 200 else None


def ensure_tag(session: requests.Session, tag: str) -> None:
    """GitLab 建 Release 前 tag 必须已存在（不像 GitHub 会顺带创建）。"""
    resp = session.get(f"{API}/repository/tags/{tag}", timeout=60)
    if resp.status_code == 200:
        print(f"tag {tag} 已存在")
        return
    api(session, "POST", "/repository/tags", json={"tag_name": tag, "ref": "main"})
    print(f"已创建 tag {tag}（指向 main）")


def delete_release(session: requests.Session, tag: str) -> None:
    if not find_release(session, tag):
        print(f"没有 {tag} 这个 Release")
        return
    api(session, "DELETE", f"/releases/{tag}")
    print(f"已删除 Release {tag}")
    resp = session.delete(f"{API}/repository/tags/{tag}", timeout=60)
    print("标签删除：", resp.status_code)


def _upload_project_file(session: requests.Session, asset: Path) -> dict:
    """Generic Package Registry 不可用时的兜底：项目 uploads + 绝对直链。"""
    with open(asset, "rb") as handle:
        resp = session.post(
            f"{API}/uploads",
            files={"file": (asset.name, handle, "application/octet-stream")},
            timeout=1800,
        )
    if resp.status_code >= 300:
        raise SystemExit(f"项目 uploads 也失败：{resp.status_code}\n{resp.text[:800]}")
    url = resp.json().get("url") or ""
    if not url:
        raise SystemExit("项目 uploads 没有返回 url")
    return {"name": asset.name, "url": f"{REPO_URL}{url}",
            "size": asset.stat().st_size, "sha256": sha256_of(asset)}


def upload_package(session: requests.Session, version: str, asset: Path) -> dict:
    """把资产传进 Generic Package Registry，返回可直接下载的 URL 与校验值。"""
    size = asset.stat().st_size
    url = f"{API}/packages/generic/{PACKAGE_NAME}/{version}/{asset.name}"
    with open(asset, "rb") as handle:
        resp = session.put(
            url, data=handle, timeout=1800,
            headers={"Content-Type": "application/octet-stream",
                     "Content-Length": str(size)},
        )
    if resp.status_code >= 300:
        print(f"Generic Package Registry 返回 {resp.status_code}，改用项目 uploads …")
        return _upload_project_file(session, asset)
    print(f"已上传 {asset.name}（{size / 1048576:.1f} MB）")
    return {"name": asset.name, "url": url, "size": size, "sha256": sha256_of(asset)}


def linux_artifacts(version: str) -> list[Path]:
    """dist 里当前版本的 SteamOS 产物（从 CI artifacts 回拷得到），缺哪个就跳过哪个。"""
    out: list[Path] = []
    for suffix in (".AppImage", ".tar.gz"):
        hits = sorted(DIST.glob(f"SteamPatchLibrary-linux-*-v{version}{suffix}"))
        if hits:
            out.append(hits[-1])
    return out


def attach_release(session: requests.Session, tag: str, version: str,
                   paths: list[Path], notes_file: str) -> None:
    """给已存在的 Release 追加资产：不重传同名资产、不动 tag 与主包校验值。"""
    release = find_release(session, tag)
    if not release:
        raise SystemExit(f"找不到 Release {tag}")
    existing = (release.get("assets") or {}).get("links") or []
    known = {str(x.get("name") or "") for x in existing}
    fresh = [p for p in paths if p.name not in known]
    if not fresh:
        print("这些资产已挂在 Release 上，跳过上传")
    else:
        assets = [upload_package(session, version, p) for p in fresh]
        link_assets(session, tag, assets)
        for p in fresh:
            print(f"本地 {p.name} sha256 = {sha256_of(p)}")

    if notes_file:
        notes = Path(notes_file).read_text(encoding="utf-8").rstrip()
        # 线上说明末尾的 SPL_META 只描述 Windows 主包：原样搬过来，
        # 免得 Linux 包被误认成主包、拿到 7z 的体积与摘要。
        desc = str(release.get("description") or "")
        block = re.search(r"<!--\s*SPL_META.*?-->", desc, re.S | re.I)
        if not block:
            raise SystemExit("线上说明缺少 SPL_META，拒绝覆盖 description")
        api(session, "PUT", f"/releases/{tag}",
            json={"description": notes + "\n\n" + block.group(0)})
        print(f"已更新 Release {tag} 说明（保留 SPL_META 主包校验值）")

        payload = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
        payload["notes"] = notes.strip()[:1500]
        VERSION_FILE.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("已同步 version.json 的 notes 字段（记得 commit + push）")


def spl_meta_block(assets: list[dict]) -> str:
    """发布说明里的结构化元数据；客户端 parse_release() 靠它拿体积与 sha256。

    只写主资产（列表第一个，正常是 7z 完整包），避免多资产时校验值串位。
    """
    if not assets:
        return ""
    main = assets[0]
    return ("\n\n<!-- SPL_META\n"
            f"package: {main['name']}\n"
            f"size: {main['size']}\n"
            f"sha256: {main['sha256']}\n"
            "-->")


def ensure_release(session: requests.Session, tag: str, version: str,
                   notes: str, assets: list[dict]) -> dict:
    description = notes.rstrip() + spl_meta_block(assets)
    body = {"tag_name": tag, "name": f"v{version}", "description": description}
    if find_release(session, tag):
        print(f"Release {tag} 已存在，更新说明")
        return api(session, "PUT", f"/releases/{tag}", json=body)
    print(f"已创建 Release {tag}")
    return api(session, "POST", "/releases", json=body)


def link_assets(session: requests.Session, tag: str, assets: list[dict]) -> None:
    """把下载直链挂成 Release asset link；同名旧链接先删，避免重复。"""
    release = find_release(session, tag) or {}
    existing = (release.get("assets") or {}).get("links") or []
    for asset in assets:
        for old in existing:
            if old.get("name") == asset["name"]:
                api(session, "DELETE",
                    f"/releases/{tag}/assets/links/{old.get('id')}")
                print(f"已移除同名旧链接：{asset['name']}")
        api(session, "POST", f"/releases/{tag}/assets/links",
            json={"name": asset["name"], "url": asset["url"],
                  "link_type": "package"})
        print(f"已挂资产链接：{asset['name']}")


def write_version_json(version: str, tag: str, exe_asset: dict | None,
                       pkg_asset: dict | None, notes: str) -> Path:
    payload = {
        "version": version,
        "tag": tag,
        "title": f"v{version}",
        "date": time.strftime("%Y-%m-%d"),
        "notes": notes.strip()[:1500],
        "release": f"{REPO_URL}/-/releases/{tag}",
    }
    if exe_asset:                      # 旧客户端只读这几个字段
        payload.update({
            "asset_name": exe_asset["name"],
            "asset": exe_asset["url"],
            "size": exe_asset["size"],
            "sha256": exe_asset["sha256"],
        })
    if pkg_asset:                      # 新客户端优先用完整包
        payload.update({
            "package_name": pkg_asset["name"],
            "package": pkg_asset["url"],
            "package_size": pkg_asset["size"],
            "package_sha256": pkg_asset["sha256"],
        })
    # 顶层已经是完整包，之前为仅配置包留下的 full 兜底也就没必要了
    payload.pop("full", None)
    VERSION_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    print(f"已写入 {VERSION_FILE.relative_to(ROOT)}")
    return VERSION_FILE


def main() -> None:
    parser = argparse.ArgumentParser(description="发布 SteamPatchLibrary Release（GitLab）")
    parser.add_argument("--version", default="", help="默认取 version.env")
    parser.add_argument("--asset", default="", help="裸 exe 路径（默认 dist/SteamPatchLibrary.exe）")
    parser.add_argument("--package", default="",
                        help="完整包（7z）路径；不填且 dist 里有当前版本的 7z 就用它")
    parser.add_argument("--with-exe", action="store_true",
                        help="完整包之外再挂一份裸 exe（v1.1.1 起默认不发）")
    parser.add_argument("--notes", default="", help="更新说明文件路径；不填用默认模板")
    parser.add_argument("--token", default="", help="GitLab PAT；也可设 GITLAB_TOKEN")
    parser.add_argument("--proxy", default="", help="如 http://127.0.0.1:61080")
    parser.add_argument("--delete", default="", help="删除指定 tag 的 Release 后退出")
    parser.add_argument("--no-version-json", action="store_true")
    parser.add_argument("--with-linux", action="store_true",
                        help="一并发布 dist 里当前版本的 AppImage / tar.gz")
    parser.add_argument("--attach", default="",
                        help="增量模式：给已有 Release 追加资产（填 tag，如 v1.1.7）")
    parser.add_argument("--extra", nargs="*", default=[],
                        help="--attach 时指定要追加的资产路径")
    args = parser.parse_args()

    session = make_session(gitlab_token(args.token), args.proxy or None)

    if args.delete:
        delete_release(session, args.delete)
        return

    version = (args.version or source_version()).lstrip("vV")
    tag = f"v{version}"

    if args.attach:
        attach_tag = args.attach
        attach_version = (args.version or attach_tag.lstrip("vV")).lstrip("vV")
        paths: list[Path] = [Path(x) for x in args.extra]
        if args.with_linux:
            paths += linux_artifacts(attach_version)
        paths = list(dict.fromkeys(paths))
        for p in paths:
            if not p.is_file():
                raise SystemExit(f"找不到资产：{p}")
        if not paths:
            raise SystemExit("--attach 需要 --extra 或 --with-linux 指定要追加的资产")
        attach_release(session, attach_tag, attach_version, paths, args.notes)
        print(f"发布页：{REPO_URL}/-/releases/{attach_tag}")
        return

    default_exe, default_pkg = default_artifacts()
    package_arg = args.package or (str(default_pkg) if default_pkg.is_file() else "")
    include_exe = args.with_exe or not package_arg
    asset_path = Path(args.asset) if args.asset else default_exe
    asset_path = asset_path if include_exe else None
    package_path = Path(package_arg) if package_arg else None
    for label, path in (("裸 exe", asset_path), ("完整包", package_path)):
        if path is not None and not path.exists():
            raise SystemExit(f"找不到{label}：{path}")
    if asset_path is None and package_path is None:
        raise SystemExit("至少要有一个要上传的资产")

    if args.notes:
        notes = Path(args.notes).read_text(encoding="utf-8")
    else:
        notes = (
            f"### SteamPatchLibrary v{version}\n\n"
            "- 启动时检查 Release 频道，发现新版本会弹窗提示\n"
            "- 确认后自动下载、校验（体积 + SHA256）、替换并重启\n"
            "- 可在设置里关闭自动检查，或点「检查更新」手动触发\n"
        )

    # 完整包排在前面：spl_meta_block 只取第一个资产写校验值
    paths = [p for p in (package_path, asset_path) if p is not None]
    exe_index = paths.index(asset_path) if asset_path is not None else None
    if args.with_linux:
        linux = linux_artifacts(version)
        if linux:
            print(f"同时发布 {len(linux)} 个 SteamOS 产物："
                  + ", ".join(p.name for p in linux))
            paths += linux
        else:
            print("dist 里没有当前版本的 Linux 产物，跳过 --with-linux")
    assets = [upload_package(session, version, p) for p in paths]

    ensure_tag(session, tag)
    ensure_release(session, tag, version, notes, assets)
    link_assets(session, tag, assets)

    pkg_asset = assets[0] if package_path else None
    exe_asset = assets[exe_index] if exe_index is not None else None
    for p in paths:
        print(f"本地 {p.name} sha256 = {sha256_of(p)}")

    if not args.no_version_json:
        write_version_json(version, tag, exe_asset, pkg_asset, notes)
        print("记得提交 version.json：git add version.json && git commit && git push gitlab main")

    print(f"发布页：{REPO_URL}/-/releases/{tag}")


if __name__ == "__main__":
    sys.exit(main())
