"""配置库同步：从 GitHub 仓库补齐本地缺失的 config/<APPID>.json。

只「补缺」，不动已有文件 —— 本地的配置可能被用户改过、指向自己的网盘，
覆盖会直接毁掉使用者的改动，所以永远只写本地不存在的 APPID。

三类网络端点，按顺序回退，任何一类能用即可完成同步：

索引（远端有哪些配置）
  1. GitHub Git Tree API：一次请求拿到全量清单，附带每个文件的 blob sha；
  2. jsDelivr 的 flat 文件列表：不占 GitHub 的 60 次/小时匿名配额，
     在 API 被限流时的兜底。

下载（拿单个文件内容）
  1. raw.githubusercontent.com（最快，不计配额）；
  2. cdn.jsdelivr.net（国内通常可直连）；
  3. Git Blob API（base64，两次尝试都失败时才用，占配额）。

每个下载到的文件都要过 JSON 校验（能解析、appid 与文件名一致、patches 是列表），
不合格的直接丢弃，避免把 404 页面或半截内容写进配置目录。
"""
from __future__ import annotations

import base64
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

OWNER = "wknet1988"
REPO = "SteamPatchLibrary"
BRANCH = "main"
CONFIG_DIR = "config"

REPO_URL = f"https://github.com/{OWNER}/{REPO}"

_API_TREE = f"https://api.github.com/repos/{OWNER}/{REPO}/git/trees/{BRANCH}?recursive=1"
_API_BLOB = f"https://api.github.com/repos/{OWNER}/{REPO}/git/blobs/{{sha}}"
_RAW_BASE = f"https://raw.githubusercontent.com/{OWNER}/{REPO}/{BRANCH}/{CONFIG_DIR}"
_CDN_LIST = f"https://data.jsdelivr.com/v1/packages/gh/{OWNER}/{REPO}@{BRANCH}?structure=flat"
_CDN_BASE = f"https://cdn.jsdelivr.net/gh/{OWNER}/{REPO}@{BRANCH}/{CONFIG_DIR}"

USER_AGENT = f"SteamPatchLibrary/1.0 (+{REPO_URL})"
TIMEOUT = (8, 25)          # (连接, 读取) 秒
MAX_WORKERS = 8
MAX_BYTES = 4 * 1024 * 1024  # 单份配置不可能超过这个体积，超了当异常

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int], None]
CancelFn = Callable[[], bool]


class SyncError(Exception):
    """索引阶段彻底失败（两个来源都拿不到清单）。"""


@dataclass
class SyncResult:
    ok: bool = True
    message: str = ""
    fetched: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    remote_total: int = 0
    local_total: int = 0
    index_source: str = ""
    cancelled: bool = False


# ------------------------------------------------------------------ 纯函数
def appid_from_path(path: str) -> str:
    """config/1234560.json -> 1234560；不是配置目录下的直接子文件则返回空串。"""
    text = str(path or "").replace("\\", "/").lstrip("/")
    parts = text.split("/")
    if len(parts) != 2 or parts[0] != CONFIG_DIR:
        return ""
    name = parts[1]
    if not name.lower().endswith(".json"):
        return ""
    stem = name[: -len(".json")]
    return stem if stem.isdigit() else ""


def parse_tree_index(payload: dict) -> dict[str, str]:
    """解析 Git Tree API 的返回，得到 {appid: blob sha}。"""
    out: dict[str, str] = {}
    for item in payload.get("tree") or []:
        if not isinstance(item, dict) or item.get("type") != "blob":
            continue
        appid = appid_from_path(item.get("path", ""))
        if appid:
            out[appid] = str(item.get("sha") or "")
    return out


def parse_cdn_index(payload: dict) -> dict[str, str]:
    """解析 jsDelivr flat 列表，得到 {appid: 版本 hash}（hash 仅作参考）。"""
    out: dict[str, str] = {}
    for item in payload.get("files") or []:
        if not isinstance(item, dict):
            continue
        appid = appid_from_path(item.get("name", ""))
        if appid:
            out[appid] = str(item.get("hash") or "")
    return out


def validate_config(raw: bytes, appid: str) -> str:
    """校验一份配置内容；通过返回空串，不通过返回原因。"""
    if not raw:
        return "内容为空"
    if len(raw) > MAX_BYTES:
        return "文件异常大"
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        return f"不是合法 JSON（{exc}）"
    if not isinstance(data, dict):
        return "根节点不是对象"
    patches = data.get("patches")
    if not isinstance(patches, list):
        return "缺少 patches 列表"
    if str(data.get("appid", "")).strip() not in ("", appid):
        return f"appid 不匹配（{data.get('appid')}）"
    if not str(data.get("name", "")).strip():
        return "缺少游戏名"
    return ""


# ------------------------------------------------------------------ 网络
def make_session(proxies: dict | None = None) -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    if proxies:
        session.proxies.update(proxies)
    return session


def fetch_remote_index(
    session: requests.Session, log: LogFn | None = None
) -> tuple[dict[str, str], str]:
    """拿到远端配置清单，返回 ({appid: sha}, 来源说明)。两个源都失败则抛 SyncError。"""
    say = log or (lambda _m: None)
    problems: list[str] = []

    try:
        resp = session.get(
            _API_TREE, timeout=TIMEOUT,
            headers={"Accept": "application/vnd.github+json"},
        )
        if resp.status_code in (403, 429):
            raise SyncError(f"GitHub API 限流（HTTP {resp.status_code}）")
        resp.raise_for_status()
        index = parse_tree_index(resp.json())
        if index:
            return index, "GitHub API"
        problems.append("GitHub API 返回空清单")
    except Exception as exc:  # noqa: BLE001 - 换下一个来源
        problems.append(f"GitHub API：{exc}")

    say(f"[配置同步] GitHub API 不可用（{problems[-1]}），改用 jsDelivr 清单 …")
    try:
        resp = session.get(_CDN_LIST, timeout=TIMEOUT)
        resp.raise_for_status()
        index = parse_cdn_index(resp.json())
        if index:
            return index, "jsDelivr"
        problems.append("jsDelivr 返回空清单")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"jsDelivr：{exc}")

    raise SyncError("；".join(problems))


def _try_raw(session: requests.Session, appid: str) -> bytes:
    resp = session.get(f"{_RAW_BASE}/{appid}.json", timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.content


def _try_cdn(session: requests.Session, appid: str) -> bytes:
    resp = session.get(f"{_CDN_BASE}/{appid}.json", timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.content


def _try_blob(session: requests.Session, sha: str) -> bytes:
    if not sha:
        raise SyncError("没有 blob sha")
    resp = session.get(_API_BLOB.format(sha=sha), timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if str(data.get("encoding", "")).lower() != "base64":
        raise SyncError("blob 编码不是 base64")
    return base64.b64decode(data.get("content", ""), validate=False)


def download_config(
    appid: str, sha: str = "", proxies: dict | None = None,
    session: requests.Session | None = None,
) -> bytes:
    """按 raw → jsDelivr → blob 的顺序下载一份配置，全失败则抛异常。"""
    own = session is None
    ses = session or make_session(proxies)
    errors: list[str] = []
    try:
        for name, fn in (
            ("raw", lambda: _try_raw(ses, appid)),
            ("jsDelivr CDN", lambda: _try_cdn(ses, appid)),
            ("GitHub Blob", lambda: _try_blob(ses, sha)),
        ):
            try:
                raw = fn()
                if raw:
                    return raw
                errors.append(f"{name}: 空响应")
            except Exception as exc:  # noqa: BLE001 - 逐个来源重试
                errors.append(f"{name}: {exc}")
        raise SyncError("；".join(errors))
    finally:
        if own:
            ses.close()


def _write_atomic(path: Path, raw: bytes) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(raw)
    os.replace(tmp, path)


def local_appids(config_dir: Path) -> set[str]:
    """本地已有的 APPID 集合（`_` 开头的模板不算）。"""
    out: set[str] = set()
    for path in Path(config_dir).glob("*.json"):
        stem = path.stem
        if stem.startswith("_"):
            continue
        if stem.isdigit():
            out.add(stem)
    return out


# ------------------------------------------------------------------ 主流程
def sync_missing(
    config_dir: Path,
    proxies: dict | None = None,
    log: LogFn | None = None,
    progress: ProgressFn | None = None,
    cancel: CancelFn | None = None,
    max_workers: int = MAX_WORKERS,
) -> SyncResult:
    """把仓库里有、本地没有的配置下载下来。返回同步结果（不抛网络异常）。"""
    say = log or (lambda _m: None)
    report = progress or (lambda _d, _t: None)
    stopped = cancel or (lambda: False)

    config_dir = Path(config_dir)
    config_dir.mkdir(parents=True, exist_ok=True)
    result = SyncResult()

    session = make_session(proxies)
    try:
        try:
            remote, source = fetch_remote_index(session, say)
        except SyncError as exc:
            result.ok = False
            result.message = f"无法获取仓库配置清单：{exc}"
            return result

        result.index_source = source
        result.remote_total = len(remote)
        local = local_appids(config_dir)
        result.local_total = len(local)
        pending = [appid for appid in sorted(remote) if appid not in local]
        if not pending:
            result.message = (
                f"配置库已是最新：本地 {len(local)} 份，仓库 {len(remote)} 份。"
            )
            return result

        say(f"[配置同步] 仓库共 {len(remote)} 份配置，本地缺 {len(pending)} 份，开始下载 …")
        report(0, len(pending))

        done = 0
        with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
            futures = {
                pool.submit(download_config, appid, remote.get(appid, ""), proxies, None): appid
                for appid in pending
            }
            for future in as_completed(futures):
                appid = futures[future]
                if stopped():
                    result.cancelled = True
                try:
                    raw = future.result()
                except Exception as exc:  # noqa: BLE001 - 单份失败不影响整体
                    result.failed.append(appid)
                    say(f"[配置同步] {appid} 下载失败：{exc}")
                    raw = b""
                if raw and not result.cancelled:
                    reason = validate_config(raw, appid)
                    if reason:
                        result.failed.append(appid)
                        say(f"[配置同步] {appid} 内容异常，已跳过：{reason}")
                    else:
                        try:
                            _write_atomic(config_dir / f"{appid}.json", raw)
                            result.fetched.append(appid)
                        except OSError as exc:
                            result.failed.append(appid)
                            say(f"[配置同步] {appid} 写入失败：{exc}")
                done += 1
                report(done, len(pending))
                if result.cancelled:
                    break

        if result.cancelled:
            result.message = f"同步已取消，本次补充 {len(result.fetched)} 份配置。"
        elif result.fetched:
            result.message = f"已从仓库补充 {len(result.fetched)} 份配置"
            if result.failed:
                result.message += f"，另有 {len(result.failed)} 份下载失败"
            result.message += "。"
        elif result.failed:
            result.ok = False
            result.message = f"未能补充配置：{len(result.failed)} 份全部下载失败。"
        else:
            result.message = "配置库已是最新。"
        return result
    finally:
        session.close()
