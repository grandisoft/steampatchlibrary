"""分享码：把一份 ``config/<APPID>.json`` 变成可以贴进聊天框的混淆字符串，或反过来导入。

**这不是加密**，只是让配置文件不再以明文出现（URL、备注、游戏名肉眼不可读），
任何拿到本程序的人都能还原。目的是「复制一段文字发给朋友」，与设置里整个
``config/`` 的 ZIP 配置包互补。

格式（一行，纯 ASCII，方便跨聊天软件复制）::

    SPL1.<8 位校验和>.<urlsafe base64>

载荷 = ``{"v":1,"appid":"...","config":{...}}`` 的紧凑 JSON → zlib(9) → 逐字节
异或（固定密钥 + 位置扰动）→ base64。前面再拼 4 字节确定性 nonce，让同一份配置
每次得到同一个字符串；校验和覆盖编码后的字节，缺字符 / 改字符 / 截断都会立刻
被发现。

导入侧复用 :func:`config_bundle.import_entries`，与 ZIP 配置包走完全相同的备份、
原子写和补丁去重逻辑；唯一区别是 ``match_names=False``：只看 id / 下载地址 /
本地文件这些强标识，**同一 APPID 的补丁取并集**，不会因为两条补丁名字相同就
把朋友分享的新下载点吞掉。游戏级字段（名称、备注、头图…）保留本机值。

本模块不依赖 Qt，Windows 与 SteamOS 共用，纯函数方便离线回归。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import zlib
from pathlib import Path

from . import config_bundle
from .models import GameConfig

PREFIX = "SPL1"
FORMAT_VERSION = 1

# 只是混淆，不是密钥管理；改动会导致旧字符串解不开，别随手换。
_MASK_KEY = b"SteamPatchLibrary::share::v1::Grandisoft"

MAX_TEXT_CHARS = 4 * 1024 * 1024   # 粘贴框里允许的文本长度
MAX_TOKENS = 64                   # 一次最多导入多少份分享配置
MAX_JSON_BYTES = 4 * 1024 * 1024  # 解压后的 JSON 上限（挡压缩炸弹）

_TOKEN_HEAD_RE = re.compile(r"^SPL1\.([0-9a-fA-F]{8})\.([A-Za-z0-9_-]{16,})")


class ShareError(Exception):
    """分享字符串无法识别 / 无法写出（用户可见的明确原因）。"""


# ------------------------------------------------------------------ 编解码

def _mask(data: bytes) -> bytes:
    """异或对合变换：``_mask(_mask(x)) == x``。"""
    key = _MASK_KEY
    size = len(key)
    return bytes(
        byte ^ key[i % size] ^ ((i * 37 + 11) & 0xFF)
        for i, byte in enumerate(data)
    )


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64decode(body: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (ValueError, binascii.Error) as exc:
        raise ShareError("分享字符串里的编码内容已损坏。") from exc


def encode_game(appid: str, raw: dict | bytes | str) -> str:
    """把一份游戏配置编成分享字符串。``raw`` 可以是 dict / JSON 字节 / JSON 文本。"""
    appid = str(appid or "").strip()
    if not appid.isdigit():
        raise ShareError("分享配置需要纯数字的 APPID。")
    if isinstance(raw, (bytes, str)):
        try:
            config = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise ShareError(f"要分享的配置不是合法 JSON：{exc}") from exc
    else:
        config = raw
    if not isinstance(config, dict):
        raise ShareError("要分享的配置根节点必须是 JSON 对象。")

    envelope = {"v": FORMAT_VERSION, "appid": appid, "config": config}
    plain = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce = hashlib.sha256(plain).digest()[:4]
    packed = nonce + zlib.compress(plain, 9)
    masked = _mask(packed)
    body = _b64encode(masked)
    checksum = hashlib.sha256(masked).hexdigest()[:8].lower()
    return f"{PREFIX}.{checksum}.{body}"


def encode_config_file(path: Path) -> str:
    """按 ``<APPID>.json`` 文件名读出并编码一份本机配置。"""
    path = Path(path)
    if not path.is_file():
        raise ShareError(f"找不到配置文件：{path}")
    appid = path.stem
    if not appid.isdigit():
        raise ShareError("配置文件名必须是纯数字 APPID（如 367520.json）。")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ShareError(f"读取配置失败：{exc}") from exc
    return encode_game(appid, data)


def _inflate(blob: bytes) -> bytes:
    try:
        dec = zlib.decompressobj()
        out = dec.decompress(blob, MAX_JSON_BYTES + 1)
    except zlib.error as exc:
        raise ShareError("分享字符串的内容无法解压，可能复制不完整。") from exc
    if not dec.eof or len(out) > MAX_JSON_BYTES:
        raise ShareError("分享字符串解出的配置过大或不完整，已拒绝导入。")
    return out


def _decode_token(checksum: str, body: str) -> tuple[str, dict]:
    """校验并解出一个 token；尾部若混进 ASCII 说明文字，逐字回退再试。"""
    last_error = "校验失败"
    # 聊天软件偶尔会把说明文字直接粘在字符串后面，最多回退 64 个字符找边界
    for trim in range(0, 65):
        candidate = body[:len(body) - trim] if trim else body
        if len(candidate) < 16:
            break
        try:
            masked = _b64decode(candidate)
        except ShareError as exc:
            last_error = str(exc)
            continue
        if hashlib.sha256(masked).hexdigest()[:8].lower() != checksum.lower():
            continue
        packed = _mask(masked)
        if len(packed) <= 4:
            raise ShareError("分享字符串内容为空。")
        raw = _inflate(packed[4:])
        return _parse_envelope(raw)
    raise ShareError(f"分享字符串校验不通过（{last_error}），请重新复制完整内容。")


def _parse_envelope(raw: bytes) -> tuple[str, dict]:
    try:
        envelope = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ShareError(f"分享字符串里的配置不是合法 JSON：{exc}") from exc
    if not isinstance(envelope, dict) or envelope.get("v") != FORMAT_VERSION:
        raise ShareError("分享字符串的版本不受支持，请用较新版本的程序生成。")
    appid = str(envelope.get("appid") or "").strip()
    if not appid.isdigit():
        raise ShareError("分享字符串里的 APPID 不合法。")
    config = envelope.get("config")
    if not isinstance(config, dict):
        raise ShareError("分享字符串里没有可用的游戏配置。")
    if str(config.get("appid") or "").strip() != appid:
        config["appid"] = appid
    try:
        # 与配置包导入同一套字段校验：类型 / 枚举 / 下载地址 / target 越界都挡在写盘前
        GameConfig.from_dict(config, Path(f"{appid}.json"))
    except (ValueError, TypeError) as exc:
        raise ShareError(f"分享字符串里的配置不合法：{exc}") from exc
    return appid, config


def decode_share(text: str) -> list[tuple[str, dict]]:
    """从一段文本里抽出所有分享字符串 → ``[(appid, 配置 dict)]``。

    * 所有空白（换行、空格、聊天软件加的缩进）一律忽略；
    * 允许前后带说明文字、一次粘贴多段分享字符串；
    * 完全相同的 token 去重，避免重复导入时刷屏。
    """
    compact = "".join(str(text or "").split())
    if len(compact) > MAX_TEXT_CHARS:
        raise ShareError("粘贴的内容过长，已拒绝导入。")
    chunks = [
        chunk for chunk in re.split(r"(?=SPL1\.)", compact)
        if chunk.startswith(f"{PREFIX}.")
    ]
    if not chunks:
        raise ShareError(
            f"没有识别到分享字符串。请复制以 {PREFIX}. 开头的完整内容。"
        )
    if len(chunks) > MAX_TOKENS:
        raise ShareError(f"一次最多导入 {MAX_TOKENS} 份分享配置，请分批导入。")

    out: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for chunk in chunks:
        match = _TOKEN_HEAD_RE.match(chunk)
        if not match:
            raise ShareError("分享字符串不完整（缺少校验位或内容），请重新复制。")
        checksum, body = match.group(1), match.group(2)
        if checksum.lower() + ":" + body in seen:
            continue
        seen.add(checksum.lower() + ":" + body)
        out.append(_decode_token(checksum, body))
    return out


# -------------------------------------------------------------------- 导入

def import_shared(
    text: str, config_dir: Path, *, backup: bool = True
) -> config_bundle.ImportResult:
    """把一段（或多段）分享字符串合并进 ``config/``；同一 APPID 的补丁取并集。"""
    items = decode_share(text)
    entries = [
        (appid, json.dumps(config, ensure_ascii=False).encode("utf-8"))
        for appid, config in items
    ]
    result = config_bundle.import_entries(
        entries, config_dir, backup=backup, match_names=False
    )
    result.warnings.insert(
        0, f"识别到 {len(items)} 份分享配置；同一 APPID 已按补丁取并集。"
    )
    return result
