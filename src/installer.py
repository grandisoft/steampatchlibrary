"""补丁安装引擎。

archive   : 解压到临时目录 -> 备份将被覆盖的原文件 -> 同步进游戏目录（程序自动完成）
installer : 下载后交给用户运行安装向导（程序只负责启动，不代做交互）
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .models import PatchEntry
from .sevenzip import extract as extract_7zip

LogFn = Callable[[str], None]
CancelFn = Callable[[], bool]


class InstallError(Exception):
    pass


@dataclass
class InstallResult:
    target: Path
    files_written: int = 0
    files_backed_up: int = 0
    backup_dir: Path | None = None
    warnings: list[str] = field(default_factory=list)


def _detect_format(path: Path, hint: str) -> str:
    if hint and hint != "auto":
        return hint
    suffix = path.suffix.lower().lstrip(".")
    if suffix in ("zip", "7z", "rar"):
        return suffix
    with path.open("rb") as fh:
        magic = fh.read(8)
    if magic.startswith(b"PK\x03\x04"):
        return "zip"
    if magic.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if magic.startswith(b"Rar!"):
        return "rar"
    raise InstallError(f"无法识别压缩包格式：{path.name}（可在配置里指定 archiveFormat）")


def _fix_zip_names(zf: zipfile.ZipFile) -> None:
    """修正未打 UTF-8 标记的中文文件名（Windows 上通常是 GBK）。"""
    for info in zf.infolist():
        if info.flag_bits & 0x800:
            continue
        for attr in ("filename", "orig_filename"):
            value = getattr(info, attr, None)
            if not value:
                continue
            try:
                fixed = value.encode("cp437").decode("gbk")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
            setattr(info, attr, fixed)


def _extract_to_temp(archive: Path, fmt: str, temp_dir: Path, log: LogFn) -> None:
    log(f"正在解压 {archive.name}（{fmt}）…")
    if fmt == "zip":
        with zipfile.ZipFile(archive) as zf:
            _fix_zip_names(zf)
            zf.extractall(temp_dir)
        return
    if fmt == "7z":
        # 优先用官方 7-Zip：对真实游戏补丁（LZMA2/BCJ2/固实）兼容性最好、速度最快
        if extract_7zip(archive, temp_dir, log_cb=log):
            return
        log("未找到 7-Zip，回退到 py7zr 解压 7z …")
        try:
            import py7zr  # type: ignore
        except ImportError as exc:
            raise InstallError("解压 7z 需要 7-Zip 或 py7zr 组件，请重新安装完整版程序") from exc
        with py7zr.SevenZipFile(archive, mode="r") as zf:
            zf.extractall(path=temp_dir)
        return
    if fmt == "rar":
        # 7-Zip 自带 unRAR 解码且已随程序打包，优先用它；
        # 找不到 7-Zip 或解压失败时才回退到 rarfile + UnRAR 后端。
        # （rarfile 未列入运行依赖，单独依赖它会让所有 RAR 补丁安装失败。）
        if extract_7zip(archive, temp_dir, log_cb=log):
            return
        log("未找到 7-Zip 或 RAR 解压失败，回退到 rarfile …")
        try:
            import rarfile  # type: ignore
        except ImportError as exc:
            raise InstallError(
                "解压 RAR 需要 7-Zip 或 rarfile + UnRAR 后端；"
                "建议把补丁重新打包为 zip/7z，或重新安装完整版程序"
            ) from exc
        with rarfile.RarFile(archive) as rf:
            rf.extractall(temp_dir)
        return
    raise InstallError(f"暂不支持的压缩包格式：{fmt}")


def _safe_relative(base: Path, path: Path) -> Path | None:
    """防止压缩包里的 ../ 或绝对路径逃出目标目录（Zip Slip）。"""
    try:
        rel = path.resolve().relative_to(base.resolve())
    except ValueError:
        return None
    if rel.is_absolute() or ".." in rel.parts:
        return None
    return rel


def install_archive(
    patch: PatchEntry,
    game_dir: Path,
    archive: Path,
    cache_root: Path,
    *,
    log_cb: LogFn | None = None,
    cancel_cb: CancelFn | None = None,
) -> InstallResult:
    """把压缩包安装进游戏目录。"""
    log = log_cb or (lambda _m: None)
    cancelled = cancel_cb or (lambda: False)

    if not game_dir.exists():
        raise InstallError(f"游戏目录不存在：{game_dir}")

    target = game_dir / patch.target if patch.target else game_dir
    target.mkdir(parents=True, exist_ok=True)

    fmt = _detect_format(archive, patch.archive_format)
    temp_dir = Path(tempfile.mkdtemp(prefix="sph_", dir=cache_root))
    try:
        _extract_to_temp(archive, fmt, temp_dir, log)
        if cancelled():
            raise InstallError("操作已取消")

        # 剥离唯一的顶层目录
        root = temp_dir
        if patch.strip_root:
            entries = list(temp_dir.iterdir())
            if len(entries) == 1 and entries[0].is_dir():
                root = entries[0]
                log(f"已剥离压缩包顶层目录：{root.name}")

        files = [p for p in root.rglob("*") if p.is_file()]
        if not files:
            raise InstallError("压缩包里没有可安装的文件")

        # 预检所有目标路径，确认不会写出去
        mapping: list[tuple[Path, Path]] = []
        skipped: list[str] = []
        for src in files:
            rel = _safe_relative(root, src)
            if rel is None:
                skipped.append(str(src))
                continue
            # 可选重命名（配置 rename: {"包内相对路径": "新相对路径"}）：
            # 目标路径同样按相对路径解析并校验，防止「改名」绕过 Zip Slip 防护。
            rel_out = rel
            if patch.rename:
                renamed = patch.rename.get(rel.as_posix())
                if renamed:
                    candidate = Path(renamed)
                    if candidate.is_absolute() or ".." in candidate.parts:
                        raise InstallError(f"rename 目标不是安全相对路径：{renamed}")
                    rel_out = candidate
                    log(f"已重命名：{rel.as_posix()} -> {renamed}")
            mapping.append((src, target / rel_out))
        if not mapping:
            raise InstallError("压缩包内容全部指向目标目录之外，已拒绝安装")

        # 备份会被覆盖的原文件
        backup_dir: Path | None = None
        overwritten = [(src, dst) for src, dst in mapping if dst.exists() and dst.is_file()]
        if patch.backup and overwritten:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            game = patch.game
            appid = game.appid if game else "unknown"
            backup_dir = cache_root.parent / "backups" / appid / patch.id / stamp
            for _src, dst in overwritten:
                rel = dst.relative_to(target)
                dest = backup_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, dest)
            manifest = {
                "appid": appid,
                "patch": patch.id,
                "patchName": patch.name,
                "created": datetime.now().isoformat(timespec="seconds"),
                "target": str(target),
                "files": [str(dst.relative_to(target)) for _s, dst in overwritten],
            }
            (backup_dir / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            log(f"已备份 {len(overwritten)} 个将被覆盖的文件 → {backup_dir}")

        written = 0
        for src, dst in mapping:
            if cancelled():
                raise InstallError("操作已取消，部分文件可能已写入，可用回滚恢复")
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            written += 1
            if written % 20 == 0:
                log(f"已写入 {written}/{len(mapping)} 个文件")

        log(f"安装完成，共写入 {written} 个文件到 {target}")
        return InstallResult(
            target=target,
            files_written=written,
            files_backed_up=len(overwritten) if backup_dir else 0,
            backup_dir=backup_dir,
            warnings=[f"已跳过 {len(skipped)} 个越界条目"] if skipped else [],
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def launch_installer(patch: PatchEntry, game_dir: Path, executable: Path, log: LogFn) -> str:
    """启动安装包，由用户在向导中完成安装。"""
    if not executable.exists():
        raise InstallError(f"安装包不存在：{executable}")
    args: list[str] = []
    if patch.run_args:
        import shlex
        args = shlex.split(patch.run_args, posix=False)
    log(f"启动安装程序：{executable.name} {patch.run_args}".strip())
    try:
        subprocess.Popen(
            [str(executable), *args],
            cwd=str(game_dir if game_dir.exists() else executable.parent),
            shell=False,
        )
    except OSError as exc:
        raise InstallError(f"无法启动安装程序：{exc}") from exc
    return f"已启动 {executable.name}，请在安装向导中把目标目录设为：{game_dir}"


def list_backups(backups_root: Path, appid: str, patch_id: str) -> list[Path]:
    base = backups_root / appid / patch_id
    if not base.exists():
        return []
    return sorted((p for p in base.iterdir() if p.is_dir()), reverse=True)


def restore_backup(backup_dir: Path, log_cb: LogFn | None = None) -> int:
    """回滚一次安装：把安装前的原文件复制回游戏目录。"""
    log = log_cb or (lambda _m: None)
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.exists():
        raise InstallError("缺少 manifest.json，无法回滚")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    target = Path(manifest["target"])
    if not target.exists():
        raise InstallError(f"目标目录已不存在：{target}")
    count = 0
    for rel in manifest.get("files", []):
        src = backup_dir / rel
        dst = target / rel
        if _safe_relative(backup_dir, src) is None or not src.exists():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        count += 1
    log(f"已回滚 {count} 个文件")
    return count
