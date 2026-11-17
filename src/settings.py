"""程序设置（持久化到 <程序根>/settings.json）。

支持两类设置：
1. 内容模式：三档，切换后记住选择（默认一般向档）。
   general（绿「一般向」）：只显示一般向游戏，隐藏 R18 游戏与 R18 分类补丁；
   all    （黄「全部」）  ：显示全部游戏与全部补丁，不做任何内容过滤；
   r18    （红「R18 Only」）：只显示 R18 游戏，一般向游戏整款隐藏。
   R18 游戏自带的汉化 / 修复补丁在「全部」与「R18 Only」档都照常显示。
   `r18_mode` 是旧版双档设置的兼容字段，恒等于 content_mode == "r18"；
   新代码一律读 / 写 content_mode，旧 settings.json 只有 r18_mode 时会自动推导。
2. 网络代理：启用后所有联网下载（补丁包、游戏头图）都会经过指定代理；
   不启用则沿用系统网络设置。配置库同步也走同一套代理设置。
3. 配置库同步：**已永久停用**。配置只在每次 Release 时随安装包分发，
   客户端不再从仓库拉取；auto_sync_configs 仍读写 settings.json 以兼容旧配置，
   但一律不生效（详见下方 CONFIG_SYNC_PAUSED）。
4. 版本更新：启动时是否检查 Release 频道是否有新版本（auto_check_update，默认开启）；
   skipped_version 记录用户点过「跳过此版本」的版本号，同一个版本不再弹窗，直到出新的。
5. 界面语言：顶栏「简 / 繁」开关点过就落盘（language），下次启动沿用它；
   文件里还没有该字段时，按系统语言给初值（简体系统简体、港台系统繁体）。

代理类型：
- http   ：HTTP 代理  http://host:port
- socks5 ：SOCKS5 代理（含 socks5h:// 远程 DNS 解析，便于翻越地域限制）
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

SETTINGS_FILE = "settings.json"

# --------------------------------------------------------------- 功能开关
# 补丁库配置自 2026-11-15 起改为「随安装包分发」，不再从代码仓库远程同步：
# 仓库只保留 config/_template.json 模板，实际 <APPID>.json 只在每次 Release
# 的产物里出现。这样既避免公开仓库集中托管第三方补丁索引，也避免客户端
# 批量遍历仓库文件被平台风控判为滥用。
#
# 因此配置同步是**永久停用**，不是「维护期暂停」：
# 启动期不发起、设置里的勾选框禁用并说明原因、「立即同步配置」入口隐藏，
# 连 manual=True 的历史代码路径也一律不放行 —— 程序内不再有联网拉配置的可能。
# 用户的勾选状态仍原样留在 settings.json，只是不会生效。
# repo_sync 模块与下面两个常量保留，仅为兼容既有设置文件、历史数据与回归测试，
# 请勿把开关改回 False 来「恢复同步」：仓库里已经没有配置可拉了。
CONFIG_SYNC_PAUSED = True
CONFIG_SYNC_PAUSE_REASON = "配置随安装包分发，无需远程同步"


def config_sync_allowed(manual: bool = False, user_enabled: bool = True) -> bool:
    """配置同步已永久停用，任何调用都不允许发起网络请求。

    manual / user_enabled 形参保留以兼容旧调用方与历史测试，但不再影响结果：
    这是网络层的硬闸，而不是只把 UI 按钮藏起来的软闸。
    """
    return False


VALID_PROXY_TYPES = ("http", "socks5")

MODE_GENERAL = "general"
MODE_ALL = "all"
MODE_R18 = "r18"
VALID_CONTENT_MODES = (MODE_GENERAL, MODE_ALL, MODE_R18)
MODE_LABELS = {
    MODE_GENERAL: "一般向",
    MODE_ALL: "全部",
    MODE_R18: "R18 Only",
}

# 界面语言：简体 / 繁体（转换实现见 src/ui/i18n.py）
LANG_HANS = "zh-Hans"
LANG_HANT = "zh-Hant"
VALID_LANGUAGES = (LANG_HANS, LANG_HANT)
DEFAULT_LANGUAGE = LANG_HANS

# settings.json 里 language 除了标准标签，还允许这些写法：手改配置时写 zh-TW / 繁體
# 都很常见；旧版脚本或系统区域名（zh_TW）也会漏进来。凡是认得的都归一，
# 认不出的才回退默认值——否则「切了繁体、下次启动又变简体」正是被静默丢弃造成的。
_HANT_ALIASES = frozenset({
    "zh-hant", "zh-tw", "zh-hk", "zh-mo", "zh-hant-tw", "zh-hant-hk", "zh-hant-mo",
    "hant", "tw", "hk", "mo", "trad", "traditional", "繁體", "繁体", "正體", "正体",
})
_HANS_ALIASES = frozenset({
    "zh-hans", "zh-cn", "zh-sg", "zh-my", "hans", "cn", "sg", "simp", "simplified",
    "简体", "簡體",
})


def normalize_language(raw) -> Optional[str]:
    """把各种写法归一到 LANG_HANS / LANG_HANT；认不出返回 None。"""
    if raw is None:
        return None
    text = str(raw).strip().lower().replace("_", "-")
    if not text:
        return None
    if text in _HANT_ALIASES or text.startswith("zh-hant"):
        return LANG_HANT
    if text in _HANS_ALIASES or text.startswith("zh-hans"):
        return LANG_HANS
    return None


def detect_system_language() -> str:
    """首次启动（settings.json 里还没有 language）时按系统语言给个初值。

    只决定「用户还没表过态」时的默认值；一旦设置文件里有了 language，
    一律以文件为准（用户自己切过的那一档）。
    """
    if sys.platform == "win32":
        try:
            import ctypes

            langid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            # 直接按 MAKELANGID 的已知值判断，别去拆主/次语言位：
            # zh-TW 0x0404 / zh-HK 0x0C04 / zh-MO 0x1404 是繁体，
            # zh-CN 0x0804 / zh-SG 0x1004 是简体（简体中文的次语言位是 0x02，不是 0x01）
            if langid in (0x0404, 0x0C04, 0x1404):
                return LANG_HANT
            if langid in (0x0804, 0x1004) or (langid & 0x3FF) == 0x04:
                return LANG_HANS
        except Exception:          # 非 Windows NT 或 API 不可用，退回环境变量
            pass
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(key, "")
        if value:
            guess = normalize_language(value.split(".")[0].split("@")[0])
            if guess:
                return guess
    return DEFAULT_LANGUAGE


@dataclass
class Settings:
    # content_mode 为空表示「未指定」，__post_init__ 会按旧字段 r18_mode 推导
    content_mode: str = ""
    r18_mode: bool = False          # 旧版兼容字段（派生值），勿单独读写
    language: str = DEFAULT_LANGUAGE
    # 兼容字段：旧版「启动时自动补齐配置」。同步已永久停用，恒不生效，
    # 保留只是为了让老 settings.json 能正常读写、不丢用户其它设置。
    auto_sync_configs: bool = False
    # 启动时检查 Release 频道新版本；skipped_version 是用户明确跳过的版本
    auto_check_update: bool = True
    skipped_version: str = ""
    proxy_enabled: bool = False
    proxy_type: str = "http"
    proxy_host: str = ""
    proxy_port: int = 0
    # 优先用 aria2 引擎下载补丁包（断点续传 + 多连接提速）；关闭则走内置 requests 实现
    prefer_aria2: bool = True
    # 手动指定的 Steam 客户端目录；为空则自动探测。用于多版本共存、注册表指错、
    # 绿色版 / 非标准安装位置等场景。存的是本机绝对路径，随 settings.json 落盘。
    steam_dir: str = ""

    def __post_init__(self) -> None:
        if self.content_mode not in VALID_CONTENT_MODES:
            self.content_mode = MODE_R18 if self.r18_mode else MODE_GENERAL
        # 兼容字段始终跟随主字段，避免两份状态不一致
        self.r18_mode = self.content_mode == MODE_R18
        self.language = normalize_language(self.language) or DEFAULT_LANGUAGE

    def _is_type_valid(self) -> bool:
        return self.proxy_type in VALID_PROXY_TYPES

    def is_proxy_configured(self) -> bool:
        return bool(
            self.proxy_enabled
            and self._is_type_valid()
            and self.proxy_host.strip()
            and self.proxy_port > 0
        )

    def proxy_url(self) -> Optional[str]:
        """返回代理地址；未配置返回 None。

        HTTP  -> http://host:port
        SOCKS5 -> socks5h://host:port（远程解析 DNS）
        """
        if not self.is_proxy_configured():
            return None
        host = self.proxy_host.strip()
        if self.proxy_type == "socks5":
            return f"socks5h://{host}:{self.proxy_port}"
        return f"http://{host}:{self.proxy_port}"

    def proxies(self) -> dict:
        """构造 requests 用的 proxies 字典（http / https 都走同一个代理）。"""
        url = self.proxy_url()
        if not url:
            return {}
        return {"http": url, "https": url}

    def save(self, root: Path) -> None:
        path = Path(root) / SETTINGS_FILE
        path.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    @classmethod
    def load(cls, root: Path) -> "Settings":
        path = Path(root) / SETTINGS_FILE
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        raw_type = str(data.get("proxy_type", "http")).strip().lower()
        raw_mode = str(data.get("content_mode", "")).strip().lower()
        if raw_mode not in VALID_CONTENT_MODES:
            # 旧版 settings.json 只有 r18_mode，据此推导；也挡掉手写脏值
            raw_mode = MODE_R18 if bool(data.get("r18_mode", False)) else MODE_GENERAL
        raw_lang = data.get("language")
        if raw_lang is None or not str(raw_lang).strip():
            # 老 settings.json 没有这个字段：按系统语言给初值，
            # 用户点过顶栏开关后就会写成明确值，之后一律以文件为准
            raw_lang = detect_system_language()
        else:
            raw_lang = normalize_language(raw_lang) or DEFAULT_LANGUAGE
        return cls(
            content_mode=raw_mode,
            r18_mode=bool(data.get("r18_mode", False)),
            language=raw_lang,
            auto_sync_configs=bool(data.get("auto_sync_configs", False)),
            auto_check_update=bool(data.get("auto_check_update", True)),
            skipped_version=str(data.get("skipped_version", "")).strip(),
            proxy_enabled=bool(data.get("proxy_enabled", False)),
            proxy_type=raw_type if raw_type in VALID_PROXY_TYPES else "http",
            proxy_host=str(data.get("proxy_host", "")).strip(),
            proxy_port=int(data.get("proxy_port", 0) or 0),
            prefer_aria2=bool(data.get("prefer_aria2", True)),
            steam_dir=str(data.get("steam_dir", "")).strip(),
        )
