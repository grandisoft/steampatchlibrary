"""统一解析「这次下载实际要走哪个代理」。

背景（v1.1.3 的回归）：Windows 上开着代理软件时，系统会登记 HTTP/HTTPS 代理
（注册表 ProxyEnable / ProxyServer）。浏览器与 requests（``trust_env=True``）
都会自动沿用，所以旧版纯 requests 的下载器"什么都不用配"也能下。

v1.1.3 换成 aria2 优先后，aria2c **不读系统设置**，只认 ``--all-proxy`` 或
http_proxy / https_proxy 环境变量；而 GUI 由 explorer 启动时没有这些变量，
于是「设置里不填代理」在 aria2 上等于纯直连，GitHub Releases 这类站点就下不动，
用户只能回设置里手填代理。

这里把系统代理显式读出来交给 aria2，行为与旧版对齐：**程序设置优先，没配就
沿用系统代理，都没有才直连**。
"""
from __future__ import annotations

import os


def _normalize(value: object) -> str:
    """把注册表/环境变量里的 "127.0.0.1:7890" 补成带 scheme 的 URL。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    return text


def system_proxies() -> dict:
    """读系统代理，返回 {"http": …, "https": …}；读不到返回 {}。"""
    pairs: dict[str, str] = {}

    raw: dict = {}
    try:
        from urllib.request import getproxies

        raw = getproxies() or {}
    except Exception:  # noqa: BLE001 - 读不到就当没有，绝不因此让下载失败
        raw = {}

    for scheme in ("http", "https"):
        value = _normalize(raw.get(scheme) or raw.get("all") or "")
        if value:
            pairs[scheme] = value

    if not pairs:
        # 兜底：少数启动方式 read 不到注册表，再看环境变量
        for scheme, names in (
            ("http", ("http_proxy", "HTTP_PROXY")),
            ("https", ("https_proxy", "HTTPS_PROXY")),
        ):
            for name in names:
                value = _normalize(os.environ.get(name))
                if value:
                    pairs[scheme] = value
                    break

    if pairs:
        pairs.setdefault("http", pairs["https"])
        pairs.setdefault("https", pairs["http"])
    return pairs


def effective(configured: dict | None) -> dict:
    """设置里配了就用配置；没配沿用系统代理；都没有返回 {}（直连）。"""
    if configured:
        return dict(configured)
    return system_proxies()


def describe(proxies: dict | None) -> str:
    """取一个用于日志展示的代理地址。"""
    if not proxies:
        return ""
    return proxies.get("https") or proxies.get("http") or ""


#: GitHub 直链的加速镜像前缀（实测国内直连可用，按顺序尝试）
GITHUB_MIRROR_PREFIXES = ("https://gh-proxy.com/",)


def mirror_urls(url: str) -> list[str]:
    """给 GitHub 直链生成镜像地址；不是 GitHub 地址就返回空列表。

    GitHub Releases 的下载在部分网络下会被重置/限速。历史配置里仍有大量
    GitHub 直链，失败时用镜像兜一层；仓库已迁 GitLab，新链接不是 GitHub 域名，
    本函数会原样返回空列表，不会误套镜像。
    """
    text = (url or "").strip()
    if not text.startswith(("http://", "https://")) or "github.com/" not in text:
        return []
    out: list[str] = []
    for prefix in GITHUB_MIRROR_PREFIXES:
        candidate = prefix + text
        if candidate not in out:
            out.append(candidate)
    return out
