"""AppImage 数据目录播种：把包内只读的 config/assets 同步到可写目录。

为什么需要**按版本**同步
    AppImage 的 squashfs 挂载点只读，而共享主窗口要把 config/、cache/、
    downloads/、backups/、settings.json 都写在程序目录下，所以 AppRun 把数据目录
    指到 ``$XDG_DATA_HOME/SteamPatchLibrary``，首次启动从
    ``<APPDIR>/usr/share/steampatchlibrary`` 播种。

    早期实现是「目标目录非空就跳过」，于是**升级 AppImage 后配置库永远停在首次
    安装那一版**：新收录的游戏不出现、修过的链接也回不来（Windows 7z / tar.gz
    用户不受影响，他们直接用包内目录）。用户反馈「SteamOS 版只有 N 款」正是这个
    原因 —— N 是它们第一次装的时候的库规模。

现在的行为
    * ``root/.seed_version`` 等于当前版本 → 直接跳过（启动零成本）；
    * 版本变了 → 以包内文件为准补齐新增、覆盖内容有变的；
    * **绝不删除**包内没有的文件（用户自制 / 导入的配置留着）；
    * 覆盖前把旧文件拷到 ``backups/config-sync-<原版本>/``，手改过配置也能找回；
    * 任何 OSError 只记录不抛，播种失败不能挡住启动；有错误就不写版本标记，
      下次启动重试。

只依赖标准库，方便在 CI 的 Linux 上直接跑回归（``tools/seed_sync_test.py``）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

#: 记录「数据目录里的配置是哪个版本播种的」
SEED_MARKER = ".seed_version"

#: 需要从包里同步到数据目录的子目录
SEED_SUBDIRS = ("config", "assets")

#: 备份目录名（位于数据目录下）
BACKUP_DIR = "backups"


def log(message: str) -> None:
    """默认日志出口：写 stderr，AppImage 从终端启动时可见。"""
    print(f"[SteamPatchLibrary] {message}", flush=True)


def read_seeded_version(root: Path) -> str:
    """读数据目录里记录的播种版本；读不到返回空串。"""
    try:
        return (Path(root) / SEED_MARKER).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def _safe_is_dir(path: Path) -> bool:
    """``is_dir()`` 在 Python 3.11 遇到 EACCES 会抛异常，这里一律当「没有」。"""
    try:
        return path.is_dir()
    except OSError:
        return False


def _safe_mtime_size(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    # 用纳秒级 mtime：同一秒内连改两次（CI/测试里很常见）也能区分开
    return info.st_mtime_ns, info.st_size


def _same_file(source: Path, target: Path) -> bool:
    """包内文件与数据目录里那份是否等价（体积一致且不比源文件旧）。

    拷贝用 ``copy2`` 保留 mtime，所以同步过一次的配对天然命中；用户改过的文件
    mtime 会更新，但体积多半也变，仍会被覆盖 —— 官方配置始终以包内为准。
    """
    src = _safe_mtime_size(source)
    dst = _safe_mtime_size(target)
    if src is None or dst is None:
        return False
    src_mtime, src_size = src
    dst_mtime, dst_size = dst
    return dst_size == src_size and dst_mtime >= src_mtime


def iter_files(base: Path):
    """遍历目录下所有文件，产出 (绝对路径, 相对路径)。"""
    try:
        items = sorted(base.rglob("*"))
    except OSError:
        return
    for path in items:
        try:
            is_file = path.is_file()
        except OSError:
            continue
        if is_file:
            yield path, path.relative_to(base)


def _write_atomic(path: Path, text: str) -> bool:
    """原子写小文本文件；失败返回 False，绝不抛。"""
    tmp = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".seed-", suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
        return True
    except OSError:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False


def _copy_atomic(source: Path, target: Path) -> None:
    """先写临时文件再改名，避免主窗口读到写了一半的 JSON。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.seedtmp"
    try:
        shutil.copy2(source, tmp)
        os.replace(tmp, target)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _backup(target: Path, backup_root: Path, name: str, rel: Path) -> bool:
    """覆盖前留一份旧文件：backups/config-sync-<原版本>/config/<appid>.json。"""
    try:
        dest = backup_root / name / rel
        if not _safe_is_dir(dest.parent):
            dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, dest)
        return True
    except OSError:
        return False


def _has_any_config(root: Path) -> bool:
    """数据目录里至少有一份配置就算「已播种过」；空目录要重新播种。"""
    try:
        for _ in (Path(root) / "config").iterdir():
            return True
    except OSError:
        return False
    return False


#: 仅配置包应用后留下的版本记录（与 ``src/updater.py`` 的 CONFIG_VERSION_MARKER 一致）
CONFIG_VERSION_FILE = ("cache", "config_version.json")


def read_config_version(root: Path) -> str:
    """读「数据目录里已经应用过哪个仅配置包版本」；读不到返回空串。"""
    path = Path(root).joinpath(*CONFIG_VERSION_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return ""
    return str(data.get("version") or "").strip() if isinstance(data, dict) else ""


def _split_version(text: str) -> tuple[tuple[int, ...], int]:
    """``1.2.0_fix3`` -> ``((1, 2, 0), 3)``；解析不出来返回 ``((), 0)``。"""
    raw = str(text or "").strip().lstrip("vV")
    if not raw:
        return ((), 0)
    fix = re.search(r"[-_]fix\s*(\d+)", raw, re.I)
    base = re.findall(r"\d+", re.split(r"[-+_]", raw, maxsplit=1)[0])
    return (tuple(int(x) for x in base[:4]), int(fix.group(1)) if fix else 0)


def _config_ahead(applied: str, bundle_version: str) -> bool:
    """已应用的配置包版本是否比安装包自带的版本新（含同版本更高 fix）。"""
    applied_base, applied_fix = _split_version(applied)
    bundle_base, bundle_fix = _split_version(bundle_version)
    if not applied_base or not bundle_base:
        return False
    width = max(len(applied_base), len(bundle_base))
    left = applied_base + (0,) * (width - len(applied_base))
    right = bundle_base + (0,) * (width - len(bundle_base))
    if left != right:
        return left > right
    return applied_fix > bundle_fix


def sync_seed(root: Path, bundle: Path, version: str = "", *, logger=None) -> dict:
    """把 ``bundle`` 里的 config/assets 同步进 ``root``。

    ``version`` 是当前运行的版本号；与 ``root/.seed_version`` 相同则整段跳过。
    返回统计字典：``skipped`` / ``copied`` / ``updated`` / ``backed_up`` /
    ``stale`` / ``errors`` / ``from_version`` / ``version``。

    若数据目录里已经应用过比安装包更新的「仅配置包」（``cache/config_version.json``，
    形如 ``1.2.0_fix2``），就不拿包里那份旧配置去覆盖 —— 只在缺文件时补齐，
    免得升级 AppImage 反而把配置库降回旧版。
    """
    root = Path(root)
    bundle = Path(bundle)
    emit = logger or log
    from_version = read_seeded_version(root)
    stats = {
        "version": version,
        "from_version": from_version,
        "skipped": False,
        "copied": 0,
        "updated": 0,
        "backed_up": 0,
        "stale": 0,
        "errors": [],
    }

    # 同版本不重复同步；版本号取不到（源码运行 / 包内缺 version.env）时每次都核一遍。
    # 另加一条兜底：数据目录被清空时即使版本相同也要重新播种。
    if version and from_version == version and _has_any_config(root):
        stats["skipped"] = True
        return stats

    # 已经就地应用过更新的仅配置包：包里的配置是旧的，别覆盖回去
    hold_config = _config_ahead(read_config_version(root), version)
    if hold_config:
        emit(f"数据目录里的配置来自 v{read_config_version(root)}（比安装包 v{version} 新），"
             "只补齐缺失文件，不覆盖已有配置")

    backup_root = root / BACKUP_DIR / f"config-sync-{from_version or 'unknown'}"
    for name in SEED_SUBDIRS:
        source_base = bundle / name
        if not _safe_is_dir(source_base):
            continue
        for source, rel in iter_files(source_base):
            target = root / name / rel
            if _same_file(source, target):
                continue
            existed = _safe_mtime_size(target) is not None
            if existed and name == "config" and hold_config:
                stats["stale"] += 1
                continue
            if existed and name == "config" and _backup(target, backup_root, name, rel):
                stats["backed_up"] += 1
            try:
                _copy_atomic(source, target)
            except OSError as exc:
                stats["errors"].append(f"{name}/{rel}: {exc}")
                continue
            stats["updated" if existed else "copied"] += 1

    # 有文件没同步成功就不写标记，下次启动继续补
    if not stats["errors"]:
        _write_atomic(root / SEED_MARKER, f"{version or 'unknown'}\n")

    if stats["copied"] or stats["updated"]:
        emit(f"配置同步到 v{version or '?'}：新增 {stats['copied']} 份、"
             f"更新 {stats['updated']} 份（原 {from_version or '未知'}）")
    if stats["errors"]:
        emit(f"配置同步有 {len(stats['errors'])} 个文件失败，下次启动重试："
             f"{stats['errors'][0]}")
    return stats
