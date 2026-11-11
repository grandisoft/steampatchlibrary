"""发布 Release：上传安装包，并刷新仓库里的 version.json。

默认只发完整包，产物名带平台与版本（Windows 主程序 exe 例外，固定名）：

  - `SteamPatchLibrary-windows-x64-v<版本>.7z` —— 主程序 + 全部配置，7z 极限压缩。

裸 exe（`SteamPatchLibrary.exe`，按约定不带平台与版本号）只在 `--with-exe` 时额外挂一份
（给只认 .exe 的老客户端救急，v1.1.1 起不再发）。客户端优先下 7z 完整包
（`parse_release` 挑 .7z，`version.json` 里读 `package`），没有 .7z 才退回 `asset`。

维护者脚本（不参与打包）。用法：

    python tools/release.py                                    # 自动用 dist 里当前版本的 7z
    python tools/release.py --package dist/xxx.7z              # 指定完整包
    python tools/release.py --package ... --with-exe           # 完整包 + 裸 exe 一起发
    python tools/release.py --asset dist/SteamPatchLibrary.exe    # 只发裸 exe
    python tools/release.py --package ... --notes 更新说明.txt --proxy http://127.0.0.1:61080
    python tools/release.py --delete v1.2.0                    # 删掉某个标签的 Release

令牌取自 Windows 凭据管理器（git credential fill），不落盘。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
OWNER, REPO = "wknet1988", "SteamPatchLibrary"
API = "https://api.github.com"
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


def github_token() -> str:
    out = subprocess.run(
        ["git", "credential", "fill"], cwd=ROOT, capture_output=True, text=True,
        input="protocol=https\nhost=github.com\n\n", check=False,
    )
    for line in out.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("没有找到 GitHub 凭据（git credential fill 无 password）")


def make_session(token: str, proxy: str | None) -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": f"{REPO}-release-tool",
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


def find_release(session, tag: str):
    resp = session.get(f"{API}/repos/{OWNER}/{REPO}/releases/tags/{tag}", timeout=60)
    return resp.json() if resp.status_code == 200 else None


def delete_release(session, tag: str) -> None:
    release = find_release(session, tag)
    if not release:
        print(f"没有 {tag} 这个 Release")
        return
    api(session, "DELETE", f"/repos/{OWNER}/{REPO}/releases/{release['id']}")
    print(f"已删除 Release {tag}")
    # 顺手删标签，避免下次重建时冲突
    resp = session.delete(f"{API}/repos/{OWNER}/{REPO}/git/refs/tags/{tag}", timeout=60)
    print("标签删除：", resp.status_code)


def upload_asset(session, release: dict, asset: Path) -> dict:
    for old in release.get("assets") or []:
        if old.get("name") == asset.name:
            api(session, "DELETE",
                f"/repos/{OWNER}/{REPO}/releases/assets/{old['id']}")
            print("已移除同名旧资产")
    upload_url = release["upload_url"].split("{", 1)[0]
    with open(asset, "rb") as handle:
        resp = session.post(
            upload_url, params={"name": asset.name}, data=handle,
            headers={"Content-Type": "application/octet-stream", "Content-Length": str(asset.stat().st_size)},
            timeout=1800,
        )
    if resp.status_code >= 300:
        raise SystemExit(f"上传资产失败：{resp.status_code}\n{resp.text[:800]}")
    data = resp.json()
    print(f"已上传 {asset.name}（{asset.stat().st_size / 1048576:.1f} MB），digest={data.get('digest')}")
    return data


def write_version_json(version: str, release: dict, exe_asset: dict | None,
                       pkg_asset: dict | None, notes: str) -> Path:
    def digest(asset: dict) -> str:
        return (asset.get("digest") or "").split(":", 1)[-1]

    payload = {
        "version": version,
        "tag": f"v{version}",
        "title": release.get("name") or f"v{version}",
        "date": (release.get("published_at") or "")[:10],
        "notes": notes.strip()[:1500],
        "release": release.get("html_url"),
    }
    if exe_asset:                      # 旧客户端只读这几个字段
        payload.update({
            "asset_name": exe_asset.get("name"),
            "asset": exe_asset.get("browser_download_url"),
            "size": exe_asset.get("size"),
            "sha256": digest(exe_asset),
        })
    if pkg_asset:                      # 新客户端优先用完整包
        payload.update({
            "package_name": pkg_asset.get("name"),
            "package": pkg_asset.get("browser_download_url"),
            "package_size": pkg_asset.get("size"),
            "package_sha256": digest(pkg_asset),
        })
    VERSION_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    print(f"已写入 {VERSION_FILE.relative_to(ROOT)}")
    return VERSION_FILE


def main() -> None:
    parser = argparse.ArgumentParser(description="发布 SteamPatchLibrary Release")
    parser.add_argument("--version", default="", help="默认取 version.env")
    parser.add_argument("--asset", default="", help="裸 exe 路径（默认 dist/SteamPatchLibrary.exe）")
    parser.add_argument("--package", default="",
                        help="完整包（7z）路径；不填且 dist 里有当前版本的 7z 就用它")
    parser.add_argument("--with-exe", action="store_true",
                        help="完整包之外再挂一份裸 exe（v1.1.1 起默认不发）")
    parser.add_argument("--notes", default="", help="更新说明文件路径；不填用默认模板")
    parser.add_argument("--proxy", default="", help="如 http://127.0.0.1:61080")
    parser.add_argument("--delete", default="", help="删除指定 tag 的 Release 后退出")
    parser.add_argument("--no-version-json", action="store_true")
    args = parser.parse_args()

    session = make_session(github_token(), args.proxy or None)

    if args.delete:
        delete_release(session, args.delete)
        return

    version = (args.version or source_version()).lstrip("vV")
    tag = f"v{version}"
    default_exe, default_pkg = default_artifacts()
    # 不给 --package 时：dist 里有当前版本的 7z 就用它，否则退回只发裸 exe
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

    body = {
        "tag_name": tag,
        "name": f"v{version}",
        "body": notes,
        "draft": False,
        "prerelease": False,
    }
    release = find_release(session, tag)
    if release:
        print(f"Release {tag} 已存在，更新说明并重传资产")
        release = api(session, "PATCH", f"/repos/{OWNER}/{REPO}/releases/{release['id']}",
                      json=body)
    else:
        release = api(session, "POST", f"/repos/{OWNER}/{REPO}/releases", json=body)
        print(f"已创建 Release {tag}")

    pkg_asset = upload_asset(session, release, package_path) if package_path else None
    exe_asset = upload_asset(session, release, asset_path) if asset_path else None
    if asset_path:
        print(f"本地 exe sha256 = {sha256_of(asset_path)}")
    if package_path:
        print(f"本地 7z sha256 = {sha256_of(package_path)}")

    if not args.no_version_json:
        write_version_json(version, release, exe_asset, pkg_asset, notes)
        print("记得提交 version.json：git add version.json && git commit -m \"发布 v%s\" && git push" % version)

    print(f"发布页：{release.get('html_url')}")


if __name__ == "__main__":
    sys.exit(main())
