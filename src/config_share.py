"""分享码：把一份 ``config/<APPID>.json`` 变成可以贴进聊天框的混淆字符串，或反过来导入。

**这不是加密**，只是让配置文件不再以明文出现（URL、备注、游戏名肉眼不可读），
也不是标准编码：任何拿到本程序的人都能还原，但拿在线 base64 解码器是解不出内容的。
目的是「复制一段文字发给朋友」，与设置里整个 ``config/`` 的 ZIP 配置包互补。

格式（一行，纯 ASCII，方便跨聊天软件复制）::

    SPL2.<8 位校验和>.<自定义 83 进制密文>

编码管线（v2，全部可逆、无外部依赖）:

1. **结构化紧凑序列化**：不再编 JSON 文本，改用专属二进制格式——高频字段名走
   固定 1 字节字典，字符串值走「首次出现全文、以后引用」的字符串池，整数走
   zigzag varint，布尔 / null / 浮点各有 1 字节标签。重复键名、引号冒号、
   重复的下载域名与分类值都不再占字节。
2. **自适应无损压缩**：zlib / bz2 / lzma 三种都试一遍，取最短的那个，首字节记录
   算法编号；缺模块的平台自动少一个候选。
3. **校验和派生的扰乱**：``checksum = sha256(压缩载荷)[:8]`` 同时充当 keystream 种子，
   先逐字节异或（含位置扰动），再按 keystream 排序得到的位置表做一次可逆字节置换。
   校验和覆盖解压前的载荷，改任何一个字符都会让校验或解压失败。
4. **自定义字符表**：用打乱过的 83 个 ASCII 字符做进制转换（不是 base64 / base85 / base91），
   密度比 base64 高、且没有标准解码器；字符表刻意排除 ``.``、空白与常见说明文字标点。

``SPL1.<校验>.<urlsafe base64>`` 是上一版格式，**只读兼容**：老字符串仍能导入，
新生成的一律是 v2。导入侧复用 :func:`config_bundle.import_entries`，与 ZIP 配置包走
完全相同的备份、原子写和补丁去重逻辑；唯一区别是 ``match_names=False``：只看 id /
下载地址 / 本地文件这些强标识，**同一 APPID 的补丁取并集**，不会因为两条补丁名字
相同就把朋友分享的新下载点吞掉。游戏级字段（名称、备注、头图…）保留本机值。

本模块不依赖 Qt，Windows 与 SteamOS 共用，纯函数方便离线回归。
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import re
import struct
import zlib
from pathlib import Path

from . import config_bundle
from .models import GameConfig

try:  # slim 版 Linux Python 可能没编译这两个扩展，缺了就少一个压缩候选
    import bz2 as _bz2
except ImportError:  # pragma: no cover - 取决于运行环境
    _bz2 = None
try:
    import lzma as _lzma
except ImportError:  # pragma: no cover - 取决于运行环境
    _lzma = None

PREFIX = "SPL2"
PREFIX_V1 = "SPL1"
FORMAT_VERSION = 2
FORMAT_VERSION_V1 = 1

# v1 兼容用；改动会导致旧字符串解不开，别随手换。
_MASK_KEY = b"SteamPatchLibrary::share::v1::Grandisoft"

# 专属字符表：26+26+10 个字母数字 + 21 个符号，按固定种子打乱后的顺序硬编码。
# 排除 '.'（分隔符）、空白、引号、反斜杠、斜杠、':' ',' ';' 等说明文字常用标点，
# 这样粘贴框里「另一份：」之类的中文会立刻把密文截断，不会被误当成内容。
ALPHABET = (
    "Ktx[wZum&M1sd9SJQ!qDU*#Yn?EjA|57@-Nvf(^~2]ce3Xg{B8=F%LCyP}H06z)iRTr$pl+W_GhIbako4VO"
)
_BASE = len(ALPHABET)
_CHAR_INDEX = {ch: i for i, ch in enumerate(ALPHABET)}

# 字段名固定字典（按全库出现频次排列）。1 字节索引；0 表示「字典外，后面跟 UTF-8 名」。
_KEY_DICT = (
    "name", "id", "type", "category", "url", "localFile", "version", "description",
    "stripRoot", "backup", "verified", "altUrls", "enabled", "appid", "notes",
    "patches", "archiveFormat", "target", "installDir", "header", "r18", "postNote",
    "needsProxy", "cert", "sha256", "v", "config", "language", "languages", "size",
    "md5", "sha1", "fileName", "password", "extractPath", "runAfter", "args", "admin",
    "killProcess", "preNote", "vendor", "label", "tag", "tags", "updatedAt", "author",
    "homepage", "source", "refUrl", "mirror", "comment", "date", "contentLanguages",
    "downloadSize", "isNetdisk", "proxyRecommended", "installer", "files", "strip",
    "parts", "rename",
)
_KEY_INDEX = {name: i + 1 for i, name in enumerate(_KEY_DICT)}

# 字符串池的预置条目：全库里重复最多的短值，编码时直接 1~2 字节引用。
_POOL_SEED = (
    "", "archive", "language", "auto", "r18", "1.0", "installer", "2.0", "vendor",
    "other", "https://", "https://cdn.cloudflare.steamstatic.com/steam/apps/",
    "R18 补丁", "zh", "en", "ja", "tc", "kr", "0", "1", "2", "3", "4", "true", "false",
)

# 值类型标签
_T_NULL, _T_FALSE, _T_TRUE, _T_INT, _T_FLOAT = 0, 1, 2, 3, 4
_T_NEWSTR, _T_STRREF, _T_LIST, _T_DICT = 5, 6, 7, 8

_DIGEST_SALT = b"SPL2:digest:v1:"
_STREAM_SALT = b"SPL2:stream:v1:"
_MAX_DEPTH = 32
_MAX_ITEMS = 100_000
_MAX_VARINT_BYTES = 16       # 最多 112 bit，足够覆盖配置里可能出现的任何整数

MAX_TEXT_CHARS = 4 * 1024 * 1024   # 粘贴框里允许的文本长度
MAX_TOKENS = 64                   # 一次最多导入多少份分享配置
MAX_JSON_BYTES = 4 * 1024 * 1024  # 解压后的载荷上限（挡压缩炸弹）
MAX_CIPHER_BYTES = 256 * 1024  # 单份密文上限（挡超大整数转换 / keystream 展开）

_TOKEN_HEAD_RE = re.compile(r"^(SPL[12])\.([0-9a-fA-F]{8})\.(.+)$")
_SPLIT_RE = re.compile(r"(?=SPL[12]\.)")


class ShareError(Exception):
    """分享字符串无法识别 / 无法写出（用户可见的明确原因）。"""


# ------------------------------------------------------- 结构化紧凑序列化

def _put_varint(out: bytearray, value: int) -> None:
    if value < 0:
        raise ShareError("内部编码错误：变长整数不能为负。")
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)


def _put_str(out: bytearray, text: str) -> None:
    raw = text.encode("utf-8")
    _put_varint(out, len(raw))
    out.extend(raw)


def _pack_value(value, out: bytearray, pool: dict[str, int], depth: int) -> None:
    if depth > _MAX_DEPTH:
        raise ShareError("配置层级过深，无法分享。")
    if value is None:
        out.append(_T_NULL)
    elif value is True:
        out.append(_T_TRUE)
    elif value is False:
        out.append(_T_FALSE)
    elif isinstance(value, int):
        zigzag = (value << 1) if value >= 0 else ((-value << 1) - 1)
        if zigzag.bit_length() > _MAX_VARINT_BYTES * 7:
            raise ShareError("配置里有超出分享格式范围的超大整数。")
        out.append(_T_INT)
        _put_varint(out, zigzag)
    elif isinstance(value, float):
        out.append(_T_FLOAT)
        out.extend(struct.pack(">d", value))
    elif isinstance(value, str):
        index = pool.get(value)
        if index is None:
            out.append(_T_NEWSTR)
            _put_str(out, value)
            pool[value] = len(pool)
        else:
            out.append(_T_STRREF)
            _put_varint(out, index)
    elif isinstance(value, (list, tuple)):
        out.append(_T_LIST)
        _put_varint(out, len(value))
        for item in value:
            _pack_value(item, out, pool, depth + 1)
    elif isinstance(value, dict):
        out.append(_T_DICT)
        _put_varint(out, len(value))
        for key, item in value.items():
            if not isinstance(key, str):
                raise ShareError("配置里有非字符串字段名，无法分享。")
            code = _KEY_INDEX.get(key, 0)
            out.append(code)
            if not code:
                _put_str(out, key)
            _pack_value(item, out, pool, depth + 1)
    else:
        raise ShareError(f"配置里有不支持的值类型：{type(value).__name__}。")


def _pack(envelope: dict) -> bytes:
    out = bytearray()
    pool = {text: i for i, text in enumerate(_POOL_SEED)}
    _pack_value(envelope, out, pool, 0)
    return bytes(out)


class _Reader:
    """只读游标；所有长度 / 索引都在读之前校验，避免恶意载荷越界。"""

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0
        self.pool = list(_POOL_SEED)

    def take(self, count: int) -> bytes:
        if count < 0 or count > len(self.data) - self.pos:
            raise ShareError("分享字符串的结构已损坏。")
        chunk = self.data[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def byte(self) -> int:
        return self.take(1)[0]

    def varint(self) -> int:
        value = 0
        for i in range(_MAX_VARINT_BYTES):
            byte = self.byte()
            value |= (byte & 0x7F) << (7 * i)
            if not byte & 0x80:
                return value
        raise ShareError("分享字符串里的长度字段损坏。")

    def text(self) -> str:
        raw = self.take(self.varint())
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ShareError("分享字符串里的文字编码损坏。") from exc

    def value(self, depth: int = 0):
        if depth > _MAX_DEPTH:
            raise ShareError("分享字符串的结构层级过深，已拒绝导入。")
        tag = self.byte()
        if tag == _T_NULL:
            return None
        if tag == _T_FALSE:
            return False
        if tag == _T_TRUE:
            return True
        if tag == _T_INT:
            raw = self.varint()
            return (raw >> 1) ^ -(raw & 1)
        if tag == _T_FLOAT:
            return struct.unpack(">d", self.take(8))[0]
        if tag == _T_NEWSTR:
            text = self.text()
            self.pool.append(text)
            return text
        if tag == _T_STRREF:
            index = self.varint()
            if index >= len(self.pool):
                raise ShareError("分享字符串引用了不存在的文字。")
            return self.pool[index]
        if tag == _T_LIST:
            count = self.varint()
            if count > _MAX_ITEMS:
                raise ShareError("分享字符串里的列表过大，已拒绝导入。")
            return [self.value(depth + 1) for _ in range(count)]
        if tag == _T_DICT:
            count = self.varint()
            if count > _MAX_ITEMS:
                raise ShareError("分享字符串里的对象过大，已拒绝导入。")
            result: dict = {}
            for _ in range(count):
                code = self.byte()
                if code > len(_KEY_DICT):
                    raise ShareError("分享字符串里的字段字典越界。")
                key = _KEY_DICT[code - 1] if code else self.text()
                result[key] = self.value(depth + 1)
            return result
        raise ShareError("分享字符串里有未知的值类型。")


def _unpack(data: bytes) -> dict:
    if len(data) > MAX_JSON_BYTES:
        raise ShareError("分享字符串解出的配置过大，已拒绝导入。")
    reader = _Reader(data)
    envelope = reader.value()
    if not isinstance(envelope, dict) or reader.pos != len(data):
        raise ShareError("分享字符串的结构不完整。")
    return envelope


# ------------------------------------------------------------ 自适应无损压缩

def _compress(data: bytes) -> bytes:
    """三种算法都试，取最短；首字节标明算法，解码端按编号还原。"""
    candidates: list[tuple[int, bytes]] = [(0, zlib.compress(data, 9))]
    if _bz2 is not None:
        candidates.append((1, _bz2.compress(data, 9)))
    if _lzma is not None:
        candidates.append((2, _lzma.compress(
            data, format=_lzma.FORMAT_RAW,
            filters=[{"id": _lzma.FILTER_LZMA2, "preset": 6}],
        )))
    tag, blob = min(candidates, key=lambda item: len(item[1]))
    return bytes([tag]) + blob


def _decompress(data: bytes) -> bytes:
    if not data:
        raise ShareError("分享字符串内容为空。")
    tag, blob = data[0], data[1:]
    limit = MAX_JSON_BYTES + 1
    try:
        if tag == 0:
            dec = zlib.decompressobj()
            out = dec.decompress(blob, limit)
            complete = dec.eof
        elif tag == 1 and _bz2 is not None:
            dec = _bz2.BZ2Decompressor()
            out = dec.decompress(blob, max_length=limit)
            complete = dec.eof
        elif tag == 2 and _lzma is not None:
            dec = _lzma.LZMADecompressor(
                format=_lzma.FORMAT_RAW,
                filters=[{"id": _lzma.FILTER_LZMA2}],
            )
            out = dec.decompress(blob, max_length=limit)
            complete = dec.eof
        else:
            raise ShareError("这个分享字符串用了当前环境不支持的压缩算法。")
    except (zlib.error, OSError, EOFError, ValueError) as exc:
        raise ShareError("分享字符串的内容无法解压，可能复制不完整。") from exc
    if len(out) > MAX_JSON_BYTES or not complete:
        raise ShareError("分享字符串解出的配置过大或不完整，已拒绝导入。")
    return out


# -------------------------------------------------------------- 扰乱 / 字符表

def _expand(seed: bytes, size: int) -> bytes:
    """把种子扩展成任意长度的确定性 keystream。"""
    out = bytearray()
    counter = 0
    while len(out) < size:
        out.extend(hashlib.sha256(seed + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(out[:size])


def _order(ks: bytes, n: int) -> list[int]:
    """由 keystream 得到稳定的位置置换表（同一 checksum 必然得到同一张表）。"""
    return sorted(range(n), key=lambda i: ks[i * 4:i * 4 + 4])


def _scramble(blob: bytes, checksum: str) -> bytes:
    n = len(blob)
    seed = hashlib.sha256(_STREAM_SALT + checksum.encode("ascii")).digest()
    ks = _expand(seed, n * 5)
    xored = bytes(b ^ ks[i] ^ ((i * 37 + 11) & 0xFF) for i, b in enumerate(blob))
    return bytes(xored[j] for j in _order(ks[n:], n))


def _unscramble(scrambled: bytes, checksum: str) -> bytes:
    n = len(scrambled)
    seed = hashlib.sha256(_STREAM_SALT + checksum.encode("ascii")).digest()
    ks = _expand(seed, n * 5)
    xored = bytearray(n)
    for i, j in enumerate(_order(ks[n:], n)):
        xored[j] = scrambled[i]
    return bytes(xored[i] ^ ks[i] ^ ((i * 37 + 11) & 0xFF) for i in range(n))


def _to_digits(data: bytes) -> str:
    """自定义 83 进制：前面加 0x01 哨兵，保证前导零字节不丢。"""
    if len(data) > MAX_CIPHER_BYTES:
        raise ShareError("这份配置太大，不适合用分享字符串传递。")
    number = int.from_bytes(b"\x01" + data, "big")
    out: list[str] = []
    while number:
        number, digit = divmod(number, _BASE)
        out.append(ALPHABET[digit])
    return "".join(reversed(out))


def _from_digits(body: str) -> bytes:
    number = 0
    for ch in body:
        digit = _CHAR_INDEX.get(ch)
        if digit is None:
            raise ShareError("分享字符串里混入了非法字符。")
        number = number * _BASE + digit
    if not number:
        raise ShareError("分享字符串内容为空。")
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
    if raw[0] != 1:
        raise ShareError("分享字符串的编码已损坏。")
    return raw[1:]


# ------------------------------------------------------------------ v2 编解码

def _encode_v2(appid: str, config: dict) -> str:
    """不做字段校验地编码，供测试构造异常载荷；正常入口请用 encode_game。"""
    blob = _compress(_pack({"v": FORMAT_VERSION, "appid": appid, "config": config}))
    checksum = hashlib.sha256(_DIGEST_SALT + blob).hexdigest()[:8]
    return f"{PREFIX}.{checksum}.{_to_digits(_scramble(blob, checksum))}"


def _validate(appid: str, config) -> tuple[str, dict]:
    appid = str(appid or "").strip()
    if not appid.isdigit():
        raise ShareError("分享字符串里的 APPID 不合法。")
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


def _parse_v2(plain: bytes) -> tuple[str, dict]:
    envelope = _unpack(plain)
    if envelope.get("v") != FORMAT_VERSION:
        raise ShareError("分享字符串的版本不受支持，请用较新版本的程序生成。")
    return _validate(str(envelope.get("appid") or ""), envelope.get("config"))


def _decode_token_v2(checksum: str, body: str) -> tuple[str, dict]:
    # 先把「另一份：」「(完)」之类紧跟在密文后面的说明文字切掉：字符集里没有中文
    # 和这些标点。剩下的若还带纯字母数字的说明，再逐字回退找校验和吻合的边界。
    cut = len(body)
    for i, ch in enumerate(body):
        if ch not in _CHAR_INDEX:
            cut = i
            break
    body = body[:cut]
    if len(body) < 16:
        raise ShareError("分享字符串不完整（缺少校验位或内容），请重新复制。")
    if len(body) > MAX_CIPHER_BYTES * 2:
        raise ShareError("分享字符串过长，已拒绝导入。")

    last_error = "校验失败"
    for trim in range(0, min(97, len(body) - 15)):
        candidate = body[:len(body) - trim]
        try:
            scrambled = _from_digits(candidate)
            if len(scrambled) > MAX_CIPHER_BYTES:
                raise ShareError("分享字符串过大。")
            blob = _unscramble(scrambled, checksum)
        except ShareError as exc:
            last_error = str(exc)
            continue
        if hashlib.sha256(_DIGEST_SALT + blob).hexdigest()[:8] != checksum.lower():
            continue
        # 校验和已吻合，剩下的错误来自内容本身，不必再回退
        return _parse_v2(_decompress(blob))
    raise ShareError(f"分享字符串校验不通过（{last_error}），请重新复制完整内容。")


# --------------------------------------------------------- v1 只读兼容（旧串）

def _mask(data: bytes) -> bytes:
    """v1 的异或对合变换：``_mask(_mask(x)) == x``。"""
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


def _inflate(blob: bytes) -> bytes:
    try:
        dec = zlib.decompressobj()
        out = dec.decompress(blob, MAX_JSON_BYTES + 1)
    except zlib.error as exc:
        raise ShareError("分享字符串的内容无法解压，可能复制不完整。") from exc
    if not dec.eof or len(out) > MAX_JSON_BYTES:
        raise ShareError("分享字符串解出的配置过大或不完整，已拒绝导入。")
    return out


def _parse_envelope_v1(raw: bytes) -> tuple[str, dict]:
    try:
        envelope = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ShareError(f"分享字符串里的配置不是合法 JSON：{exc}") from exc
    if not isinstance(envelope, dict) or envelope.get("v") != FORMAT_VERSION_V1:
        raise ShareError("分享字符串的版本不受支持，请用较新版本的程序生成。")
    return _validate(str(envelope.get("appid") or ""), envelope.get("config"))


def _decode_token_v1(checksum: str, body: str) -> tuple[str, dict]:
    _B64_CHARS = set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    )
    cut = next((i for i, ch in enumerate(body) if ch not in _B64_CHARS), len(body))
    body = body[:cut]
    if len(body) < 16:
        raise ShareError("分享字符串不完整（缺少校验位或内容），请重新复制。")
    last_error = "校验失败"
    for trim in range(0, min(65, len(body) - 15)):
        candidate = body[:len(body) - trim]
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
        return _parse_envelope_v1(_inflate(packed[4:]))
    raise ShareError(f"分享字符串校验不通过（{last_error}），请重新复制完整内容。")


# ------------------------------------------------------------------ 对外 API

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
    # 校验会补上缺失的 appid；在副本上做，别悄悄改调用方手里的 dict
    config = copy.deepcopy(config)
    _validate(appid, config)
    return _encode_v2(appid, config)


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


def decode_share(text: str) -> list[tuple[str, dict]]:
    """从一段文本里抽出所有分享字符串 → ``[(appid, 配置 dict)]``。

    * 所有空白（换行、空格、聊天软件加的缩进）一律忽略；
    * 允许前后带说明文字、一次粘贴多段分享字符串（v1 / v2 混贴也行）；
    * 完全相同的 token 去重，避免重复导入时刷屏。
    """
    compact = "".join(str(text or "").split())
    if len(compact) > MAX_TEXT_CHARS:
        raise ShareError("粘贴的内容过长，已拒绝导入。")
    chunks = [
        chunk for chunk in _SPLIT_RE.split(compact)
        if chunk.startswith(PREFIX + ".") or chunk.startswith(PREFIX_V1 + ".")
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
        version, checksum, body = match.group(1), match.group(2), match.group(3)
        key = version + ":" + checksum.lower() + ":" + body
        if key in seen:
            continue
        seen.add(key)
        if version == PREFIX_V1:
            out.append(_decode_token_v1(checksum, body))
        else:
            out.append(_decode_token_v2(checksum, body))
    return out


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
