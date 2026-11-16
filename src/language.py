"""游戏语言探测与 R18 补丁语言比对。

R18 补丁往往是按语言分别发布的（日文原版 / 英化 / 中文化），装错版本会白装：
文本对不上、缺字，甚至整个补丁不生效。安装前先读一次「游戏当前语言」，
与补丁声明的适用语言比一比，不一致就交给用户决定。

游戏语言取自 Steam 自己记录的位置（按可信度排序）：
  1. ``appmanifest_<APPID>.acf`` 里的 ``UserConfig.language`` / ``MountedConfig.language``
     —— 用户在客户端「属性 → 语言」里选过什么就记什么，最贴近「当前语言」；
  2. ``userdata/<账号>/config/localconfig.vdf`` 里的
     ``Software/Valve/Steam/apps/<APPID>/Language``（老版本客户端 / 部分游戏）。
两处都读不到时返回空串，调用方应视为「无法核对」而不是「不一致」。

本模块只用标准库，不依赖 Qt，Windows / SteamOS 共用（路径访问一律 try/except
OSError：Linux 上 root 挂载的游戏库可能在读文件时才暴露 EACCES）。
"""
from __future__ import annotations

import re
from pathlib import Path

# Steam 语言代码 → 中文名（与客户端「语言」下拉一致，靠前的更常用）
LANGUAGE_LABELS: dict[str, str] = {
    "schinese": "简体中文",
    "tchinese": "繁体中文",
    "english": "英语",
    "japanese": "日语",
    "koreana": "韩语",
    "russian": "俄语",
    "spanish": "西班牙语",
    "latam": "拉丁美洲西班牙语",
    "french": "法语",
    "german": "德语",
    "italian": "意大利语",
    "portuguese": "葡萄牙语",
    "brazilian": "巴西葡萄牙语",
    "polish": "波兰语",
    "turkish": "土耳其语",
    "thai": "泰语",
    "vietnamese": "越南语",
    "ukrainian": "乌克兰语",
    "czech": "捷克语",
    "dutch": "荷兰语",
    "hungarian": "匈牙利语",
    "romanian": "罗马尼亚语",
    "swedish": "瑞典语",
    "danish": "丹麦语",
    "finnish": "芬兰语",
    "norwegian": "挪威语",
    "greek": "希腊语",
    "bulgarian": "保加利亚语",
    "arabic": "阿拉伯语",
    "indonesian": "印尼语",
}

# 配置作者可能写的别名（全小写、去空格）。只收常见写法，避免误判。
_ALIASES: dict[str, str] = {
    # 简体中文
    "zh": "schinese", "zh-cn": "schinese", "zh_cn": "schinese", "zhcn": "schinese",
    "chs": "schinese", "sc": "schinese", "cn": "schinese", "simp": "schinese",
    "simplified": "schinese", "简体": "schinese", "简中": "schinese",
    "简体中文": "schinese", "中文": "schinese", "chinese": "schinese",
    # 繁体中文
    "zh-tw": "tchinese", "zh_tw": "tchinese", "zhtw": "tchinese", "zh-hk": "tchinese",
    "cht": "tchinese", "tc": "tchinese", "trad": "tchinese", "traditional": "tchinese",
    "繁體": "tchinese", "繁体": "tchinese", "繁中": "tchinese", "繁體中文": "tchinese",
    "繁体中文": "tchinese",
    # 日文
    "ja": "japanese", "jp": "japanese", "jpn": "japanese", "日": "japanese",
    "日文": "japanese", "日语": "japanese", "日語": "japanese", "日本語": "japanese",
    # 英文
    "en": "english", "eng": "english", "英文": "english", "英语": "english",
    "英語": "english",
    # 韩文
    "ko": "koreana", "kr": "koreana", "kor": "koreana", "韩文": "koreana",
    "韩语": "koreana", "韓文": "koreana", "韓語": "koreana",
}

# 表示「不限语言 / 与原版一致」的写法：不参与比对
_UNRESTRICTED = {"", "any", "all", "none", "multi", "*", "不限", "全部", "多语言",
                 "multilanguage", "multilingual"}

_TOKEN_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')


def normalize_language(raw: str) -> str:
    """把各种写法归一到 Steam 语言代码；无法识别时返回空串。"""
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    if text in _UNRESTRICTED:
        return ""
    if text in LANGUAGE_LABELS:
        return text
    compact = re.sub(r"[\s_]+", "-", text)
    for candidate in (text, compact, compact.replace("-", "")):
        if candidate in _ALIASES:
            return _ALIASES[candidate]
    # 形如 "japanese (uncensored)" / "简体中文（无码）"：取首个词再试一次
    head = re.split(r"[\s(/（,，、+-]", text, maxsplit=1)[0]
    if head and head != text:
        return _ALIASES.get(head, head if head in LANGUAGE_LABELS else "")
    return ""


def language_label(raw: str) -> str:
    """给界面用的中文名；识别不了就原样显示配置里写的值。"""
    text = str(raw or "").strip()
    code = normalize_language(text)
    if code:
        return LANGUAGE_LABELS.get(code, code)
    return text


# ------------------------------------------------------------------ VDF 解析

def _unescape(value: str) -> str:
    return value.replace(r"\\", "\\").replace(r"\"", '"').replace(r"\n", "\n")


def parse_vdf(text: str) -> dict:
    """极简 VDF 解析：只处理「"key" "value"」与嵌套花括号，够读 acf / vdf。"""
    root: dict = {}
    stack: list[dict] = [root]
    key: str | None = None
    for match in _TOKEN_RE.finditer(text):
        quoted, brace = match.group(1), match.group(2)
        if brace == "{":
            node: dict = {}
            if key is not None:
                stack[-1][key] = node
                key = None
            stack.append(node)
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = _unescape(quoted)
        else:
            stack[-1][key] = _unescape(quoted)
            key = None
    return root


def _pick(mapping: dict, *names: str) -> dict:
    """大小写不敏感地取子节点（VDF 的键名大小写并不完全统一）。"""
    if not isinstance(mapping, dict):
        return {}
    lowered = {str(k).lower(): v for k, v in mapping.items()}
    for name in names:
        value = lowered.get(name.lower())
        if isinstance(value, dict):
            return value
    return {}


def _pick_str(mapping: dict, *names: str) -> str:
    if not isinstance(mapping, dict):
        return ""
    lowered = {str(k).lower(): v for k, v in mapping.items()}
    for name in names:
        value = lowered.get(name.lower())
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _find_block(node: dict, name: str, depth: int = 0) -> dict:
    """在浅层里找名为 name 的子块（localconfig 外面常套一层 UserLocalConfigStore）。"""
    if not isinstance(node, dict) or depth > 3:
        return {}
    found = _pick(node, name)
    if found:
        return found
    for value in node.values():
        if isinstance(value, dict):
            found = _find_block(value, name, depth + 1)
            if found:
                return found
    return {}


def manifest_language(text: str) -> str:
    """从 appmanifest_<APPID>.acf 文本里取用户设定的游戏语言。"""
    root = parse_vdf(text)
    state = _pick(root, "AppState") or root
    for block_name in ("UserConfig", "MountedConfig"):
        block = _pick(state, block_name)
        code = normalize_language(_pick_str(block, "language"))
        if code:
            return code
    # 兜底：任何位置的 language 字段
    return normalize_language(_pick_str(state, "language"))


def local_config_language(text: str, appid: str) -> str:
    """从 userdata/<账号>/config/localconfig.vdf 文本里取该游戏的界面语言。"""
    root = parse_vdf(text)
    steam = _find_block(_find_block(root, "Software"), "Valve")
    steam = _find_block(steam, "Steam") or steam
    apps = _pick(steam, "apps")
    app = _pick(apps, str(appid))
    return normalize_language(_pick_str(app, "Language", "language"))


# ------------------------------------------------------------------ 探测入口

def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""          # 不存在 / 无权限 / 正在写入，一律当读不到


def detect_game_language(
    appid: str,
    libraries=(),
    steam_path: Path | str | None = None,
    override: str = "",
) -> str:
    """返回游戏当前语言代码（Steam 写法），读不到返回空串。

    override 是配置里手工声明的游戏语言（``"language": "japanese"``），
    非 Steam 安装 / 清单里没有语言字段时可用来兜底。
    """
    explicit = normalize_language(override)
    if explicit:
        return explicit
    appid = str(appid or "").strip()
    if not appid:
        return ""

    for lib in libraries or ():
        text = _read_text(Path(lib) / "steamapps" / f"appmanifest_{appid}.acf")
        if not text:
            continue
        code = manifest_language(text)
        if code:
            return code

    steam_roots: list[Path] = []
    if steam_path:
        steam_roots.append(Path(steam_path))
    for lib in libraries or ():
        path = Path(lib)
        if path not in steam_roots:
            steam_roots.append(path)

    for root in steam_roots:
        userdata = root / "userdata"
        try:
            accounts = sorted(userdata.iterdir())
        except OSError:
            continue
        for account in accounts:
            text = _read_text(account / "config" / "localconfig.vdf")
            if not text:
                continue
            code = local_config_language(text, appid)
            if code:
                return code
    return ""
