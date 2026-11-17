"""分卷压缩包：把 xxx.7z.001 / .002 … 按顺序拼回单个压缩包。

配置里用 ``parts`` 列出各分卷地址，程序逐卷下载后在这里合并，用户只需点一次
「下载并安装」。合并结果的文件名由首卷去掉 ``.001`` 后缀得到（如
``KillerIsDead_CHS_CHT_v1.5.2.7z``），这样解压引擎能按后缀认出格式。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, Sequence
from urllib.parse import unquote, urlparse

# 分卷后缀：.001 / .002 …（7z、zip、rar 的分卷命名都是这套）
PART_SUFFIX_RE = re.compile(r"^(?P<base>.+)\.(?P<num>\d{3,})$")

BLOCK_SIZE = 1024 * 1024

LogFn = Callable[[str], None]
ProgressFn = Callable[[int, int], None]   # copied, total
CancelFn = Callable[[], bool]


class MultipartError(Exception):
    """分卷无法拼接（缺卷、文件名不合法等）。"""


class MultipartCancelled(Exception):
    """用户取消合并。"""


def url_filename(url: str) -> str:
    """从下载地址里取文件名（解码 %20 之类），取不到返回空串。"""
    try:
        path = urlparse((url or "").strip()).path
    except ValueError:
        return ""
    return Path(unquote(path)).name


def part_name_from_url(url: str, index: int) -> str:
    """分卷的落盘文件名：优先用地址里的名字，缺失时按序号补一个。"""
    name = url_filename(url)
    if name:
        return name
    return f"part{index + 1:03d}"


def joined_name(parts: Sequence[str]) -> str:
    """合并后的文件名：首卷去掉 ``.001`` 后缀。

    首卷名字不带分卷编号时（少见），退化为 ``<首卷名>.merged``，交给
    安装引擎按文件头判断格式。
    """
    if not parts:
        raise MultipartError("没有分卷地址")
    name = url_filename(parts[0])
    if not name:
        raise MultipartError(f"无法从分卷地址识别文件名：{parts[0]}")
    match = PART_SUFFIX_RE.match(name)
    if match:
        return match.group("base")
    return name + ".merged"


def ensure_part_order(paths: Sequence[Path], parts: Sequence[str]) -> list[Path]:
    """按配置里的分卷顺序排出实际文件，缺卷时报错。

    按各卷文件名匹配，而不是按 ``paths`` 的传入顺序：下载完成顺序可能因重试、
    续传而变化，按索引拼接会把卷序拼错、生成一个能解压但内容损坏的包。
    """
    by_name = {Path(p).name: Path(p) for p in paths}
    ordered: list[Path] = []
    missing: list[str] = []
    for idx, url in enumerate(parts):
        name = part_name_from_url(url, idx)
        path = by_name.get(name)
        if path is None or not path.is_file():
            missing.append(name)
            continue
        ordered.append(path)
    if missing:
        raise MultipartError("缺少分卷：" + "、".join(missing))
    return ordered


def join_files(
    paths: Sequence[Path],
    dest: Path,
    *,
    progress_cb: ProgressFn | None = None,
    cancel_cb: CancelFn | None = None,
    log_cb: LogFn | None = None,
) -> int:
    """把 paths 按顺序拼成 dest，返回合并后的字节数。

    先写 ``dest.part`` 再原子改名，中途取消或出错不会留下半个「成品」。
    """
    log = log_cb or (lambda _m: None)
    cancelled = cancel_cb or (lambda: False)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    sources = [Path(p) for p in paths]
    if not sources:
        raise MultipartError("没有可合并的分卷")
    for src in sources:
        if not src.is_file():
            raise MultipartError(f"分卷不存在：{src.name}")

    total = sum(src.stat().st_size for src in sources)
    tmp = dest.with_name(dest.name + ".part")
    copied = 0
    try:
        with tmp.open("wb") as out:
            for src in sources:
                with src.open("rb") as fh:
                    for block in iter(lambda: fh.read(BLOCK_SIZE), b""):
                        if cancelled():
                            raise MultipartCancelled()
                        out.write(block)
                        copied += len(block)
                        if progress_cb:
                            progress_cb(copied, total)
        if total and copied != total:
            raise MultipartError(f"合并后的体积不对：期望 {total} 字节，实际 {copied} 字节")
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    log(f"已合并 {len(sources)} 个分卷：{dest.name}（{copied / 1048576:.1f} MB）")
    return copied
