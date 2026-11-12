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
3. 配置库同步：启动时是否从 GitHub 仓库补齐本地缺失的 config/<APPID>.json
   （auto_sync_configs，默认开启；只补缺，不覆盖已有文件）。
4. 版本更新：启动时是否检查 Release 频道是否有新版本（auto_check_update，默认开启）；
   skipped_version 记录用户点过「跳过此版本」的版本号，同一个版本不再弹窗，直到出新的。

代理类型：
- http   ：HTTP 代理  http://host:port
- socks5 ：SOCKS5 代理（含 socks5h:// 远程 DNS 解析，便于翻越地域限制）
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

SETTINGS_FILE = "settings.json"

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


@dataclass
class Settings:
    # content_mode 为空表示「未指定」，__post_init__ 会按旧字段 r18_mode 推导
    content_mode: str = ""
    r18_mode: bool = False          # 旧版兼容字段（派生值），勿单独读写
    language: str = DEFAULT_LANGUAGE
    # 启动时自动从 GitHub 仓库补齐本地缺失的配置（只补缺，不覆盖已有文件）
    auto_sync_configs: bool = True
    # 启动时检查 Release 频道新版本；skipped_version 是用户明确跳过的版本
    auto_check_update: bool = True
    skipped_version: str = ""
    proxy_enabled: bool = False
    proxy_type: str = "http"
    proxy_host: str = ""
    proxy_port: int = 0
    # 优先用 aria2 引擎下载补丁包（断点续传 + 多连接提速）；关闭则走内置 requests 实现
    prefer_aria2: bool = True

    def __post_init__(self) -> None:
        if self.content_mode not in VALID_CONTENT_MODES:
            self.content_mode = MODE_R18 if self.r18_mode else MODE_GENERAL
        # 兼容字段始终跟随主字段，避免两份状态不一致
        self.r18_mode = self.content_mode == MODE_R18
        if self.language not in VALID_LANGUAGES:
            self.language = DEFAULT_LANGUAGE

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
        raw_lang = str(data.get("language", DEFAULT_LANGUAGE)).strip()
        if raw_lang not in VALID_LANGUAGES:
            raw_lang = DEFAULT_LANGUAGE
        return cls(
            content_mode=raw_mode,
            r18_mode=bool(data.get("r18_mode", False)),
            language=raw_lang,
            auto_sync_configs=bool(data.get("auto_sync_configs", True)),
            auto_check_update=bool(data.get("auto_check_update", True)),
            skipped_version=str(data.get("skipped_version", "")).strip(),
            proxy_enabled=bool(data.get("proxy_enabled", False)),
            proxy_type=raw_type if raw_type in VALID_PROXY_TYPES else "http",
            proxy_host=str(data.get("proxy_host", "")).strip(),
            proxy_port=int(data.get("proxy_port", 0) or 0),
            prefer_aria2=bool(data.get("prefer_aria2", True)),
        )
