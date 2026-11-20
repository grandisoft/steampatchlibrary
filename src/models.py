"""数据模型：一个 APPID 一份配置，配置里包含若干补丁条目。"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# 官方仓库：来自该来源的下载项统一打上「认证标识」（绿底白勾）。
# 2026-11 起主仓库迁到 GitLab，但历史配置里仍有大量 github.com/wknet1988 链接，
# 两个域必须并列识别，否则旧补丁会平白丢掉官方徽标。
OFFICIAL_HOSTS = ("github.com", "gitlab.com")
OFFICIAL_OWNER = "wknet1988"
# 兼容旧引用（外部脚本 / 旧测试可能按名字取）
OFFICIAL_GITHUB_HOST = "github.com"
OFFICIAL_GITHUB_OWNER = OFFICIAL_OWNER
CERTIFIED_LABEL = "官方认证"
VENDOR_LABEL = "厂商认证"

# 认证档位
CERT_OFFICIAL = "official"  # 绿底白勾：Grandisoft 官方仓库 / 配置 verified
CERT_VENDOR = "vendor"      # 蓝底白勾：游戏厂商官网 / 官方下载域
CERT_KINDS = (CERT_OFFICIAL, CERT_VENDOR)

# 厂商官方下载域名 → 厂商名。命中任一地址即判定为「厂商认证」。
# 网盘（pan.baidu.com / drive.google.com）不算厂商来源，需配置里显式 cert: vendor；
# 厂商官网补丁页（如 072project.com、saikeystudios.com）即使需要手动下载，也按官网识别为厂商认证。
VENDOR_HOSTS = {
    "download.akaerocore.com": "akaeroCore",
    "akaerocore.com": "akaeroCore",
    "kaguraserver.com": "Kagura Games",
    "kagurachan.com": "Kagura Games",
    "kaguragamespatch.com": "Kagura Games",
    "072project.com": "072 Project",
    "saikeystudios.com": "Saikey Studios",
}

# 可能需要代理网络才能访问 / 下载的海外来源域名（命中即自动打地球徽标）。
# 用于提示用户：直连可能失败，需挂代理后访问或下载。
PROXY_HOSTS = {
    "drive.google.com", "googleusercontent.com",   # Google Drive
    "mega.nz", "mega.co.nz",                        # MEGA
    "pcloud.com",                                  # pCloud
    "mediafire.com",                               # MediaFire
    "dropbox.com", "dropboxusercontent.com",        # Dropbox
    "1drv.ms", "onedrive.live.com", "onedrive.com",  # OneDrive
    "archive.org",                                 # Internet Archive
}


class PatchType(str, Enum):
    """补丁的分发形式。"""

    ARCHIVE = "archive"      # 压缩包：程序可直接解压到游戏目录
    INSTALLER = "installer"  # 安装包：下载后交给用户运行安装向导

    @property
    def label(self) -> str:
        return "压缩包 · 直装" if self is PatchType.ARCHIVE else "安装包 · 手动执行"


def _truthy(value: Any) -> bool:
    """宽松布尔解析：true / "true" / 1 / "yes" 都算真，"false"、"0"、空算假。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return False


class PatchCategory(str, Enum):
    """补丁的内容分类，仅用于界面分组与筛选，不影响安装流程。"""

    LANGUAGE = "language"  # 语言包 / 汉化
    R18 = "r18"            # 成人内容补丁
    OTHER = "other"        # 其他（修复、MOD、增强等）

    @property
    def label(self) -> str:
        return {
            PatchCategory.LANGUAGE: "语言包",
            PatchCategory.R18: "R18 包",
            PatchCategory.OTHER: "其他补丁",
        }[self]

    @property
    def color(self) -> str:
        return {
            PatchCategory.LANGUAGE: "#66c0f4",
            PatchCategory.R18: "#c96a8b",
            PatchCategory.OTHER: "#a3a3a3",
        }[self]


class PatchState(str, Enum):
    IDLE = "idle"
    DOWNLOADING = "downloading"
    INSTALLING = "installing"
    WAITING_USER = "waiting_user"  # 安装包已就绪，等待用户执行
    DONE = "done"
    ERROR = "error"


@dataclass
class PatchEntry:
    """单个补丁条目。"""

    id: str
    name: str
    url: str = ""
    local_file: str = ""             # 本地补丁包路径，勾选「复用」时优先使用
    type: PatchType = PatchType.ARCHIVE
    category: PatchCategory = PatchCategory.OTHER
    version: str = ""
    description: str = ""
    # 补丁适用的游戏语言（Steam 代码，如 japanese / schinese）。空 = 不限定。
    # 装补丁前会拿它跟「游戏当前语言」比对，不一致就弹窗让用户确认。
    language: str = ""
    # 是否强制核对语言：R18 补丁默认核对；其它分类（如日文原版游戏的汉化包）
    # 需在配置里写 requireLanguage: true 才会拦截。
    require_language: bool = False
    target: str = ""                 # 相对游戏根目录的解压/安装目标，空 = 根目录
    # 安装时重命名包内文件：{"包内相对路径": "新相对路径"}。
    # 用于「下载后要改名才生效」的补丁（如 romen - wmc.cpk → romen.cpk）；
    # 目标路径同样做 Zip Slip 校验，不许逃出 target。
    rename: dict[str, str] = field(default_factory=dict)
    archive_format: str = "auto"     # auto | zip | 7z | rar
    sha256: str = ""                 # 可选，下载后校验
    strip_root: bool = True          # 剥离压缩包内唯一的顶层目录
    backup: bool = True              # 覆盖前备份原文件
    run_args: str = ""               # installer 的启动参数
    post_note: str = ""              # 安装完成后的额外提示（如「请再运行 install.cmd」）
    enabled: bool = True
    verified: bool = False           # 配置里显式声明的「官方认证」（绿勾）
    cert: str = ""                   # 配置里显式指定认证档位：official / vendor / none
    needs_proxy: bool = False       # 该补丁的下载源可能需要代理网络（手动标记，显示地球徽标）
    alt_urls: list[str] = field(default_factory=list)  # 备用下载地址（主 url 失败按顺序回退）
    # 分卷压缩包的各卷地址（按顺序，含首卷）。超过 1 卷时程序逐卷下载后自动合并，
    # 用户只需点一次「下载并安装」；url 与 parts[0] 保持一致。
    parts: list[str] = field(default_factory=list)
    game: "GameConfig | None" = field(default=None, repr=False)

    # 运行时状态（不写入配置文件）
    state: PatchState = field(default=PatchState.IDLE, repr=False)
    progress: int = field(default=0, repr=False)
    message: str = field(default="", repr=False)

    @property
    def has_local(self) -> bool:
        return bool(self.local_file)

    @property
    def is_archive_item(self) -> bool:
        """url 是否为 Archive.org 条目页（可自动解析出真实补丁包直链）。"""
        from .archiveorg import is_archive_item
        return is_archive_item(self.url) is not None

    @property
    def is_netdisk(self) -> bool:
        """是否为「需手动下载的非直链来源」（云盘链接 / 需登录领取的官网补丁页）。

        这类链接不直连下载：复制链接并打开来源，用户手动取得补丁包后用 localFile 安装。
        Archive.org 的条目页能自动解析直链、单文件直链更能直接下载，两者都不算
        非直链来源（但仍在 PROVIDERS 里登记了「打开下载页」这个手动入口）。
        """
        from .netdisk import classify_url
        kind, key = classify_url(self.url)
        if kind == "netdisk" and key == "archive.org":
            return False
        return kind == "netdisk"

    @property
    def source_label(self) -> str:
        from .netdisk import classify_url, PROVIDERS
        kind, key = classify_url(self.url)
        if key == "archive.org":
            return "Archive.org"
        if kind == "netdisk":
            return PROVIDERS.get(key, {}).get("name", "下载源")
        return "本地文件 · 可复用" if self.has_local else "网络下载"

    @property
    def is_official(self) -> bool:
        """补丁是否来自官方仓库（github.com 或 gitlab.com 的 wknet1988）。"""
        if not self.url:
            return False
        try:
            parsed = urlparse(self.url)
        except ValueError:
            return False
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.netloc or "").lower()
        if not any(host == h or host.endswith("." + h) for h in OFFICIAL_HOSTS):
            return False
        segments = [s for s in parsed.path.split("/") if s]
        return bool(segments) and segments[0].lower() == OFFICIAL_OWNER

    @property
    def all_urls(self) -> list[str]:
        """所有可用下载地址：主 url 在前，alt_urls 依次在后，过滤空值与重复。"""
        out: list[str] = []
        for u in [self.url, *self.alt_urls]:
            u = (u or "").strip()
            if u and u not in out:
                out.append(u)
        return out

    @property
    def is_multipart(self) -> bool:
        """是否为分卷压缩包（parts 里列了 2 卷以上）。"""
        return len(self.parts) > 1

    @property
    def vendor_name(self) -> str:
        """从下载地址识别厂商名；识别不到返回空串。"""
        for u in self.all_urls:
            try:
                host = (urlparse(u).netloc or "").lower()
            except ValueError:
                continue
            for domain, label in VENDOR_HOSTS.items():
                if host == domain or host.endswith("." + domain):
                    return label
        return ""

    @property
    def cert_kind(self) -> str:
        """认证档位：official（绿勾）/ vendor（蓝勾）/ 空串（无标识）。

        优先级：配置里显式 cert（含 none 关闭）> verified > 官方仓库 > 厂商官方域名。
        """
        if self.cert == "none":
            return ""
        if self.cert in CERT_KINDS:
            return self.cert
        if self.verified or self.is_official:
            return CERT_OFFICIAL
        if self.vendor_name:
            return CERT_VENDOR
        return ""

    @property
    def is_certified(self) -> bool:
        return bool(self.cert_kind)

    @property
    def certified_label(self) -> str:
        return VENDOR_LABEL if self.cert_kind == CERT_VENDOR else CERTIFIED_LABEL

    @property
    def proxy_recommended(self) -> bool:
        """该补丁的下载源是否可能需要代理网络（地球徽标）。

        命中其一即为 True：
          1. 配置里显式 needsProxy: true（如 CodeBay 帖子，真实下载在海外网盘）；
          2. 任一下载地址命中已知海外来源域名（Google Drive / MEGA / pCloud /
             MediaFire / Dropbox / OneDrive / Archive.org 等）。
        """
        if self.needs_proxy:
            return True
        for u in self.all_urls:
            try:
                host = (urlparse(u).netloc or "").lower()
            except ValueError:
                continue
            if host in PROXY_HOSTS or any(
                host == h or host.endswith("." + h) for h in PROXY_HOSTS
            ):
                return True
        return False

    @classmethod
    def from_dict(cls, raw: dict[str, Any], index: int) -> "PatchEntry":
        raw_type = str(raw.get("type", "archive")).strip().lower()
        raw_cat = str(raw.get("category", "other")).strip().lower()
        # 兼容一些常见别名
        type_alias = {"zip": "archive", "compressed": "archive", "exe": "installer",
                      "setup": "installer", "manual": "installer"}
        cat_alias = {"lang": "language", "chinese": "language", "汉化": "language",
                     "adult": "r18", "nsfw": "r18"}
        raw_type = type_alias.get(raw_type, raw_type)
        raw_cat = cat_alias.get(raw_cat, raw_cat)

        try:
            ptype = PatchType(raw_type)
        except ValueError as exc:
            raise ValueError(f"type 只能是 archive 或 installer（收到 {raw_type!r}）") from exc
        try:
            pcat = PatchCategory(raw_cat)
        except ValueError as exc:
            raise ValueError(f"category 只能是 language / r18 / other（收到 {raw_cat!r}）") from exc

        pid = str(raw.get("id") or f"patch-{index + 1}").strip()
        name = str(raw.get("name") or pid).strip()
        url = str(raw.get("url") or "").strip()
        # 本地补丁包路径，兼容几种常见别名
        local_file = ""
        for key in ("localFile", "localPath", "local", "file", "path"):
            value = raw.get(key)
            if value:
                local_file = str(value).strip()
                break
        # 分卷压缩包：parts 按顺序列出各卷地址，首卷即主地址
        parts_raw = raw.get("parts")
        parts: list[str] = []
        if isinstance(parts_raw, str):
            parts_raw = [parts_raw]
        if isinstance(parts_raw, (list, tuple)):
            for item in parts_raw:
                if not isinstance(item, str):
                    continue
                s = item.strip()
                if not s:
                    continue
                if not s.lower().startswith(("http://", "https://")):
                    raise ValueError("parts 中的每一项都必须是 http/https 地址")
                if s not in parts:
                    parts.append(s)
        if parts:
            if not url:
                # 只写 parts 时首卷即主地址
                url = parts[0]
            elif url not in parts:
                # 主地址没写进 parts 时补到最前，避免首卷被漏下
                parts.insert(0, url)
        if not url and not local_file:
            raise ValueError("url 与 localFile 至少要填一个")
        if url and not url.lower().startswith(("http://", "https://")):
            raise ValueError("url 必须是 http/https 地址")
        if local_file and local_file.lower().startswith(("http://", "https://")):
            raise ValueError("localFile 必须是本地路径，网络地址请填到 url")

        # 备用下载地址（与主 url 同内容、不同镜像）：altUrls / mirrors / alt / fallbacks
        alt_raw = raw.get("altUrls", raw.get("mirrors", raw.get("alt", raw.get("fallbacks"))))
        alt_urls: list[str] = []
        if isinstance(alt_raw, str):
            alt_raw = [alt_raw]
        if isinstance(alt_raw, (list, tuple)):
            for item in alt_raw:
                if not isinstance(item, str):
                    continue
                s = item.strip()
                if not s:
                    continue
                if not s.lower().startswith(("http://", "https://")):
                    raise ValueError("altUrls 中的每一项都必须是 http/https 地址")
                if s not in alt_urls:
                    alt_urls.append(s)

        target = str(raw.get("target") or "").strip().lstrip("/\\")
        if Path(target).is_absolute() or ".." in Path(target).parts:
            raise ValueError("target 必须是游戏目录内的相对路径，且不能包含 ..")

        # 安装时重命名：{"包内相对路径": "新相对路径"}，两边都必须是安全相对路径。
        rename: dict[str, str] = {}
        rename_raw = raw.get("rename")
        if isinstance(rename_raw, dict):
            for old, new in rename_raw.items():
                if not isinstance(old, str) or not isinstance(new, str):
                    continue
                old_s = old.strip().replace("\\", "/").lstrip("/")
                new_s = new.strip().replace("\\", "/").lstrip("/")
                if not old_s or not new_s:
                    continue
                if (".." in Path(old_s).parts or Path(old_s).is_absolute()
                        or ".." in Path(new_s).parts or Path(new_s).is_absolute()):
                    raise ValueError("rename 的源/目标必须是安全相对路径，不能包含 .. 或绝对路径")
                rename[old_s] = new_s

        # 认证档位：cert: official / vendor / none；也兼容 vendor: true 简写
        cert = str(raw.get("cert") or "").strip().lower()
        if not cert and raw.get("vendor") in (True, "true", "vendor", 1):
            cert = CERT_VENDOR
        if cert not in (*CERT_KINDS, "none", ""):
            cert = ""

        # 可能需要代理网络才能下载：needsProxy / proxy
        needs_proxy = bool(raw.get("needsProxy", raw.get("proxy", False)))

        return cls(
            id=pid,
            name=name,
            url=url,
            local_file=local_file,
            type=ptype,
            category=pcat,
            version=str(raw.get("version") or "").strip(),
            description=str(raw.get("description") or "").strip(),
            language=str(raw.get("language") or raw.get("lang") or "").strip(),
            require_language=_truthy(
                raw.get("requireLanguage", raw.get("languageStrict"))),
            target=target,
            rename=rename,
            archive_format=str(raw.get("archiveFormat") or "auto").strip().lower(),
            sha256=str(raw.get("sha256") or "").strip().lower(),
            strip_root=bool(raw.get("stripRoot", True)),
            backup=bool(raw.get("backup", True)),
            run_args=str(raw.get("runArgs") or "").strip(),
            post_note=str(raw.get("postNote") or "").strip(),
            enabled=bool(raw.get("enabled", True)),
            verified=bool(raw.get("verified", False)),
            cert=cert,
            needs_proxy=needs_proxy,
            alt_urls=alt_urls,
            parts=parts,
        )


@dataclass
class GameConfig:
    """一个 APPID 对应一个配置文件。"""

    appid: str
    name: str
    header_url: str = ""
    install_dir: str = ""     # 可选：手工指定游戏目录（支持绝对路径）
    notes: str = ""
    r18: bool = False         # 游戏本体为 R18 内容：一般向档隐藏，另两档可见
    # 手工声明的游戏语言（Steam 代码）。Steam 清单里读不到语言时用它兜底，
    # 例如非 Steam 安装、或 appmanifest 没有 UserConfig 字段。
    language: str = ""
    patches: list[PatchEntry] = field(default_factory=list)
    source_file: Path | None = field(default=None, repr=False)
    load_error: str = field(default="", repr=False)

    @property
    def display_name(self) -> str:
        return self.name or f"APPID {self.appid}"

    @property
    def enabled_patches(self) -> list[PatchEntry]:
        return [p for p in self.patches if p.enabled]

    @property
    def is_r18_game(self) -> bool:
        """R18 游戏：配置显式标记，或整款游戏只提供 R18 补丁。

        一般向档整款隐藏；「全部」与「R18 Only」档都显示。
        注意与补丁的 category 区分：R18 游戏的汉化补丁仍是 language 分类，
        在这两档下照常可见、可安装。
        """
        if self.r18:
            return True
        return bool(self.patches) and all(
            p.category is PatchCategory.R18 for p in self.patches
        )

    @property
    def is_official(self) -> bool:
        """游戏内是否存在来自官方仓库（wknet1988）的补丁。"""
        return any(p.is_official for p in self.patches)

    @property
    def official_patch_count(self) -> int:
        """带「官方认证」（Grandisoft 官方仓库 / 配置 verified）的补丁数。

        列表排序用：官方提供的补丁排在整库最前（见 main_window._apply_game_order）。
        """
        return sum(1 for p in self.patches if p.cert_kind == CERT_OFFICIAL)

    @property
    def is_certified(self) -> bool:
        """游戏内是否存在带认证标识的补丁。"""
        return any(p.is_certified for p in self.patches)

    @classmethod
    def from_dict(cls, raw: dict[str, Any], source: Path) -> "GameConfig":
        appid = str(raw.get("appid") or source.stem).strip()
        if not appid.isdigit():
            raise ValueError(f"文件名/APPID 必须是纯数字（收到 {appid!r}）")

        name = str(raw.get("name") or "").strip()
        header = str(raw.get("header") or "").strip()
        if not header:
            header = (f"https://cdn.cloudflare.steamstatic.com/"
                      f"steam/apps/{appid}/header.jpg")

        patches: list[PatchEntry] = []
        raw_patches = raw.get("patches")
        if raw_patches is None:
            raw_patches = []
        if not isinstance(raw_patches, list):
            raise ValueError("patches 必须是数组")
        for i, item in enumerate(raw_patches):
            if not isinstance(item, dict):
                raise ValueError(f"patches[{i}] 必须是对象")
            try:
                patches.append(PatchEntry.from_dict(item, i))
            except ValueError as exc:
                raise ValueError(f"patches[{i}] ({item.get('name', '?')}): {exc}") from exc

        # 游戏级成人标记，兼容 r18 / adult / nsfw 三种写法
        r18 = any(
            raw.get(key) is True
            or str(raw.get(key) or "").strip().lower() in ("true", "1", "yes")
            for key in ("r18", "adult", "nsfw")
        )

        game = cls(
            appid=appid,
            name=name,
            header_url=header,
            install_dir=str(raw.get("installDir") or "").strip(),
            notes=str(raw.get("notes") or "").strip(),
            r18=r18,
            language=str(raw.get("language") or raw.get("gameLanguage") or "").strip(),
            patches=patches,
            source_file=source,
        )
        for patch in patches:
            patch.game = game
        return game


@dataclass
class LoadReport:
    """一次配置扫描的结果，便于在界面上提示用户。"""

    games: list[GameConfig] = field(default_factory=list)
    errors: list[tuple[Path, str]] = field(default_factory=list)
