"""配置库同步：从 GitLab 仓库补齐本地缺失的 config/<APPID>.json。

⚠️ 已永久停用（2026-11-15）：配置改为随安装包分发，仓库里只保留
``config/_template.json`` 模板，客户端不再调用本模块（settings.py 里
``config_sync_allowed`` 是恒 False 的网络硬闸）。模块与纯函数保留仅供
回归测试与历史数据兼容，不要在主窗口里重新接线。

只「补缺」，不动已有文件 —— 本地的配置可能被用户改过、指向自己的网盘，
覆盖会直接毁掉使用者的改动，所以永远只写本地不存在的 APPID。

两类网络端点，各自有主备两条路径（jsDelivr 不支持 GitLab，不再作为源）：

索引（远端有哪些配置）
  1. GitLab Repository Tree API，按 numeric project id 分页取 config/ 下全部文件；
  2. 同一个 API 改走 URL-encoded project path，绕开 id 路由或缓存异常。

下载（拿单个文件内容）
  1. GitLab raw（/-/raw/main/config/<APPID>.json）；
  2. GitLab Repository Files API（/repository/files/config%2F<APPID>.json/raw）。

每个下载到的文件都要过 JSON 校验（能解析、appid 与文件名一致、patches 是列表），
不合格的直接丢弃，避免把 404 页面或半截内容写进配置目录。
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

OWNER = "wknet1988"
REPO = "steampatchlibrary"
BRANCH = "main"
CONFIG_DIR = "config"

#: 数字 id 最稳：项目改名 / 换 namespace 也不会让客户端失效
PROJECT_ID = "88943995"
PROJECT_PATH = f"{OWNER}%2F{REPO}"

REPO_URL = f"https://gitlab.com/{OWNER}/{REPO}"
GL_API = "https://gitlab.com/api/v4"

_TREE_QUERY = f"path={CONFIG_DIR}&ref={BRANCH}&per_page=100"
_API_TREE = f"{GL_API}/projects/{PROJECT_ID}/repository/tree?{_TREE_QUERY}"
_API_TREE_ALT = f"{GL_API}/projects/{PROJECT_PATH}/repository/tree?{_TREE_QUERY}"
_RAW_BASE = f"{REPO_URL}/-/raw/{BRANCH}/{CONFIG_DIR}"
_API_RAW_BASE = f"{GL_API}/projects/{PROJECT_ID}/repository/files/{CONFIG_DIR}%2F"

USER_AGENT = f"SteamPatchLibrary/1.0 (+{REPO_URL})"
TIMEOUT = (8, 25)          # (连接, 读取) 秒
MAX_WORKERS = 8
MAX_INDEX_PAGES = 40       # 40 * 100 = 4000 份，远超当前库规模，防服务端异常导致死循环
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


def parse_tree_index(payload) -> dict[str, str]:
    """解析仓库文件清单，得到 {appid: blob sha}。

    同时吃两种格式：GitLab Tree API 的 ``[{"path","name","type","id"}…]``，
    以及旧 GitHub ``{"tree": [{"path","type","sha"}…]}``（迁移期的老数据/测试仍用得到）。
    """
    if isinstance(payload, dict):
        items = payload.get("tree") or []
    else:
        items = payload or []
    if not isinstance(items, list):
        items = []
    out: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict) or str(item.get("type") or "") != "blob":
            continue
        path = str(item.get("path") or "")
        appid = appid_from_path(path) or appid_from_path(
            f"{CONFIG_DIR}/{item.get('name', '')}")
        if appid:
            out[appid] = str(item.get("sha") or item.get("id") or "")
    return out


def parse_cdn_index(payload: dict) -> dict[str, str]:
    """兼容保留：解析旧 jsDelivr flat 列表，得到 {appid: 版本 hash}。

    jsDelivr 不支持 GitLab（``/gl/`` 会 404），现在不再请求这个源；
    函数留着是为了不让历史测试与第三方脚本突然失效。
    """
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
    """拿到远端配置清单，返回 ({appid: sha}, 来源说明)。两个源都失败则抛 SyncError。

    GitLab Tree API 每页最多 100 项，靠响应头 ``X-Next-Page`` 翻页；两条 URL
    只是 project id 与 project path 的区别，任何一条能通就能拿到全量清单。
    """
    say = log or (lambda _m: None)
    problems: list[str] = []

    for base_url, label in ((_API_TREE, "GitLab API"),
                            (_API_TREE_ALT, "GitLab API（路径）")):
        try:
            items: list[dict] = []
            for page in range(1, MAX_INDEX_PAGES + 1):
                resp = session.get(f"{base_url}&page={page}", timeout=TIMEOUT)
                if resp.status_code in (403, 429):
                    raise SyncError(f"GitLab API 限流（HTTP {resp.status_code}）")
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, dict):       # 兼容旧 GitHub 格式
                    data = data.get("tree") or []
                if not isinstance(data, list) or not data:
                    break
                items.extend(x for x in data if isinstance(x, dict))
                if not resp.headers.get("X-Next-Page"):
                    break
            index = parse_tree_index(items)
            if index:
                return index, label
            problems.append(f"{label} 返回空清单")
        except Exception as exc:  # noqa: BLE001 - 换下一个来源
            problems.append(f"{label}：{exc}")
        if label == "GitLab API":
            say(f"[配置同步] {label} 不可用（{problems[-1]}），换项目路径重试 …")

    raise SyncError("；".join(problems))


def _try_raw(session: requests.Session, appid: str) -> bytes:
    resp = session.get(f"{_RAW_BASE}/{appid}.json", timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.content


def _try_api_raw(session: requests.Session, appid: str) -> bytes:
    url = f"{_API_RAW_BASE}{appid}.json/raw?ref={BRANCH}"
    resp = session.get(url, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.content


def download_config(
    appid: str, sha: str = "", proxies: dict | None = None,
    session: requests.Session | None = None,
) -> bytes:
    """按 raw → Repository Files API 的顺序下载一份配置，全失败则抛异常。

    ``sha`` 保留在签名里以兼容旧调用方（GitLab 的 raw 端点不需要它）。
    """
    own = session is None
    ses = session or make_session(proxies)
    errors: list[str] = []
    try:
        for name, fn in (
            ("raw", lambda: _try_raw(ses, appid)),
            ("Repository Files API", lambda: _try_api_raw(ses, appid)),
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
