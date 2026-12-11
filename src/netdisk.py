"""非直链下载源处理：复制到剪贴板 + 用默认浏览器打开资源页面。

有些补丁不提供直链下载，只通过百度网盘等云盘、金山文档（kdocs.cn）、
论坛 / 资讯帖（如 codebay.in、keylol.com，真实下载藏在帖内的网盘）、
或需登录领取的官网补丁页分发（例如 072project.com 的免费 R18 补丁）。
Saikey Studios 的「Steam 去码补丁」也属于这一类：官网补丁页要在浏览器里
选语言、由站点脚本现场组装 ZIP 后才下载，没有长期有效的静态直链，
因此统一走「复制链接并打开下载页」+「选择文件并安装」的手动流程。
游民星空（gamersky）的补丁也是纯网盘分发，收录时已把详情页上的
「本地下载」通道解析成最终的网盘分享页写进配置，因此库里直接出现
夸克 / 城通 / 百度等网盘链接，与其它来源网盘的补丁走同一套逻辑。
城通的历史短域名（545c.com / 474b.com）里 `/file/` 路径只有老域名认；
2026-11-13 曾把这些链接改成 ctfile.com 的 /fs/，实测会报「页面地址无效」，
现已回滚到老域名，所以这里把 545c.com / 474b.com 与 ctfile.com 一并登记。
/f/ 分享的 ?p= 密码保留，不影响打开。
对这类链接，程序不尝试 HTTP 下载
（下载到的只是网页），而是：
  1. 把完整链接（含提取码）复制到剪贴板；
  2. 用默认浏览器打开该资源页面（网盘分享页 / 官网下载页 / 文档页）。

用户手动把补丁包下载到本地后，点「选择文件并安装」选中它，
程序会移动到 downloads/<APPID>/ 归档并继续安装。

Archive.org 的条目页也登记在这里，用于「复制链接并打开下载页」这个手动入口；
但它的条目页可由 archiveorg.resolve_direct_urls() 自动解析成真实直链，
因此 models.PatchEntry.is_netdisk 会把它排除，主流程走自动下载。
"""
from __future__ import annotations

import os
import subprocess
from typing import Callable
from urllib.parse import urlparse

LogFn = Callable[[str], None]

# 已知「非直链下载源」-> 界面显示名。
# 程序统一用默认浏览器打开资源页面（即链接本身），不再拉起任何网盘客户端。
PROVIDERS = {
    "codebay.in": {"name": "CodeBay 汉化"},
    "keylol.com": {"name": "其乐 Keylol"},
    "072project.com": {"name": "072 Project 官网"},
    "saikeystudios.com": {"name": "Saikey Studios 官网"},
    "archive.org": {"name": "Internet Archive"},
    "kdocs.cn": {"name": "金山文档"},
    "pan.baidu.com": {"name": "百度网盘"},
    "yun.baidu.com": {"name": "百度网盘"},
    "www.aliyundrive.com": {"name": "阿里云盘"},
    "aliyundrive.com": {"name": "阿里云盘"},
    "pan.quark.cn": {"name": "夸克网盘"},
    "cloud.189.cn": {"name": "天翼云盘"},
    "ctfile.com": {"name": "城通网盘"},
    # 老域名仍需保留：/file/ 路径改成 ctfile.com 的 /fs/ 会报「页面地址无效」
    "545c.com": {"name": "城通网盘"},
    "474b.com": {"name": "城通网盘"},
}


def classify_url(url: str) -> tuple[str, str | None]:
    """判断链接类型：返回 ("netdisk", provider_key) 或 ("web", None)。

    这里的 "netdisk" 泛指「需手动下载的非直链来源」，除云盘外也包含
    需要登录领取的官网补丁页（如 072project.com）。
    """
    if not url:
        return ("web", None)
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return ("web", None)
    # 去掉可能的端口
    host = host.split(":")[0]
    for domain, _provider in PROVIDERS.items():
        if host == domain or host.endswith("." + domain):
            return ("netdisk", domain)
    return ("web", None)


def provider_name(url: str) -> str:
    kind, key = classify_url(url)
    if kind == "netdisk":
        return PROVIDERS.get(key, {}).get("name", "下载源")
    return ""


def copy_to_clipboard(text: str) -> bool:
    """把文本写入系统剪贴板，优先用 Qt，回退到 Windows 原生方案。"""
    # 1) Qt（GUI 主线程中可用，打包后也是主路径）
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            cb = app.clipboard()
            if cb is not None:
                cb.setText(text)
                return True
    except Exception:
        pass

    # 2) PowerShell（Windows）
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "$Input | Set-Clipboard"],
            input=text.encode("utf-16-le"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
            check=False,
        )
        if proc.returncode == 0:
            return True
    except Exception:
        pass

    # 3) clip.exe 兜底
    try:
        proc = subprocess.Popen(
            ["clip"], stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        proc.communicate(input=text.encode("utf-8"), timeout=8)
        return True
    except Exception:
        pass

    return False


def open_resource_page(url: str, log: LogFn) -> bool:
    """用默认浏览器打开下载来源的资源页面（网盘分享页 / 官网下载页 / 文档页）。"""
    _kind, key = classify_url(url)
    provider = PROVIDERS.get(key or "", {}) if key else {}
    name = provider.get("name", "下载源")
    log(f"正在用默认浏览器打开{name}资源页面 …")
    try:
        os.startfile(url)  # type: ignore[attr-defined]  # Windows 默认浏览器打开资源页面
        log("✓ 已打开资源页面，请在页面里挑一个下载入口取回补丁包")
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"[提醒] 打开资源页面失败：{exc}")
        return False


def handle_netdisk(url: str, log_cb: LogFn | None = None) -> dict:
    """处理一个非直链下载源：复制链接 + 打开资源页面。返回状态字典。"""
    log = log_cb or (lambda _m: None)
    kind, key = classify_url(url)
    provider = PROVIDERS.get(key or "", {}) if key else {}
    name = provider.get("name", "下载源") if kind == "netdisk" else "下载源"

    if kind != "netdisk" or not url:
        log("这不是一个可识别的下载来源链接，已忽略。")
        return {"ok": False, "provider": name, "clipboard": False, "launched": False}

    log(f"这是「{name}」链接，正在复制到剪贴板 …")
    clip_ok = copy_to_clipboard(url)
    if clip_ok:
        log("✓ 下载链接已复制到剪贴板")
    else:
        log("[提醒] 无法写入剪贴板，请手动复制下方链接")

    log(f"正在打开{name} …")
    launched = open_resource_page(url, log)

    return {"ok": True, "provider": name, "clipboard": clip_ok, "launched": launched}
