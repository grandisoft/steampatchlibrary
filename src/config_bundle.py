"""配置包：把本机 config/<APPID>.json 导出成一个压缩包，或从压缩包导入配置。

设计目标（配置已改为随安装包分发，不再从仓库同步，这个功能是**本机/离线**的
备份与分享通道）：

* 导出：ZIP，根目录放 manifest.json，配置放在 config/<APPID>.json，内容与本机
  config/ 字节级一致（不做字段重写），模板（下划线开头）不会被导出。
* 导入：支持 ZIP / 7z / RAR / tar(.gz/.bz2/.xz) / 单份 JSON。压缩包内 JSON 可以
  直接平铺，也可以放在 config/ 或任意层子目录里；只认「纯数字文件名」的配置，
  其余文件（manifest、说明、__MACOSX 等）一律忽略。
* 去重粒度是**补丁**而不是配置文件：
  - 本地没有这个 APPID → 整份写入；
  - 本地已有 → 保留本地的游戏级字段与已有补丁，只把不重复的补丁追加进 patches；
  - 判定重复用补丁 id、下载地址（url + 备用地址）、名称+分类 三组指纹，任一组
    命中即视为「已有的补丁」并跳过。包内自己也按同一规则去重。
* 改动前会把被覆盖/合并的原文件备份到 config/_import_backup/<时间戳>/；
  写入走临时文件 + os.replace，避免中途失败留下半截 JSON。
* 安全性：ZIP / tar 逐条读到内存、绝不按归档内路径落盘（无 zip slip），
  并限制单文件 / 总大小 / 条目数；7z / RAR 走外部 7-Zip 的 `e`（平铺、不带路径）
  解压到临时目录，只提取 *.json。
* ``import_entries()`` 是「一批 (appid, JSON 字节) → config/」的公共写入口，
  配置包与分享字符串（见 ``config_share.py``）共用它，保证同一 APPID 的并集行为一致。

本模块不依赖 Qt，Windows 与 SteamOS 共用，也方便离线回归测试直接调用。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable
from urllib.parse import urlsplit

from . import sevenzip
from .models import GameConfig
from .proc import silent_kwargs

BUNDLE_FORMAT = "steampatchlibrary-config-bundle"
FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"

# 支持的导入格式（单份 JSON 也顺手支持，方便别人只分享一个游戏的配置）
ZIP_SUFFIXES = (".zip",)
TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")
SEVENZIP_SUFFIXES = (".7z", ".rar")
JSON_SUFFIXES = (".json",)
SUPPORTED_SUFFIXES = ZIP_SUFFIXES + SEVENZIP_SUFFIXES + TAR_SUFFIXES + JSON_SUFFIXES

# 体积/数量上限：一份配置通常只有几 KB，留足余量又能挡住压缩炸弹
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_ENTRIES = 20_000

_CONFIG_NAME_RE = re.compile(r"^(\d+)\.json$", re.IGNORECASE)


class BundleError(Exception):
    """配置包无法读取 / 无法写出（用户可见的明确原因）。"""


@dataclass
class ExportResult:
    path: Path
    games: int = 0
    patches: int = 0
    size: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class ImportResult:
    added_games: int = 0           # 新写入的 APPID 配置数
    merged_games: int = 0          # 追加了新补丁的已有 APPID 数
    added_patches: int = 0         # 实际写入的补丁条目数
    skipped_patches: int = 0       # 因「已有」被跳过的补丁条目数
    invalid_files: int = 0         # 包内无法解析 / 校验不通过的文件数
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    backup_dir: Path | None = None
    written_files: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.written_files)

    def summary(self) -> str:
        """给弹窗用的一行结果说明。"""
        if not self.changed:
            return "没有新增内容：配置包里的补丁本机都已存在。"
        parts = [
            f"新增 {self.added_games} 款游戏配置",
            f"为 {self.merged_games} 款已有游戏追加补丁",
            f"共写入 {self.added_patches} 个补丁",
            f"跳过 {self.skipped_patches} 个已有补丁",
        ]
        text = "，".join(parts) + "。"
        if self.invalid_files:
            text += f" 另有 {self.invalid_files} 个文件无法识别，已跳过。"
        if self.backup_dir:
            text += f"\n被修改的原配置已备份到：{self.backup_dir}"
        return text


# --------------------------------------------------------------------- 工具

def _suffix_of(path: Path) -> str:
    name = path.name.lower()
    for suffix in TAR_SUFFIXES:
        if name.endswith(suffix):
            return suffix
    return path.suffix.lower()


def is_supported(path: Path) -> bool:
    return _suffix_of(Path(path)) in SUPPORTED_SUFFIXES


def _config_name(name: str) -> str:
    """归档内条目名 → APPID；不是合法配置文件名返回空串。"""
    base = Path(name.replace("\\", "/")).name
    match = _CONFIG_NAME_RE.match(base)
    return match.group(1) if match else ""


def _check_size(size: int, total: int, count: int) -> None:
    if size > MAX_FILE_BYTES:
        raise BundleError(f"配置包里有超过 {MAX_FILE_BYTES // 1024 // 1024} MB 的单个文件，已拒绝导入。")
    if total + size > MAX_TOTAL_BYTES:
        raise BundleError("配置包解压后体积过大，已拒绝导入。")
    if count >= MAX_ENTRIES:
        raise BundleError("配置包内文件数量过多，已拒绝导入。")


def _read_zip(path: Path) -> list[tuple[str, bytes]]:
    out: list[tuple[str, bytes]] = []
    total = 0
    try:
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                appid = _config_name(info.filename)
                if not appid:
                    continue
                _check_size(info.file_size, total, len(out))
                data = zf.read(info)
                total += len(data)
                out.append((appid, data))
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise BundleError(f"ZIP 配置包无法读取：{exc}") from exc
    return out


def _read_tar(path: Path) -> list[tuple[str, bytes]]:
    out: list[tuple[str, bytes]] = []
    total = 0
    try:
        with tarfile.open(path, "r:*") as tf:
            for member in tf:
                if not member.isfile():
                    continue
                appid = _config_name(member.name)
                if not appid:
                    continue
                _check_size(member.size, total, len(out))
                fh = tf.extractfile(member)
                if fh is None:
                    continue
                data = fh.read(MAX_FILE_BYTES + 1)
                total += len(data)
                out.append((appid, data))
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise BundleError(f"tar 配置包无法读取：{exc}") from exc
    return out


def _read_with_7zip(path: Path) -> list[tuple[str, bytes]]:
    """7z / RAR：用外部 7-Zip 把 *.json 平铺解到临时目录再读，不留路径、不落盘到 config/。"""
    # 走模块属性而不是 from-import：SteamOS 的 platform_shim 会在启动期替换
    # sevenzip.find_7zip（Linux 静态版 7zzs），这样导入 7z/RAR 配置包也能吃到替换。
    exe = sevenzip.find_7zip()
    if exe is None:
        raise BundleError(
            "读取 7z / RAR 配置包需要 7-Zip，但本机没有找到。请改用 ZIP 或 tar.gz 格式的配置包。"
        )
    with tempfile.TemporaryDirectory(prefix="spl-bundle-") as tmp:
        cmd = [
            str(exe), "e", "-y", "-bd", "-bso0", "-bsp0", "-r",
            f"-o{tmp}", str(path), "*.json",
        ]
        try:
            proc = subprocess.run(
                cmd, cwd=str(exe.parent), capture_output=True, text=True,
                errors="replace", timeout=300, **silent_kwargs(),
            )
        except Exception as exc:  # noqa: BLE001
            raise BundleError(f"7-Zip 读取配置包失败：{exc}") from exc
        out: list[tuple[str, bytes]] = []
        total = 0
        # rglob 兜底：个别归档里 7-Zip 仍会保留一层目录；临时目录里怎么放都无所谓，
        # 关键是最终只按「纯数字文件名」取 JSON，且绝不写进 config/。
        for file in sorted(Path(tmp).rglob("*")):
            if not file.is_file():
                continue
            appid = _config_name(file.name)
            if not appid:
                continue
            try:
                size = file.stat().st_size
                _check_size(size, total, len(out))
                data = file.read_bytes()
            except OSError as exc:
                raise BundleError(f"读取解压结果失败：{exc}") from exc
            total += len(data)
            out.append((appid, data))
        if not out and proc.returncode not in (0, 1):
            detail = (proc.stderr or proc.stdout or "").strip()[:200]
            raise BundleError(f"7-Zip 无法打开这个配置包（返回码 {proc.returncode}）。{detail}")
    return out


def read_bundle(path: Path) -> list[tuple[str, bytes]]:
    """读出配置包里所有 <APPID>.json → [(appid, 原始字节)]，不写任何文件。"""
    path = Path(path)
    suffix = _suffix_of(path)
    # 先判格式再判存在：选到 .exe 之类的文件时，用户需要的是「格式不支持」而不是「找不到」
    if suffix not in SUPPORTED_SUFFIXES:
        raise BundleError(
            "不支持的配置包格式。支持 " + " / ".join(SUPPORTED_SUFFIXES) + "。"
        )
    if not path.is_file():
        raise BundleError(f"找不到配置包：{path}")
    if suffix in ZIP_SUFFIXES:
        entries = _read_zip(path)
    elif suffix in TAR_SUFFIXES:
        entries = _read_tar(path)
    elif suffix in SEVENZIP_SUFFIXES:
        entries = _read_with_7zip(path)
    elif suffix in JSON_SUFFIXES:
        appid = _config_name(path.name)
        if not appid:
            raise BundleError("单个 JSON 文件名必须是纯数字 APPID（如 367520.json）。")
        _check_size(path.stat().st_size, 0, 0)
        entries = [(appid, path.read_bytes())]
    else:  # 理论不可达：上面已按支持列表过滤，留着兜底避免漏分支时变量未定义
        entries = []
    if not entries:
        raise BundleError("配置包里没有找到 <APPID>.json 配置文件（文件名需为纯数字）。")
    return entries


# --------------------------------------------------------------- 补丁去重

def _norm_url(raw: str) -> str:
    """归一化下载地址：忽略 http/https、默认端口、末尾斜杠、大小写域名。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
        if not parts.scheme or not parts.netloc:
            return text.lower().rstrip("/")
        host = (parts.hostname or "").lower()
        if parts.port and parts.port not in (80, 443):
            host += f":{parts.port}"
        path = parts.path.rstrip("/")
        query = f"?{parts.query}" if parts.query else ""
        return f"https://{host}{path}{query}"
    except ValueError:
        return text.lower().rstrip("/")


def _patch_urls(patch: dict) -> Iterable[str]:
    yield str(patch.get("url") or "")
    for key in ("altUrls", "mirrors", "alt", "fallbacks"):
        value = patch.get(key)
        if isinstance(value, str):
            yield value
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, str):
                    yield item


def patch_keys(patch: dict, *, include_name: bool = True) -> set[str]:
    """一条补丁的重复判定指纹：id / 全部下载地址 / 名称+分类 / 本地文件。

    任一指纹与已有补丁相交即视为「同一个补丁」。多个维度是为了兼容不同的分享来源：
    有人改过下载地址、有人只换了 id、有人是同一份本地包，都还能识别出来。

    ``include_name=False`` 用于「分享字符串」导入：只按 id / 下载地址 / 本地文件
    这些强标识判定，同名但下载点不同的补丁不会被误判成重复 —— 分享的语义是
    **取补丁并集**，宁可多留一条也不能把别人分享的新地址吞掉。
    """
    if not isinstance(patch, dict):
        return set()
    keys: set[str] = set()
    pid = str(patch.get("id") or "").strip().lower()
    if pid:
        keys.add("id:" + pid)
    for raw in _patch_urls(patch):
        norm = _norm_url(raw)
        if norm:
            keys.add("url:" + norm)
    if include_name:
        name = re.sub(r"\s+", "", str(patch.get("name") or "")).lower()
        category = str(patch.get("category") or "").strip().lower()
        if name:
            keys.add(f"name:{category}:{name}")
    local = str(patch.get("localFile") or "").strip().replace("\\", "/").rstrip("/").lower()
    if local:
        keys.add("local:" + local)
    return keys


def _unique_patches(
    patches: list[dict], known: set[str], *, match_names: bool = True
) -> tuple[list[dict], int]:
    """按 known 指纹过滤；返回 (新增补丁, 被跳过数量)，并把新增指纹并入 known。"""
    added: list[dict] = []
    skipped = 0
    for patch in patches:
        keys = patch_keys(patch, include_name=match_names)
        if keys and (keys & known):
            skipped += 1
            continue
        known.update(keys)
        added.append(patch)
    return added, skipped


# ------------------------------------------------------------------- 导出

def _iter_local_configs(config_dir: Path) -> list[Path]:
    return sorted(
        (p for p in config_dir.glob("*.json")
         if _CONFIG_NAME_RE.match(p.name) and not p.name.startswith("_")),
        key=lambda p: p.name.lower(),
    )


def export_bundle(config_dir: Path, dest: Path, *, app_version: str = "") -> ExportResult:
    """把 config/ 下的配置打成一个 ZIP 配置包。"""
    config_dir = Path(config_dir)
    dest = Path(dest)
    if not config_dir.is_dir():
        raise BundleError(f"配置目录不存在：{config_dir}")
    if dest.is_dir():
        raise BundleError("导出目标是一个目录，请指定 .zip 文件名。")
    if dest.suffix.lower() != ".zip":
        raise BundleError("导出只支持 .zip 格式。")

    files = _iter_local_configs(config_dir)
    if not files:
        raise BundleError(f"配置目录里没有可导出的 <APPID>.json：{config_dir}")

    result = ExportResult(path=dest)
    payloads: list[tuple[str, bytes]] = []
    for path in files:
        data = path.read_bytes()
        try:
            raw = json.loads(data.decode("utf-8-sig"))
            patches = raw.get("patches") if isinstance(raw, dict) else None
            result.patches += len(patches) if isinstance(patches, list) else 0
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            # 原样导出（用户可自行修复），只是统计里记一笔
            result.warnings.append(f"{path.name} 无法解析，已按原样导出：{exc}")
        payloads.append((f"config/{path.name}", data))
    result.games = len(payloads)

    manifest = {
        "format": BUNDLE_FORMAT,
        "formatVersion": FORMAT_VERSION,
        "appVersion": app_version,
        "createdAt": datetime.now().isoformat(timespec="seconds"),
        "games": result.games,
        "patches": result.patches,
        "note": "SteamPatchLibrary 配置包：在 设置 → 导入配置包 中导入；已有补丁会自动跳过。",
    }

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".spl-export-", suffix=".zip", dir=str(dest.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(MANIFEST_NAME,
                        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            for name, data in payloads:
                zf.writestr(name, data)
        os.replace(str(tmp_path), str(dest))
        tmp_path = None
    except OSError as exc:
        raise BundleError(f"写出配置包失败：{exc}") from exc
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass
    try:
        result.size = dest.stat().st_size
    except OSError:
        result.size = 0
    return result


# ------------------------------------------------------------------- 导入

def _atomic_write_json(path: Path, raw: dict) -> None:
    """写临时文件再 replace，避免中断时留下半截 JSON。"""
    text = json.dumps(raw, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".spl-import-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(str(tmp_path), str(path))
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _parse_config(appid: str, data: bytes, label: str) -> dict:
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise BundleError(f"{label} 不是合法的 JSON：{exc}") from exc
    if not isinstance(raw, dict):
        raise BundleError(f"{label} 的根节点必须是 JSON 对象")
    # 文件名才是 ConfigStore 认定的身份；内容里写错的 appid 一律纠正，避免同包两份混进来
    if str(raw.get("appid") or "").strip() != appid:
        raw["appid"] = appid
    # 走正式模型校验：字段类型 / 枚举 / 下载地址 / target 越界等一律挡在写盘之前
    GameConfig.from_dict(raw, Path(f"{appid}.json"))
    return raw


def import_bundle(archive: Path, config_dir: Path, *, backup: bool = True) -> ImportResult:
    """把配置包导入 config/；已有补丁自动跳过，同 APPID 只追加新补丁。"""
    return import_entries(read_bundle(archive), config_dir, backup=backup)


def import_entries(
    entries: Iterable[tuple[str, bytes]],
    config_dir: Path,
    *,
    backup: bool = True,
    match_names: bool = True,
) -> ImportResult:
    """把 [(appid, 原始 JSON 字节)] 合并进 config/；同一个 APPID 的补丁取并集。

    这是配置包与「分享字符串」共用的唯一写入口，保证两条通道的去重 / 备份 /
    原子写行为完全一致。``match_names=False`` 时重复判定不看名称+分类（见
    :func:`patch_keys`），用于分享字符串的严格并集语义。

    * 本机没有该 APPID → 整份写入；
    * 本机已有 → 保留游戏级字段与已有补丁，只追加不重复的新补丁；
    * entries 里同一个 APPID 出现多次 → 依次合并，不会互相覆盖。
    """
    config_dir = Path(config_dir)
    config_dir.mkdir(parents=True, exist_ok=True)
    entries = list(entries)
    result = ImportResult()

    # 现有配置：解析失败的文件不覆盖、不合并，明确报错让用户自己修
    existing: dict[str, dict] = {}
    keys_by_appid: dict[str, set[str]] = {}
    blocked: set[str] = set()
    for path in _iter_local_configs(config_dir):
        appid = path.stem
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raise ValueError("根节点不是 JSON 对象")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            blocked.add(appid)
            result.errors.append(f"本机配置 {path.name} 无法解析（{exc}），已跳过同 APPID 的导入。")
            continue
        existing[appid] = raw
        local_patches = raw.get("patches")
        keys: set[str] = set()
        for patch in local_patches if isinstance(local_patches, list) else []:
            keys.update(patch_keys(patch, include_name=match_names))
        keys_by_appid[appid] = keys

    backup_dir: Path | None = None
    if backup:
        backup_dir = config_dir / "_import_backup" / datetime.now().strftime("%Y%m%d-%H%M%S")

    for appid, data in entries:
        label = f"{appid}.json"
        try:
            incoming = _parse_config(appid, data, label)
        except (BundleError, ValueError) as exc:
            result.invalid_files += 1
            result.errors.append(str(exc))
            continue
        if appid in blocked:
            continue

        patches = incoming.get("patches")
        patches = patches if isinstance(patches, list) else []
        if appid not in existing:
            known: set[str] = set()
            fresh, skipped = _unique_patches(patches, known, match_names=match_names)
            incoming["patches"] = fresh
            to_write = incoming
            keys_by_appid[appid] = known
            result.added_games += 1
        else:
            known = keys_by_appid.setdefault(appid, set())
            fresh, skipped = _unique_patches(patches, known, match_names=match_names)
            if not fresh:
                result.skipped_patches += skipped
                continue
            old = dict(existing[appid])
            local_patches = old.get("patches")
            old["patches"] = (local_patches if isinstance(local_patches, list) else []) + fresh
            to_write = old
            result.merged_games += 1

        result.skipped_patches += skipped
        result.added_patches += len(fresh)
        target = config_dir / label
        try:
            if backup and target.exists():
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(target), str(backup_dir / label))
            _atomic_write_json(target, to_write)
        except OSError as exc:
            result.errors.append(f"写入 {label} 失败：{exc}")
            result.added_patches -= len(fresh)
            continue
        existing[appid] = to_write
        result.written_files.append(label)

    if backup_dir and backup_dir.is_dir():
        result.backup_dir = backup_dir
    return result
