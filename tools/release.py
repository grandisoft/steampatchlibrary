"""发布 Release：上传 dist/SteamPatchLibrary.exe，并刷新仓库里的 version.json。

维护者脚本（不参与打包）。用法：

    python tools/release.py                  # 按 src/__init__.py 的版本发布
    python tools/release.py --notes 更新说明.txt
    python tools/release.py --delete v1.2.0  # 删掉某个标签的 Release（清理测试版）

令牌取自 Windows 凭据管理器（git credential fill），不落盘。
需要走代理时加 --proxy http://127.0.0.1:61080。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OWNER, REPO = "wknet1988", "SteamPatchLibrary"
API = "https://api.github.com"
DEFAULT_ASSET = ROOT / "dist" / "SteamPatchLibrary.exe"
VERSION_FILE = ROOT / "version.json"


def source_version() -> str:
    text = (ROOT / "src" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("读不到 src/__init__.py 里的 __version__")
    return match.group(1)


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


def write_version_json(version: str, release: dict, asset: dict, notes: str) -> Path:
    payload = {
        "version": version,
        "tag": f"v{version}",
        "title": release.get("name") or f"v{version}",
        "date": (release.get("published_at") or "")[:10],
        "notes": notes.strip()[:1500],
        "release": release.get("html_url"),
        "asset_name": asset.get("name"),
        "asset": asset.get("browser_download_url"),
        "size": asset.get("size"),
        "sha256": (asset.get("digest") or "").split(":", 1)[-1],
    }
    VERSION_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    print(f"已写入 {VERSION_FILE.relative_to(ROOT)}")
    return VERSION_FILE


def main() -> None:
    parser = argparse.ArgumentParser(description="发布 SteamPatchLibrary Release")
    parser.add_argument("--version", default="", help="默认取 src/__init__.py")
    parser.add_argument("--asset", default=str(DEFAULT_ASSET))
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
    asset_path = Path(args.asset)
    if not asset_path.exists():
        raise SystemExit(f"找不到安装包：{asset_path}")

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

    asset = upload_asset(session, release, asset_path)
    print(f"本地 sha256 = {sha256_of(asset_path)}")

    if not args.no_version_json:
        write_version_json(version, release, asset, notes)
        print("记得提交 version.json：git add version.json && git commit -m \"发布 v%s\" && git push" % version)

    print(f"发布页：{release.get('html_url')}")


if __name__ == "__main__":
    sys.exit(main())
