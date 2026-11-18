"""主窗口：模仿 Steam 客户端布局 —— 左侧游戏库列表，右侧头图详情与安装操作。"""
from __future__ import annotations

import bisect
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..config_store import ConfigStore
from ..header_sources import (
    LEVEL_LOCAL, LEVEL_STEAM, LEVEL_STEAMDB, LEVEL_THIRD, header_plan,
)
from ..installer import InstallError, launch_installer, list_backups, restore_backup
from ..models import GameConfig, LoadReport, PatchCategory, PatchEntry, PatchState
from ..settings import (
    CONFIG_SYNC_PAUSED, CONFIG_SYNC_PAUSE_REASON, LANG_HANS, LANG_HANT,
    MODE_ALL, MODE_GENERAL, MODE_R18, VALID_CONTENT_MODES,
    VALID_LANGUAGES, Settings, config_sync_allowed,
)
from .. import __version__, config_bundle, config_share, language, steam, updater
from .help_text import CONFIG_HELP
from .icons import app_icon, import_icon, share_icon
from .theme import ACCENT, CARD, TEXT_MUTED
from .about import AboutDialog
from .add_local_dialog import AddLocalDialog
from .i18n import install as install_i18n, set_language as set_ui_language
from .settings_dialog import SettingsDialog
from .share_dialog import ImportShareDialog, ShareConfigDialog
from .update_dialog import UpdateDialog, UpdateProgressDialog
from .widgets import (
    ContentModeSwitch, GameItemWidget, HeaderLabel, LangSwitch, PatchCard,
    make_library_refresh_button, make_steam_logo_label,
)
from .workers import (
    HeaderLoader, PatchWorker, RepoSyncWorker, UpdateCheckWorker, UpdateDownloadWorker,
)

HEADER_W, HEADER_H = 460, 215
HEADER_ROW_H = 62            # GameItemWidget 的固定行高，用于估算可视区域
HEADER_PREFETCH_ROWS = 3     # 视口上下各多预取几行，滚动时不出现空白缩略图

# 列表懒加载：启动时只建前 20 项，10 秒后再按批补齐其余（1710 项全建一次要几秒，
# 而这部分工作首屏根本用不到）。用户搜索 / 主动重新扫描时一次性建全。
INITIAL_LIST_ITEMS = 20      # 首屏建项数
LIST_RESUME_DELAY_MS = 10_000   # 启动后多久开始补剩余项
LIST_GROW_CHUNK = 60         # 每批补几项
LIST_GROW_INTERVAL_MS = 30   # 批间隔
SEARCH_DEBOUNCE_MS = 180     # 搜索框停手多久后才真正过滤（中文输入法逐字上屏更明显）


class SteamPatchWindow(QMainWindow):
    def __init__(self, root: Path):
        super().__init__()
        self.root = Path(root)
        self.config_dir = self.root / "config"
        self.downloads_root = self.root / "downloads"   # 补丁包归档，按 APPID 分子目录
        self.cache_root = self.root / "cache"           # 仅头图与临时解压目录
        self.backups_root = self.root / "backups"
        self.store = ConfigStore(self.config_dir)
        self.downloads_root.mkdir(parents=True, exist_ok=True)
        (self.cache_root / "headers").mkdir(parents=True, exist_ok=True)
        (self.cache_root / "tmp").mkdir(parents=True, exist_ok=True)
        self._migrated_count = self._migrate_legacy_downloads()

        self.games: list[GameConfig] = []
        self.items: dict[str, GameItemWidget] = {}
        self.cards: dict[str, PatchCard] = {}
        self.current_appid: str = ""
        self.steam_info = steam.SteamInfo(None, [])
        self._worker: PatchWorker | None = None
        self._header_loader: HeaderLoader | None = None
        self._repo_sync: RepoSyncWorker | None = None   # 启动时的配置库同步线程
        self._update_checker: UpdateCheckWorker | None = None    # 版本检查线程
        self._update_dl: UpdateDownloadWorker | None = None      # 更新包下载线程
        self._exiting_for_update = False                         # 为更新而退出，跳过确认框
        self._header_sources: dict[str, str] = {}   # appid -> 实际生效的头图来源级别
        self._header_log_snapshot = ""              # 懒加载每轮空闲都会汇总，去重后再写日志
        self._queue: list[PatchEntry] = []
        self._queue_total = 0
        # 列表懒加载状态：_list_built 是已建的「前缀长度」，_built_indices 记录已建项在
        # self.games 里的下标（有序），用于把跳建的项插到正确位置；_list_timer 是补齐定时器
        self._list_built = 0
        self._built_indices: list[int] = []
        self._list_timer: QTimer | None = None
        # 搜索框防抖：Deck 等低性能设备上每敲一字就全量重扫 2758 款 + 建控件，
        # 会把 UI 线程占满，表现为假死、输入法候选框也弹不出来。
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(SEARCH_DEBOUNCE_MS)
        self._search_timer.timeout.connect(self._apply_debounced_search)
        # appid -> 用于搜索的小写字符串；配置重载 / 内容档切换时整体失效
        self._search_cache: dict[str, str] = {}
        self._search_cache_mode: str = ""
        self._growth_rearmed = False               # showEvent 里是否已按显示时刻重排补齐计时
        self._game_index: dict[str, int] = {}      # appid -> 在 self.games 里的下标
        self._filter_cat: str = "all"
        self._busy = False
        # 内容模式：general（绿）/ all（黄）/ r18（红），三档状态持久化到 settings.json
        _saved = Settings.load(self.root)
        self._content_mode: str = _saved.content_mode
        self._language: str = _saved.language
        # 简繁转换钩子必须在任何 setText / setWindowTitle 之前装好（install 幂等）
        install_i18n(self._language)

        # 窗口标题栏（系统顶部边框）：名称末尾单独署上出品方
        self.setWindowTitle("SteamPatchLibrary · 补丁库 by Grandisoft")
        self.resize(1200, 780)
        self.setMinimumSize(1000, 640)
        window_icon = app_icon(self.root)
        if not window_icon.isNull():
            self.setWindowIcon(window_icon)
        self.setStyleSheet(self._qss())

        self._build_ui()
        # 开了自动同步就不再塞示例配置：仓库里有真实配置，示例只会占着 APPID
        self._auto_sync_enabled = _saved.auto_sync_configs
        self.reload_configurations(initial=True, allow_samples=not self._auto_sync_enabled)
        self._auto_update_enabled = _saved.auto_check_update
        self._announce_applied_update()
        self._schedule_auto_sync()
        self._schedule_update_check()

    def _migrate_legacy_downloads(self) -> int:
        """把旧版 cache/downloads/<APPID>/<补丁ID>/ 迁移到 downloads/<APPID>/。"""
        legacy = self.cache_root / "downloads"
        if not legacy.exists():
            return 0
        moved = 0
        for src in legacy.rglob("*"):
            if not src.is_file():
                continue
            parts = src.relative_to(legacy).parts
            appid = parts[0] if parts and parts[0].isdigit() else "unknown"
            dest_dir = self.downloads_root / appid
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / src.name
            if dest.exists() and dest.stat().st_size == src.stat().st_size:
                continue
            if dest.exists():
                prefix = parts[1] if len(parts) > 2 else "old"
                dest = dest_dir / f"{prefix}_{src.name}"
            try:
                shutil.move(str(src), str(dest))
                moved += 1
            except OSError:
                continue
        shutil.rmtree(legacy, ignore_errors=True)
        return moved

    # ------------------------------------------------------------------ UI
    def _qss(self) -> str:
        from .theme import QSS
        return QSS + f"""
        QComboBox {{
            background-color: #101822; border: 1px solid #2a3d50; border-radius: 3px;
            padding: 5px 10px; color: {TEXT_MUTED}; min-width: 110px;
        }}
        QComboBox:hover {{ border-color: {ACCENT}; }}
        QComboBox::drop-down {{ border: none; width: 18px; }}
        QComboBox QAbstractItemView {{
            background-color: {CARD}; color: #ffffff;
            selection-background-color: #3b6383; border: 1px solid #3f6585;
        }}
        """

    def _build_ui(self) -> None:
        root = QWidget(self)
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_topbar())

        splitter = QSplitter(Qt.Horizontal, self)
        splitter.setHandleWidth(1)
        splitter.setStyleSheet("QSplitter::handle { background: #0e1218; }")
        splitter.addWidget(self._build_sidebar())
        splitter.addWidget(self._build_detail())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 880])
        outer.addWidget(splitter, 1)

    def _build_topbar(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName("topbar")
        bar.setFixedHeight(58)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(18, 0, 18, 0)
        layout.setSpacing(12)
        layout.setAlignment(Qt.AlignVCenter)

        steam_logo = make_steam_logo_label(bar, size=26)
        steam_logo.setObjectName("steamLogo")
        layout.addWidget(steam_logo)
        brand = QLabel("PATCH LIBRARY", bar)
        brand.setObjectName("brand")
        layout.addWidget(brand)
        layout.addSpacing(18)

        self.steam_status = self._fit_label(QLabel("正在检测 Steam …", bar))
        self.steam_status.setObjectName("steamStatus")
        layout.addWidget(self.steam_status, 1)

        # 顶栏只留「📥 / 设置 / 关于」：配置说明、目录、本地添加、重新扫描
        # 全部收进设置对话框的「工具与目录」分组，避免顶栏一排按钮越堆越长。
        # 「📥」用于粘贴别人分享的配置字符串；设置左侧再塞一个 50x22 的
        # 简繁小开关，切换走本地字表，不联网。
        self.lang_switch = LangSwitch(self._language, bar)
        self.lang_switch.languageChanged.connect(self._on_language_changed)
        layout.addWidget(self.lang_switch, 0, Qt.AlignVCenter)

        self.btn_add_share = QPushButton(bar)
        self.btn_add_share.setObjectName("topAddButton")
        # 纯白 📥：托盘图标由矢量绘制，不依赖系统 Emoji 字体（彩色位图染不白）
        self.btn_add_share.setIcon(import_icon(18))
        self.btn_add_share.setIconSize(QSize(18, 18))
        self.btn_add_share.setToolTip("📥 导入配置：粘贴朋友发来的分享字符串")
        self.btn_add_share.setAccessibleName("导入配置")
        self.btn_add_share.setCursor(Qt.PointingHandCursor)
        self.btn_add_share.clicked.connect(self._import_share_string)
        layout.addWidget(self.btn_add_share, 0, Qt.AlignVCenter)

        btn_settings = QPushButton("设置", bar)
        btn_settings.setObjectName("topButton")
        btn_settings.setToolTip("代理设置、配置说明、目录与重扫等工具入口")
        btn_settings.clicked.connect(self._show_settings)
        layout.addWidget(btn_settings)

        btn_about = QPushButton("关于", bar)
        btn_about.setObjectName("topButton")
        btn_about.clicked.connect(self._show_about)
        layout.addWidget(btn_about)
        return bar

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget(self)
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(280)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        title_row = QHBoxLayout()
        # 三档开关比原来的两档宽，收紧标题行内边距，保证 280px 侧栏里不挤压
        title_row.setContentsMargins(10, 14, 10, 8)
        title_row.setSpacing(6)
        title = QLabel("游戏库", sidebar)
        title.setObjectName("sectionTitle")
        title_row.addWidget(title)
        # 小刷新按钮紧贴标题，放在 stretch 之前，不挤压右侧三档开关
        self.btn_library_refresh = make_library_refresh_button(sidebar)
        self.btn_library_refresh.clicked.connect(self._refresh_library)
        title_row.addWidget(self.btn_library_refresh, 0, Qt.AlignVCenter)
        title_row.addStretch(1)

        self.mode_switch = ContentModeSwitch(self._content_mode, sidebar)
        self.mode_switch.modeChanged.connect(self._on_mode_changed)
        title_row.addWidget(self.mode_switch, 0, Qt.AlignVCenter)

        self.library_count = QLabel("0 款", sidebar)
        self.library_count.setObjectName("sectionTitle")
        title_row.addWidget(self.library_count)
        layout.addLayout(title_row)

        from PySide6.QtWidgets import QLineEdit
        self.search_box = QLineEdit(sidebar)
        self.search_box.setObjectName("searchBox")
        self.search_box.setPlaceholderText("搜索游戏名 / APPID / 补丁类型 …")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._on_search_text_changed)
        search_row = QHBoxLayout()
        search_row.setContentsMargins(12, 0, 12, 10)
        search_row.addWidget(self.search_box)
        layout.addLayout(search_row)

        scroll = QScrollArea(sidebar)
        scroll.setObjectName("gameScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.game_scroll = scroll
        # 头图懒加载：滚动时立刻重排后台任务队列，新进入视口的游戏排到最前
        scroll.verticalScrollBar().valueChanged.connect(
            lambda _value: self._load_visible_headers()
        )
        self.list_host = QWidget(scroll)
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch(1)
        scroll.setWidget(self.list_host)
        layout.addWidget(scroll, 1)

        footer = QLabel("配置文件：config/<APPID>.json", sidebar)
        footer.setObjectName("sectionTitle")
        footer.setContentsMargins(14, 10, 14, 12)
        layout.addWidget(footer)
        return sidebar

    def _build_detail(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { border: none; background: #1b2838; }")

        pane = QWidget(scroll)
        pane.setObjectName("detailPane")
        # 内容宽度跟随视口，绝不让长文本把右侧区域撑出窗口
        pane.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        pane.setMinimumWidth(0)
        self.detail_layout = QVBoxLayout(pane)
        self.detail_layout.setContentsMargins(26, 22, 26, 22)
        self.detail_layout.setSpacing(16)
        scroll.setWidget(pane)
        self.detail_pane = pane

        # ---- 头图 + 概览 ----
        hero = QHBoxLayout()
        hero.setSpacing(20)
        self.header_label = HeaderLabel(HEADER_W, HEADER_H, "", "", pane)
        self.header_label.setStyleSheet("border-radius:3px; border:1px solid #2a3d50;")
        hero.addWidget(self.header_label, 0, Qt.AlignTop)

        info = QVBoxLayout()
        info.setSpacing(7)
        self.detail_title = self._fit_label(QLabel("请从左侧选择一个游戏", pane))
        self.detail_title.setObjectName("detailTitle")
        info.addWidget(self.detail_title)

        self.detail_sub = self._fit_label(QLabel("", pane))
        self.detail_sub.setObjectName("detailSub")
        info.addWidget(self.detail_sub)

        self.path_label = self._fit_label(QLabel("", pane))
        self.path_label.setObjectName("detailPath")
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.addWidget(self.path_label)

        self.path_status = QLabel("", pane)
        self.path_status.setObjectName("pathBad")
        info.addWidget(self.path_status)

        info.addSpacing(6)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.btn_install_all = QPushButton("安装全部补丁", pane)
        self.btn_install_all.setObjectName("installButton")
        self.btn_install_all.setMinimumHeight(40)
        self.btn_install_all.clicked.connect(self._install_all)
        actions.addWidget(self.btn_install_all)

        self.btn_open_game = QPushButton("打开目录", pane)
        self.btn_open_game.setObjectName("secondaryButton")
        self.btn_open_game.clicked.connect(self._open_game_dir)
        actions.addWidget(self.btn_open_game)

        self.btn_share_game = QPushButton(pane)
        self.btn_share_game.setObjectName("shareButton")
        self.btn_share_game.setIcon(share_icon(22))
        self.btn_share_game.setIconSize(QSize(22, 22))
        self.btn_share_game.setToolTip("📤 分享配置")
        self.btn_share_game.setAccessibleName("分享配置")
        self.btn_share_game.setCursor(Qt.PointingHandCursor)
        self.btn_share_game.clicked.connect(
            lambda _=False: self._share_game(self.current_appid)
        )
        actions.addWidget(self.btn_share_game)
        actions.addStretch(1)
        info.addLayout(actions)

        self.chk_cache = QCheckBox("复用本地 / 已下载的补丁包", pane)
        self.chk_cache.setChecked(True)
        self.chk_cache.setToolTip(
            "勾选：优先使用配置里的 localFile 本地补丁包（完全跳过下载），"
            "其次复用 downloads/<APPID>/ 里已下载的副本。\n"
            "取消勾选：忽略本地文件与已有副本，强制从 url 重新下载。"
        )
        info.addWidget(self.chk_cache)
        info.addStretch(1)
        hero.addLayout(info, 1)
        self.detail_layout.addLayout(hero)

        self.detail_layout.addWidget(self._divider())

        # ---- 补丁列表 ----
        patch_head = QHBoxLayout()
        patch_head.setSpacing(12)
        pt = QLabel("可用补丁", pane)
        pt.setObjectName("groupTitle")
        patch_head.addWidget(pt)
        self.patch_count = QLabel("", pane)
        self.patch_count.setObjectName("gameMeta")
        patch_head.addWidget(self.patch_count)
        patch_head.addStretch(1)

        self.cat_filter = QComboBox(pane)
        self._sync_cat_filter()   # 一般向档下不出现「R18 包」选项
        self.cat_filter.currentIndexChanged.connect(self._on_filter_changed)
        patch_head.addWidget(self.cat_filter)
        self.detail_layout.addLayout(patch_head)

        self.patch_host = QWidget(pane)
        self.patch_layout = QVBoxLayout(self.patch_host)
        self.patch_layout.setContentsMargins(0, 0, 0, 0)
        self.patch_layout.setSpacing(9)
        self.detail_layout.addWidget(self.patch_host)

        # ---- 进度 ----
        progress_box = QVBoxLayout()
        progress_box.setSpacing(6)
        progress_row = QHBoxLayout()
        self.progress_label = QLabel("就绪", pane)
        self.progress_label.setObjectName("gameMeta")
        progress_row.addWidget(self.progress_label, 1)
        self.btn_cancel = QPushButton("取消当前任务", pane)
        self.btn_cancel.setObjectName("secondaryButton")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_current)
        progress_row.addWidget(self.btn_cancel)
        progress_box.addLayout(progress_row)

        self.progress_bar = QProgressBar(pane)
        self.progress_bar.setObjectName("mainProgress")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        progress_box.addWidget(self.progress_bar)
        self.detail_layout.addLayout(progress_box)

        # ---- 日志 ----
        log_head = QHBoxLayout()
        log_title = QLabel("运行日志", pane)
        log_title.setObjectName("groupTitle")
        log_head.addWidget(log_title)
        log_head.addStretch(1)
        btn_clear = QPushButton("清空", pane)
        btn_clear.setObjectName("smallButton")
        btn_clear.clicked.connect(lambda: self.log_view.clear())
        log_head.addWidget(btn_clear)
        self.detail_layout.addLayout(log_head)

        self.log_view = QTextEdit(pane)
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(140)
        self.detail_layout.addWidget(self.log_view)
        self.detail_layout.addStretch(1)
        return scroll

    @staticmethod
    def _fit_label(label: QLabel) -> QLabel:
        """长文本标签不参与横向宽度计算，避免撑破右侧滚动区域。"""
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        label.setMinimumWidth(0)
        return label

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame()
        line.setObjectName("divider")
        line.setFrameShape(QFrame.HLine)
        line.setFixedHeight(1)
        return line

    # ------------------------------------------------------------- 配置加载
    def _refresh_library(self) -> None:
        """游戏库标题旁的小刷新按钮：重新扫描 config/ 并给出日志反馈。

        与设置里「重新扫描游戏库」走同一条加载流程（含列表重建、头图候选链重置），
        只是入口更小、更贴近游戏库本身。
        """
        if self._busy:
            QMessageBox.information(self, "正在安装", "请等待当前补丁任务结束后再刷新游戏库。")
            return
        self.reload_configurations()
        self.log(f"[游戏库] 已重新扫描 config/：共 {len(self.games)} 款游戏。")

    # --------------------------------------------------------- 配置库同步
    def _schedule_auto_sync(self) -> None:
        """启动后稍等一下再同步：先把窗口画出来、首屏头图跑起来，再占带宽下配置。"""
        # 配置已改为随安装包分发：任何情况下都不再从代码仓库拉取。
        if CONFIG_SYNC_PAUSED:
            self.log(
                f"[配置同步] 配置同步已停用（{CONFIG_SYNC_PAUSE_REASON}），"
                "启动期不拉取配置；程序内的手动同步入口也已隐藏。"
            )
            return
        if not config_sync_allowed(user_enabled=self._auto_sync_enabled):
            self.log("[配置同步] 设置里已关闭「启动时自动同步」，跳过。")
            return
        QTimer.singleShot(1200, lambda: self._start_repo_sync(manual=False))

    def _start_repo_sync(self, manual: bool = False) -> None:
        """后台跑一次「补齐本地缺失配置」（历史入口，现已永久停用）。

        manual=True 曾由设置里的按钮触发；配置改为随安装包分发后按钮已隐藏，
        这里保留接线只为兼容旧调用，实际由 config_sync_allowed 一律挡下。
        """
        # 双保险：配置同步已永久停用，自动与手动入口都统一挡在这里（网络层硬闸）。
        if not config_sync_allowed(manual=manual):
            self.log(f"[配置同步] 已停用（{CONFIG_SYNC_PAUSE_REASON}），跳过。")
            return
        worker = self._repo_sync
        if worker is not None and worker.isRunning():
            self.log("[配置同步] 正在同步中，请稍候 …")
            return
        if self._busy and not manual:
            # 安装任务期间不抢带宽，也不去动 config/（改完还得刷新游戏库）
            self.log("[配置同步] 当前有安装任务，跳过本次自动同步。")
            return
        if worker is not None:
            # 上一轮的线程对象用完就回收，避免反复手动同步堆积 QThread
            worker.deleteLater()
        new_worker = RepoSyncWorker(
            self.config_dir, proxies=Settings.load(self.root).proxies(), parent=self
        )
        new_worker.log.connect(self.log)
        new_worker.progress.connect(self._on_repo_sync_progress)
        new_worker.done.connect(self._on_repo_sync_done)
        self._repo_sync = new_worker
        self.log("[配置同步] 正在检查仓库里本地缺失的配置 …")
        new_worker.start()

    def _on_repo_sync_progress(self, done: int, total: int) -> None:
        if total <= 0:
            return
        step = max(1, total // 4)
        if done >= total or done % step == 0:
            self.log(f"[配置同步] 已下载 {done}/{total} 份 …")

    def _on_repo_sync_done(self, ok: bool, message: str, fetched: list) -> None:
        self.log(f"[配置同步] {message}")
        if fetched and not self._busy:
            self.reload_configurations()
            self.log(f"[配置同步] 已重新扫描 config/：共 {len(self.games)} 款游戏。")
        elif fetched:
            self.log("[配置同步] 当前有安装任务，稍后点游戏库标题旁的刷新按钮即可看到新配置。")
        elif not ok and not self.games:
            # 仓库连不上又本地没配置：退回旧行为，写几份示例配置撑住界面
            created = self.store.create_sample_files()
            if created:
                self.log(
                    f"[配置同步] 仓库不可用，已生成 {len(created)} 份示例配置；"
                    "可稍后在设置里点「立即同步配置」重试。"
                )
                self.reload_configurations()

    # ------------------------------------------------------------ 版本更新
    def _announce_applied_update(self) -> None:
        """自我更新重启后打一行日志，让用户确认确实换到新版本了。"""
        applied = updater.consume_marker(self.root)
        if applied:
            self.log(f"[更新] 已更新到 v{applied.get('version') or '?'}（当前版本 v{__version__}）。")

    def _schedule_update_check(self) -> None:
        """启动后错开配置同步：先让界面和头图跑起来，再查版本。"""
        if not self._auto_update_enabled:
            self.log("[更新] 设置里已关闭「启动时检查更新」，跳过。")
            return
        QTimer.singleShot(2600, lambda: self._check_updates(manual=False))

    def _check_updates(self, manual: bool = False) -> None:
        worker = self._update_checker
        if worker is not None and worker.isRunning():
            if manual:
                self.log("[更新] 正在检查中，请稍候 …")
            return
        if worker is not None:
            worker.deleteLater()
        new_worker = UpdateCheckWorker(Settings.load(self.root).proxies(), parent=self,
                                      local=self._local_update_version())
        new_worker.log.connect(self.log)
        new_worker.done.connect(
            lambda ok, info, source, msg: self._on_update_check_done(ok, info, source, msg, manual)
        )
        self._update_checker = new_worker
        if manual:
            self.log("[更新] 正在检查 Release 频道 …")
        new_worker.start()

    def _local_update_version(self) -> str:
        """本机用于比较的版本号。

        程序版本 + 已应用的仅配置包版本取较新的那个：仅配置包不升版本号，
        只看 ``__version__`` 会让同一个 fix 每次启动都提示一遍。
        """
        return updater.max_version(__version__, updater.read_config_version(self.root))

    def _on_update_check_done(self, ok: bool, info, source: str, message: str,
                              manual: bool) -> None:
        if not ok:
            self.log(f"[更新] 检查失败：{message}")
            if manual:
                QMessageBox.warning(
                    self, "检查更新",
                    f"无法获取版本信息：{message}\n\n"
                    f"可稍后再试，或直接访问发布页：\n{updater.PAGE_URL}",
                )
            return
        if info is None:
            text = message or "仓库还没有发布任何版本。"
            self.log(f"[更新] {text}")
            if manual:
                QMessageBox.information(self, "检查更新", text)
            return
        local = self._local_update_version()
        detail = "" if local == __version__ else f"，配置已到 v{local}"
        self.log(f"[更新] 最新版本 v{info.version}（来源 {source}），当前 v{__version__}{detail}。")
        kind = updater.update_kind(info, local)
        if not kind:
            # 只有「本机能用」才提示：别平台的包、跨主版本的仅配置包都不打扰用户
            if not updater.is_newer(info.version, local):
                if manual:
                    QMessageBox.information(self, "检查更新", f"已是最新版本 v{local}。")
                return
            reason = updater.not_applicable_reason(info, updater.current_platform(), local)
            self.log(f"[更新] 远端 v{info.version} {reason}，不提示升级。")
            if manual:
                QMessageBox.information(
                    self, "检查更新",
                    f"远端 v{info.version} {reason}，暂不提示升级。",
                )
            return
        if kind == "config":
            self.log("[更新] 这次是仅配置包（只更新配置库，不替换程序、不需要重启）。")
        if not manual:
            skipped = Settings.load(self.root).skipped_version
            if skipped and skipped == info.version:
                self.log(f"[更新] v{info.version} 已被跳过，等更高版本再提示。")
                return
        self._prompt_update(info)

    def _prompt_update(self, info) -> None:
        """弹更新提示：立即更新 / 稍后提醒 / 跳过此版本 / 打开发布页。"""
        dialog = UpdateDialog(info, self)
        dialog.exec()
        if dialog.choice == "skip":
            current = Settings.load(self.root)
            current.skipped_version = info.version
            current.save(self.root)
            self.log(f"[更新] 已跳过 v{info.version}，出现更高版本时再提示。")
            return
        if dialog.choice != "update":
            self.log(f"[更新] 已推迟提示（v{info.version}），下次启动会再检查。")
            return
        self._start_update_download(info)

    def _start_update_download(self, info) -> None:
        # 仅配置包只写配置目录，Linux / 目录形态也能就地应用；完整包才需要换 exe
        if info.is_config_only:
            ok, reason = updater.can_apply_config_only()
        else:
            ok, reason = updater.can_self_update()
        if not ok:
            self.log(f"[更新] {reason}")
            QMessageBox.information(
                self, "无法自动更新",
                f"{reason}\n\n请在发布页手动下载 v{info.version}。",
            )
            QDesktopServices.openUrl(QUrl(info.page_url or updater.PAGE_URL))
            return
        if not info.has_asset:
            label = updater.platform_label()
            self.log(f"[更新] v{info.version} 没有适用于 {label} 的安装包。")
            QMessageBox.information(
                self, "该版本暂无本平台安装包",
                f"v{info.version} 没有发布适用于 {label} 的安装包"
                f"（可能只发布了其它平台）。\n\n"
                "可以到发布页看看，或稍后再试。",
            )
            QDesktopServices.openUrl(QUrl(info.page_url or updater.PAGE_URL))
            return
        if self._busy:
            QMessageBox.information(self, "正在安装补丁", "请等当前补丁任务结束后再更新程序。")
            return
        exe = updater.current_exe()
        workdir = updater.make_update_dir()
        if info.is_config_only:
            target = workdir / info.asset_name
        else:
            target = workdir / (exe.name if exe else "SteamPatchLibrary.exe")
        worker = UpdateDownloadWorker(
            info, target, proxies=Settings.load(self.root).proxies(), parent=self
        )
        progress = UpdateProgressDialog(info, self)
        worker.log.connect(self.log)
        worker.progress.connect(progress.set_progress)
        worker.done.connect(
            lambda ok_, msg, path: self._on_update_downloaded(ok_, msg, path, info, progress)
        )
        progress.btn_cancel.clicked.connect(worker.cancel)
        self._update_dl = worker
        label = "配置包" if info.is_config_only else "安装包"
        self.log(f"[更新] 开始下载 v{info.version} {label} …")
        worker.start()
        progress.exec()

    def _on_update_downloaded(self, ok: bool, message: str, path: str, info, progress) -> None:
        progress.accept()
        if not ok:
            self.log(f"[更新] {message}")
            QMessageBox.warning(
                self, "更新失败",
                f"{message}\n\n可稍后重试，或到发布页手动下载：\n{info.page_url}",
            )
            return
        self.log(f"[更新] {message}")
        if info.is_config_only:
            self._apply_config_update(Path(path), info)
            return
        answer = QMessageBox.question(
            self, "重启并安装更新",
            f"v{info.version} 已下载完成并通过校验。\n\n"
            "程序会立即关闭、替换为当前目录下的新版本，然后自动重新启动。\n"
            "配置文件与已下载的补丁包不会被改动。\n\n现在就开始吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            self.log("[更新] 已取消安装，下次可在设置里点「检查更新」重来。")
            return
        try:
            updater.apply_update(Path(path), self.root, info.version, exe=updater.current_exe())
        except updater.UpdateError as exc:
            self.log(f"[更新] {exc}")
            QMessageBox.warning(self, "无法自动更新", f"{exc}\n\n可到发布页手动下载。")
            return
        self.log("[更新] 正在退出并替换程序，几秒后会自动启动新版本 …")
        QTimer.singleShot(500, self._quit_for_update)

    def _apply_config_update(self, package: Path, info) -> None:
        """仅配置包：就地覆盖配置目录、刷新游戏库，不重启程序。"""
        try:
            stats = updater.apply_config_package(package, self.root, info.version, log=self.log)
        except updater.UpdateError as exc:
            self.log(f"[更新] {exc}")
            QMessageBox.warning(
                self, "配置更新失败",
                f"{exc}\n\n可稍后重试，或到发布页手动下载：\n{info.page_url}",
            )
            return
        self.reload_configurations()
        self.log(f"[更新] 配置已更新到 v{info.version}（新增 {stats['added']} 份、"
                 f"覆盖 {stats['updated']} 份），无需重启。")
        extra = ""
        if stats["errors"]:
            extra = f"\n其中 {len(stats['errors'])} 个文件没能写入，可稍后重试。"
        QMessageBox.information(
            self, "配置已更新",
            f"配置库已更新到 v{info.version}，游戏列表已刷新，不需要重启。\n\n"
            f"新增 {stats['added']} 份、覆盖 {stats['updated']} 份配置；"
            "你自己添加或导入的配置没有被动过。"
            f"{extra}",
        )

    def _quit_for_update(self) -> None:
        self._exiting_for_update = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def reload_configurations(self, initial: bool = False, allow_samples: bool = True) -> None:
        if self._busy:
            QMessageBox.information(self, "正在安装", "请等待当前补丁任务结束后再重新扫描配置。")
            return
        report: LoadReport = self.store.reload()
        self.games = report.games
        self._search_cache.clear()   # 配置换了，搜索文本缓存失效

        if initial and allow_samples and not self.games and not report.errors:
            created = self.store.create_sample_files()
            if created:
                self.log(f"已生成 {len(created)} 份示例配置，请把补丁地址替换为你自己的地址。")
                report = self.store.reload()
                self.games = report.games

        manual_steam_dir = Settings.load(self.root).steam_dir
        self.steam_info = steam.discover(manual_steam_dir)
        self.steam_status.setText(self.steam_info.message or "未检测到 Steam")
        if manual_steam_dir:
            self.log(f"Steam 目录设置：{manual_steam_dir}")
        if self._migrated_count:
            self.log(f"已迁移 {self._migrated_count} 个旧版补丁包到 downloads/<APPID>/")
            self._migrated_count = 0
        for path, err in report.errors:
            self.log(f"[配置错误] {path.name}: {err}")

        self._apply_game_order()
        self._rebuild_list(defer=initial)
        self._sync_cat_filter()
        if self.games:
            query = (self.search_box.text() or "").strip().lower()
            current = self._current_game()
            # 只选当前档位下可见的游戏，避免选到被另一档隐藏的内容
            target = current.appid if current and self._game_matches(current, query) else ""
            if not target:
                # 首屏优先展示本机确实安装了的游戏，安装按钮才是可用状态
                for game in self.games:
                    if (self._game_matches(game, query)
                            and steam.locate_game(game.appid, self.steam_info, game.install_dir).found):
                        target = game.appid
                        break
            target = target or self._first_visible_appid()
            if target:
                self.select_game(target)
            else:
                self.current_appid = ""
                self._show_empty_state()
        else:
            self.current_appid = ""
            self._show_empty_state()
        self._load_headers()

    def _apply_game_order(self) -> None:
        """Grandisoft 官方（绿勾「官方认证」）提供的补丁排在整库最前。

        ConfigStore 按游戏名排序返回，这里只把官方那几款上提到队首，
        其余保持原来的名称顺序（list.sort 稳定，不会打乱同组内的次序）。
        顺带建一份 appid → 下标表，懒加载按需补建列表项时要用。
        """
        self.games.sort(
            key=lambda g: (0 if g.official_patch_count else 1, g.display_name.lower())
        )
        self._game_index = {g.appid: i for i, g in enumerate(self.games)}

    def _rebuild_list(self, defer: bool = False) -> None:
        """重建左侧游戏列表。

        defer=True（仅启动首屏）只建前 INITIAL_LIST_ITEMS 项，其余等
        LIST_RESUME_DELAY_MS 之后再按批补齐；重新扫描配置等主动操作则一次建全。
        """
        self._stop_list_growth()
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()
        self.items.clear()
        self._built_indices.clear()
        self._list_built = 0

        self._grow_list(INITIAL_LIST_ITEMS if defer else len(self.games))
        self._apply_filter(self.search_box.text() if hasattr(self, "search_box") else "")

        pending = len(self.games) - self._list_built
        if pending > 0:
            self.log(f"首屏先载入前 {self._list_built} 款游戏，其余 {pending} 款将在 "
                     f"{LIST_RESUME_DELAY_MS // 1000} 秒后继续载入。")
            self._list_timer = QTimer(self)
            self._list_timer.setSingleShot(True)
            self._list_timer.timeout.connect(self._resume_list_growth)
            # 先按构造完成时刻起算兜底；窗口真正 show 时再重排一次（见 showEvent），
            # 否则构造本身耗时超过 10 秒时，定时器会在窗口刚出现时就开跑
            self._growth_rearmed = False
            self._list_timer.start(LIST_RESUME_DELAY_MS)

    # ------------------------------------------------------- 列表懒加载
    def _stop_list_growth(self) -> None:
        if self._list_timer is not None:
            self._list_timer.stop()
            self._list_timer = None

    def _create_item(self, index: int) -> GameItemWidget:
        """按 self.games 的下标建一个列表项，插到「已建项」里的正确位置。"""
        game = self.games[index]
        item = GameItemWidget(game, self.list_host)
        item.set_content_mode(self._show_r18_patches)
        item.clicked.connect(self.select_game)
        pos = bisect.bisect_left(self._built_indices, index)
        self.list_layout.insertWidget(pos, item)
        bisect.insort(self._built_indices, index)
        self.items[game.appid] = item
        query = ""
        if hasattr(self, "search_box"):
            query = (self.search_box.text() or "").strip().lower()
        item.setVisible(self._game_matches(game, query))
        return item

    def _grow_list(self, count: int) -> None:
        """从 _list_built 起按顺序补 count 项（已建过的跳过）。"""
        end = min(len(self.games), self._list_built + max(0, int(count)))
        while self._list_built < end:
            index = self._list_built
            self._list_built += 1
            if self.games[index].appid in self.items:
                continue
            self._create_item(index)

    def _resume_list_growth(self) -> None:
        """启动 10 秒后开始补齐剩余项，每批 LIST_GROW_CHUNK 项，免得一次性卡住界面。"""
        if self._list_built >= len(self.games):
            self._list_timer = None
            return
        self._grow_list(LIST_GROW_CHUNK)
        self._load_visible_headers()
        if self._list_built >= len(self.games):
            self._list_timer = None
            self.log(f"列表已全部载入（{len(self.games)} 款）。")
            return
        self._list_timer.start(LIST_GROW_INTERVAL_MS)

    def materialize_list(self) -> None:
        """一次性建完剩余列表项（搜索、跳到未载入项、测试时用）。"""
        self._stop_list_growth()
        if self._list_built < len(self.games):
            self._grow_list(len(self.games) - self._list_built)

    def _ensure_item(self, appid: str) -> None:
        """保证某款游戏的列表项已存在：正好是下一个待建项就顺延，否则跳建并插到对的位置。"""
        if appid in self.items:
            return
        index = self._game_index.get(appid)
        if index is None:
            return
        if index == self._list_built:
            self._grow_list(1)
        else:
            self._create_item(index)

    # ------------------------------------------------------------- 内容模式
    @property
    def _r18_mode(self) -> bool:
        """兼容旧代码 / 测试：当前是否为「R18 Only」档。"""
        return self._content_mode == MODE_R18

    @property
    def _show_r18_patches(self) -> bool:
        """「全部」与「R18 Only」档都显示 R18 分类补丁，只有一般向档隐藏。"""
        return self._content_mode != MODE_GENERAL

    @staticmethod
    def _is_r18_game(game: GameConfig) -> bool:
        """R18 游戏 —— 一般向档整款隐藏，另两档都可见。"""
        return game.is_r18_game

    def _game_allowed(self, game: GameConfig) -> bool:
        """当前档位下是否允许展示 / 安装这款游戏。

        general（一般向）：只显示一般向游戏，R18 游戏整款隐藏；
        all（全部）      ：不做游戏维度过滤，整库都显示；
        r18（R18 Only）  ：只显示 R18 游戏，一般向游戏整款隐藏。
        「Only」只作用于游戏维度 —— R18 游戏自带的汉化 / 修复补丁仍在该档
        完整显示，否则成人游戏会一个可安装补丁都看不到。
        """
        if self._content_mode == MODE_ALL:
            return True
        if self._content_mode == MODE_R18:
            return self._is_r18_game(game)
        return not self._is_r18_game(game)

    def _patch_allowed(self, patch: PatchEntry) -> bool:
        """补丁级过滤：仅一般向档隐藏 R18 分类补丁，「全部」档一律放行。"""
        return self._show_r18_patches or patch.category is not PatchCategory.R18

    def _game_search_text(self, game: GameConfig) -> str:
        """返回一款游戏用于搜索的小写文本，按内容档位缓存。

        每敲一个字都要为整库重建这段文字是假死主因（2758 款 × 补丁名拼接）；
        配置在执行期间不变，缓存后每次搜索只剩字符串包含判断。
        """
        if self._search_cache_mode != self._content_mode:
            self._search_cache.clear()
            self._search_cache_mode = self._content_mode
        cached = self._search_cache.get(game.appid)
        if cached is None:
            patches = [p for p in game.patches if self._patch_allowed(p)]
            cached = " ".join([
                game.display_name, game.appid,
                " ".join(p.name + " " + p.category.label for p in patches),
            ]).lower()
            self._search_cache[game.appid] = cached
        return cached

    def _game_matches(self, game: GameConfig, query: str) -> bool:
        """综合「内容档位 + 搜索词」判断一款游戏是否应出现在游戏库里。"""
        if not self._game_allowed(game):
            return False
        if not query:
            return True
        return query in self._game_search_text(game)

    def _on_search_text_changed(self, _text: str) -> None:
        """搜索框输入：防抖，停手后再全量过滤。

        连打（含中文输入法逐字上屏）时只重启计时器，不在每个按键上重扫整库。
        """
        self._search_timer.start()

    def _apply_debounced_search(self) -> None:
        self._apply_filter(self.search_box.text())

    def _first_visible_appid(self) -> str:
        query = (self.search_box.text() or "").strip().lower()
        for game in self.games:
            if self._game_matches(game, query):
                return game.appid
        return ""

    def _sync_cat_filter(self) -> None:
        """一般向档下，分类下拉里不出现「R18 包」选项。

        「全部」与「R18 Only」档保留全部分类：R18 游戏里的汉化 / 其他补丁
        也要能筛选，R18 分类补丁同样要在下拉里可选。
        """
        current = self.cat_filter.currentData() or "all"
        hide_r18 = self._content_mode == MODE_GENERAL
        self.cat_filter.blockSignals(True)
        self.cat_filter.clear()
        self.cat_filter.addItem("全部分类", "all")
        for cat in PatchCategory:
            if hide_r18 and cat is PatchCategory.R18:
                continue
            self.cat_filter.addItem(cat.label, cat.value)
        wanted = "all" if (current == "r18" and hide_r18) else current
        idx = self.cat_filter.findData(wanted)
        self.cat_filter.setCurrentIndex(max(idx, 0))
        self.cat_filter.blockSignals(False)
        self._filter_cat = self.cat_filter.currentData() or "all"

    def _on_mode_changed(self, mode: str) -> None:
        mode = str(mode)
        if mode not in VALID_CONTENT_MODES:
            return
        if self._busy:
            QMessageBox.information(self, "正在安装", "请等待当前补丁任务结束后再切换内容模式。")
            self.mode_switch.set_mode(self._content_mode)
            return
        if mode == self._content_mode:
            return
        self._content_mode = mode
        self.mode_switch.set_mode(mode)

        settings = Settings.load(self.root)
        settings.content_mode = mode
        settings.save(self.root)

        for item in self.items.values():
            item.set_content_mode(self._show_r18_patches)
        self._sync_cat_filter()
        self._apply_filter(self.search_box.text())
        self._on_filter_changed()

        query = (self.search_box.text() or "").strip().lower()
        current = self._current_game()
        target = current.appid if current and self._game_matches(current, query) else ""
        target = target or self._first_visible_appid()
        if target:
            self.select_game(target)
        else:
            self.current_appid = ""
            self._show_empty_state()
        self.log({
            MODE_GENERAL: "已切换到一般向档（绿色）：R18 游戏与 R18 分类补丁已隐藏。",
            MODE_ALL: "已切换到全部档（黄色）：显示全部游戏与全部补丁，不做内容过滤。",
            MODE_R18: "已切换到 R18 Only 档（红色）：只显示 R18 游戏，一般向游戏已隐藏。",
        }[mode])

    def _on_language_changed(self, language: str) -> None:
        """顶栏简繁开关：落盘 + 全量重设界面文案（含窗口标题、日志、工具提示）。"""
        lang = language if language in VALID_LANGUAGES else LANG_HANS
        if lang == self._language:
            self.lang_switch.set_language(lang)
            return
        self._language = lang
        # 内部遍历所有注册过的控件，按各自记下的简体原文重算一遍
        set_ui_language(lang)
        # 文案已由 refresh 重设，这里只把两段按钮的选中态同步过来
        self.lang_switch.set_language(lang)

        label = "繁体中文" if lang == LANG_HANT else "简体中文"
        try:
            settings = Settings.load(self.root)
            settings.language = lang
            settings.save(self.root)
        except OSError as exc:
            # 目录只读（例如解压到 Program Files）时不能静默失败：
            # 本次仍生效，但要说清下次启动可能回到默认语言，免得用户以为「没记住」。
            self.log(f"界面语言已切换为{label}，但设置写入失败（{exc}），下次启动将无法沿用。")
            return

        self.log(f"界面语言已切换为{label}，已记住，下次启动沿用。")

    def _apply_filter(self, text: str) -> None:
        query = (text or "").strip().lower()
        # 一次遍历算好整库的可见性：懒加载期间列表项还没建全，条数也不能跟着变少
        flags = {game.appid: self._game_matches(game, query) for game in self.games}
        visible = sum(1 for keep in flags.values() if keep)
        if query:
            # 命中的项可能还在懒加载队列里，先补建这几项，否则搜到了却看不见；
            # 不命中的项等 10 秒后的补齐流程按当前搜索词自动隐藏，不必现在全建一遍
            for game in self.games:
                if flags[game.appid]:
                    self._ensure_item(game.appid)
        # 批量切换可见性时冻结列表布局：逐项 setVisible 每次都触发布局重算，
        # 2758 项逐条重排在低性能设备上就是肉眼可见的卡死。
        self.list_host.setUpdatesEnabled(False)
        try:
            for appid, item in self.items.items():
                item.setVisible(flags.get(appid, True))
        finally:
            self.list_host.setUpdatesEnabled(True)
        self._update_library_count(visible)
        # 过滤后可见的行变了，重新调度可视区头图
        self._load_visible_headers()

    def _update_library_count(self, visible: int) -> None:
        total = len(self.games)
        self.library_count.setText(f"{visible} / {total} 款")
        suffix = f"当前显示 {visible} / {total} 款（含搜索筛选结果）"
        if self._content_mode == MODE_ALL:
            self.library_count.setStyleSheet("color:#e5b84b; font-size:11px; font-weight:600;")
            self.library_count.setToolTip(
                f"全部档（黄色）：不做内容过滤，整库 {total} 款游戏与全部分类补丁都可见；" + suffix
            )
        elif self._content_mode == MODE_R18:
            self.library_count.setStyleSheet("color:#e07b6f; font-size:11px; font-weight:600;")
            general_hidden = sum(1 for g in self.games if not self._is_r18_game(g))
            self.library_count.setToolTip(
                f"R18 Only 档（红色）：已隐藏 {general_hidden} 款一般向游戏；" + suffix
            )
        else:
            self.library_count.setStyleSheet("color:#a4d07a; font-size:11px; font-weight:600;")
            r18_hidden = sum(1 for g in self.games if self._is_r18_game(g))
            self.library_count.setToolTip(
                f"一般向档（绿色）：已隐藏 {r18_hidden} 款 R18 游戏；" + suffix
            )

    def _load_headers(self) -> None:
        """建立常驻头图线程，只登记候选链；真正下载由可视区域触发（懒加载）。"""
        # 重新扫描时先停掉上一轮线程，避免两个线程同时写同一份缓存
        if self._header_loader and self._header_loader.isRunning():
            self._header_loader.stop()
            self._header_loader.wait(3000)
        self._header_sources.clear()
        self._header_log_snapshot = ""

        # 每款游戏生成一条「本地 → Steam → SteamDB → 其他第三方」的候选链。
        # 生成过程只做本地文件判断、没有任何网络请求，成本很低。
        tasks = []
        for game in self.games:
            dest = self.cache_root / "headers" / f"{game.appid}.jpg"
            plan = header_plan(
                game.appid, game.header_url,
                cache_root=self.cache_root, config_root=self.config_dir,
                root=self.root, lang="schinese",
            )
            tasks.append((game.appid, plan, dest))
        if not tasks:
            self._header_loader = None
            return
        proxies = Settings.load(self.root).proxies()
        self._header_loader = HeaderLoader(tasks, self, proxies=proxies, persistent=True)
        self._header_loader.loaded.connect(self._on_header_loaded)
        self._header_loader.all_done.connect(self._on_headers_done)
        self._header_loader.start()
        self._load_visible_headers()

    def _visible_appids(self) -> list[str]:
        """当前左侧列表可视区域（含上下预取行）里的 APPID，选中游戏排最前。"""
        scroll = getattr(self, "game_scroll", None)
        if scroll is None:
            return []
        top = scroll.verticalScrollBar().value()
        height = scroll.viewport().height()
        if height <= 0:                       # 窗口尚未 show 时用窗口尺寸兜底
            height = max(self.height() - 220, 420)
        pad = HEADER_PREFETCH_ROWS * HEADER_ROW_H
        lo, hi = top - pad, top + height + pad
        out: list[str] = []
        y = 0
        for game in self.games:
            item = self.items.get(game.appid)
            if item is None or item.isHidden():
                continue                      # 被内容模式 / 搜索隐藏的行不占位
            row_h = item.height() or HEADER_ROW_H
            if y < hi and y + row_h > lo:
                out.append(game.appid)
            y += row_h
        # 右侧详情大图始终最优先，即使选中项被滚出了列表；但被当前内容档位
        # / 搜索隐藏的残留选中项不能插到队首去发头图请求
        if (self.current_appid and self.current_appid in self.items
                and not self.items[self.current_appid].isHidden()):
            out = [self.current_appid] + [a for a in out if a != self.current_appid]
        return out

    def _load_visible_headers(self) -> None:
        """把可视区域顺序提交给后台线程（只重排队列，不发网络请求）。"""
        if self._header_loader is not None:
            self._header_loader.set_visible(self._visible_appids())

    def showEvent(self, event) -> None:  # noqa: N802
        """窗口显示后视口尺寸才确定，重新计算一次可视区域。"""
        super().showEvent(event)
        # 首屏补齐的 10 秒从「窗口真正出现」算起（构造本身可能就耗掉十几秒）
        if self._list_timer is not None and not self._growth_rearmed:
            self._growth_rearmed = True
            self._list_timer.start(LIST_RESUME_DELAY_MS)
        self._load_visible_headers()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._load_visible_headers()

    def _on_header_loaded(self, appid: str, path: str, source: str = "") -> None:
        self._header_sources[appid] = source or LEVEL_LOCAL
        item = self.items.get(appid)
        if item:
            item.set_header(path)
        if appid == self.current_appid:
            self.header_label.show_image(path)

    def _on_headers_done(self) -> None:
        if not self._header_sources:
            return
        counts = Counter(self._header_sources.values())
        order = (LEVEL_LOCAL, LEVEL_STEAM, LEVEL_STEAMDB, LEVEL_THIRD)
        parts = [f"{level} {counts[level]} 张" for level in order if counts[level]]
        parts += [f"{k} {v} 张" for k, v in counts.items() if k not in order and v]
        text = "头图来源（按可视区域懒加载）：" + "、".join(parts)
        if text == self._header_log_snapshot:
            return
        self._header_log_snapshot = text
        self.log(text)

    # ------------------------------------------------------------- 选中游戏
    def select_game(self, appid: str) -> None:
        if self._busy and appid != self.current_appid:
            QMessageBox.information(self, "正在安装", "请等待当前补丁任务结束后再切换游戏。")
            return
        game = next((g for g in self.games if g.appid == appid), None)
        if game is None or not self._game_allowed(game):
            return
        self._ensure_item(appid)      # 懒加载期间选到还没建项的项时补建
        self.current_appid = appid
        for key, item in self.items.items():
            item.set_selected(key == appid)

        self.header_label.set_identity(appid, game.display_name)
        cached = self.cache_root / "headers" / f"{appid}.jpg"
        if cached.exists():
            self.header_label.show_image(cached)
        else:
            self.header_label.set_placeholder()

        self.detail_title.setText(game.display_name)
        self.detail_sub.setText(
            f"APPID {appid}   ·   {len(self._current_enabled())} 个可用补丁   ·   "
            f"配置文件 {game.source_file.name if game.source_file else '—'}"
            + (f"   ·   {game.notes}" if game.notes else "")
        )
        result = steam.locate_game(appid, self.steam_info, game.install_dir)
        self.path_label.setText(f"安装目录：{result.path if result.path else '—'}")
        self.path_status.setText(("● " + result.reason) if result.found else ("● " + result.reason))
        self.path_status.setObjectName("pathOk" if result.found else "pathBad")
        self.path_status.style().unpolish(self.path_status)
        self.path_status.style().polish(self.path_status)
        self.btn_open_game.setEnabled(result.found)
        self.btn_install_all.setEnabled(result.found and bool(self._current_enabled()))
        self.btn_share_game.setEnabled(True)

        self._rebuild_patches(game)
        # 选中项的大图优先级最高，立刻通知后台线程
        self._load_visible_headers()

    def _rebuild_patches(self, game: GameConfig) -> None:
        while self.patch_layout.count():
            item = self.patch_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()
        self.cards.clear()
        for patch in game.patches:
            card = PatchCard(patch, self.patch_host)
            card.installClicked.connect(self._install_one)
            card.netdiskClicked.connect(self._handle_netdisk_patch)
            card.rollbackClicked.connect(self._rollback)
            latest = list_backups(self.backups_root, game.appid, patch.id)
            card.set_backup(latest[0] if latest else None)
            self.patch_layout.addWidget(card)
            self.cards[patch.id] = card
        self._on_filter_changed()

    def _on_filter_changed(self, *_) -> None:
        value = self.cat_filter.currentData()
        self._filter_cat = value or "all"
        game = self._current_game()
        game_allowed = game is None or self._game_allowed(game)
        visible = 0
        total = 0
        for patch_id, card in self.cards.items():
            allowed = game_allowed and self._patch_allowed(card.patch)
            total += int(allowed)
            show = allowed and (
                self._filter_cat == "all" or card.patch.category.value == self._filter_cat
            )
            card.setVisible(show)
            visible += int(show)
        self.patch_count.setText(
            f"筛选出 {visible} 项" if self._filter_cat != "all" else f"共 {total} 项"
        )

    def _show_empty_state(self) -> None:
        if not self.games:
            self.detail_title.setText("配置目录里还没有游戏")
            self.detail_sub.setText(
                "在 config 文件夹里新建 <APPID>.json 后，点设置 →「重新扫描游戏库」或游戏库旁的刷新按钮"
            )
        elif self._content_mode == MODE_GENERAL and all(self._is_r18_game(g) for g in self.games):
            self.detail_title.setText("一般向档下没有可显示的游戏")
            self.detail_sub.setText(
                "游戏库里全部是 R18 内容。点击「游戏库」右侧开关的黄色「全部」档或红色「R18 Only」档即可查看。"
            )
        elif self._content_mode == MODE_R18 and not any(self._is_r18_game(g) for g in self.games):
            self.detail_title.setText("R18 Only 档下没有可显示的游戏")
            self.detail_sub.setText(
                "游戏库里还没有 R18 内容。点击「游戏库」右侧开关的黄色「全部」档或绿色「一般向」档即可查看。"
            )
        else:
            self.detail_title.setText("没有匹配的游戏")
            self.detail_sub.setText("试试清空搜索词，或切换「游戏库」右侧的内容模式开关。")
        self.path_label.setText("示例：config/730.json")
        self.path_status.setText("● 当前无选中游戏")
        self.header_label.set_placeholder()
        self.btn_install_all.setEnabled(False)
        self.btn_open_game.setEnabled(False)
        self.btn_share_game.setEnabled(False)
        self.patch_count.setText("共 0 项")
        while self.patch_layout.count():
            item = self.patch_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)
                item.widget().deleteLater()
        self.cards.clear()

    # ------------------------------------------------------------- 安装队列
    def _install_all(self) -> None:
        game = self._current_game()
        if not game or not self._game_allowed(game):
            return
        patches = [
            p for p in game.enabled_patches
            if self._patch_allowed(p)
            and (self._filter_cat == "all" or p.category.value == self._filter_cat)
        ]
        if not patches:
            QMessageBox.information(self, "没有补丁", "当前筛选条件下没有可用补丁。")
            return
        if self._busy:
            QMessageBox.information(self, "正在安装", "已有任务在执行，请等待完成或先取消。")
            return
        # 非直链来源：先让用户逐个选中已下载的包，归档后再与其它补丁一起进队列
        for patch in (p for p in patches if p.is_netdisk):
            if self._choose_local_package(patch, game) is None:
                return
        self._start_queue(patches)

    def _install_one(self, patch_id: str) -> None:
        game = self._current_game()
        if not game or not self._game_allowed(game):
            return
        patch = next((p for p in game.patches if p.id == patch_id), None)
        if not patch:
            return
        # 防御：一般向档下不允许通过任何路径安装 R18 分类补丁
        if not self._patch_allowed(patch):
            return
        if self._busy:
            QMessageBox.information(self, "正在安装", "已有任务在执行，请等待完成或先取消。")
            return
        # 非直链来源：先选文件并归档到 downloads/<APPID>/，再走统一的解压 / 安装队列
        if patch.is_netdisk and self._choose_local_package(patch, game) is None:
            return
        self._start_queue([patch])

    # 手动下载源补丁允许选择的常见包格式
    LOCAL_PACKAGE_FILTER = (
        "补丁包 (*.zip *.7z *.rar *.exe *.msi);;压缩包 (*.zip *.7z *.rar);;所有文件 (*.*)"
    )

    def _choose_local_package(self, patch: PatchEntry, game: GameConfig) -> Path | None:
        """让用户选中已下载的补丁包，移动到 downloads/<APPID>/ 后返回新路径。

        归档用「移动」以保持单一副本；跨盘 / 权限导致移动失败时退化为复制并
        保留源文件，避免丢包。用户取消选择返回 None，调用方应终止本次安装。
        """
        drop_dir = self.downloads_root / game.appid
        drop_dir.mkdir(parents=True, exist_ok=True)

        # 归档目录里已有文件时优先打开它（重复安装同一包），否则打开系统下载目录
        home_downloads = Path.home() / "Downloads"
        if any(drop_dir.iterdir()):
            start_dir = str(drop_dir)
        elif home_downloads.is_dir():
            start_dir = str(home_downloads)
        else:
            start_dir = str(Path.home())

        chosen, _ = QFileDialog.getOpenFileName(
            self, f"选择已下载的补丁包 · {patch.name}", start_dir, self.LOCAL_PACKAGE_FILTER
        )
        if not chosen:
            self.log(f"[取消] 未选择补丁包，已跳过「{patch.name}」。")
            return None
        src = Path(chosen)
        if not src.is_file() or src.stat().st_size == 0:
            QMessageBox.warning(self, "文件无效", f"选择的文件不存在或为空：\n{src}")
            return None

        dest = drop_dir / src.name
        if src.resolve() != dest.resolve() and dest.exists():
            # 已有同名包（重复安装，或同一游戏多个手动补丁）：另取名字，
            # 避免后选的文件覆盖前一个补丁还没来得及安装的包
            index = 2
            while True:
                candidate = drop_dir / f"{src.stem}_{index}{src.suffix}"
                if not candidate.exists():
                    dest = candidate
                    break
                index += 1
        try:
            if src.resolve() == dest.resolve():
                self.log(f"补丁包已在归档目录：{dest}")
            else:
                if dest.exists():
                    dest.unlink()  # 归档目录由程序管理，同名旧副本直接替换
                shutil.move(str(src), str(dest))
                self.log(f"已把补丁包移动到归档目录：{dest}")
        except OSError as exc:
            # 跨盘或权限问题：改为复制，源文件保留
            try:
                shutil.copy2(str(src), str(dest))
                self.log(f"[提醒] 移动失败（{exc}），已改为复制并保留原文件：{dest}")
            except OSError as exc2:
                QMessageBox.warning(self, "归档失败", f"无法把补丁包放到归档目录：\n{exc2}")
                return None

        patch.local_file = str(dest)
        return dest

    def _handle_netdisk_patch(self, patch_id: str) -> None:
        """非直链来源：复制链接到剪贴板并打开网盘客户端 / 官网下载页（不触发下载）。"""
        game = self._current_game()
        if not game or not self._game_allowed(game):
            return
        patch = next((p for p in game.patches if p.id == patch_id), None)
        if not patch:
            return
        if not patch.url:
            QMessageBox.warning(self, "缺少下载链接", "该补丁没有配置 url，无法打开下载来源。")
            return
        from ..netdisk import handle_netdisk
        result = handle_netdisk(patch.url, log_cb=self.log)
        drop_dir = self.downloads_root / game.appid
        tip = (
            f"「{result['provider']}」下载链接已复制到剪贴板，并已打开下载来源。\n\n"
            f"链接：{patch.url}\n\n"
            "请按页面提示把补丁包下载到本地，然后点卡片上的「选择文件并安装」，"
            "选中刚下载的压缩包。\n"
            f"程序会自动把它移动到归档目录：\n{drop_dir}\n"
            "再继续解压 / 备份 / 安装。\n"
            "若来源是 Archive.org，通常无需手动下载：直接点「安装补丁」，"
            "程序会自动从条目文件清单解析出直链。"
        )
        if patch.post_note:
            tip += f"\n\n安装完成后的下一步：{patch.post_note}"
        QMessageBox.information(self, "已复制下载链接", tip)

    # ------------------------------------------------- R18 补丁的语言核对
    def _current_game_language(self, game: GameConfig) -> str:
        """读游戏当前语言：Steam 清单 → userdata → 配置里手工声明的兜底值。"""
        info = getattr(self, "steam_info", None)
        return language.detect_game_language(
            game.appid,
            getattr(info, "libraries", None) or [],
            getattr(info, "steam_path", None),
            override=game.language,
        )

    def _confirm_patch_languages(
        self, game: GameConfig, patches: list[PatchEntry]
    ) -> list[PatchEntry]:
        """补丁的适用语言与游戏当前语言不一致时，让用户决定是否继续。

        R18 补丁只要声明了 language 就会核对；其它分类（日文原版游戏的汉化包等）
        需在配置里写 requireLanguage: true 才参与。返回允许继续安装的补丁；用户
        选择「跳过」的会被剔除，读不到游戏语言时原样返回（不能把「探测失败」
        当成「不一致」）。
        """
        declared = [
            p for p in patches
            if (p.category is PatchCategory.R18 or p.require_language)
            and language.normalize_language(p.language)
        ]
        if not declared:
            return patches

        current = self._current_game_language(game)
        if not current:
            self.log("[提示] 读不到该游戏的语言设置，跳过补丁的语言核对。")
            return patches

        current_label = language.language_label(current)
        mismatched = [
            p for p in declared if language.normalize_language(p.language) != current
        ]
        if not mismatched:
            self.log(f"[语言核对] 游戏当前语言为{current_label}，与所选补丁一致。")
            return patches

        # 全是 R18 时沿用原来的说法，混入其它补丁就用中性称呼
        subject = ("R18 补丁" if all(p.category is PatchCategory.R18 for p in mismatched)
                   else "补丁")
        listed = "\n".join(
            f"· {p.name}（适用：{language.language_label(p.language)}）" for p in mismatched
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("语言不一致")
        box.setText(f"游戏当前语言与{subject}不一致")
        box.setInformativeText(
            f"游戏当前语言（Steam 设置）：{current_label}\n\n"
            f"下面这些补丁不是这个语言的版本：\n{listed}\n\n"
            "装错语言版本的补丁可能出现文本缺字、界面错乱，甚至完全不生效。"
            "建议先在 Steam 里打开该游戏的「属性 → 通用 → 语言」，"
            "切成补丁对应的语言后再装；如果游戏内语言和 Steam 里选的不一样，以游戏内为准，可以直接继续。"
        )
        go_on = box.addButton("仍然继续安装", QMessageBox.AcceptRole)
        skip = box.addButton("跳过这些补丁", QMessageBox.RejectRole)
        box.setDefaultButton(skip)
        box.exec()

        names = "、".join(p.name for p in mismatched)
        if box.clickedButton() is go_on:
            self.log(f"[语言核对] 用户仍要安装语言不符的补丁（游戏：{current_label}）：{names}")
            return patches
        self.log(f"[语言核对] 已跳过语言不符的补丁（游戏：{current_label}）：{names}")
        dropped = {id(p) for p in mismatched}
        return [p for p in patches if id(p) not in dropped]

    def _start_queue(self, patches: list[PatchEntry]) -> None:
        if self._busy:
            QMessageBox.information(self, "正在安装", "已有任务在执行，请等待完成或先取消。")
            return
        game = patches[0].game or self._current_game()
        result = steam.locate_game(
            game.appid if game else self.current_appid,
            self.steam_info,
            game.install_dir if game else "",
        )
        if not result.found:
            QMessageBox.warning(
                self, "找不到游戏目录",
                f"{result.reason}\n\n可以在该游戏的 JSON 配置里用 installDir 手动指定绝对路径。",
            )
            return
        self._game_dir = result.path
        # 补丁按语言分开发布（R18，或配置里声明 requireLanguage 的），装错版本等于白装：先核对，用户放弃的补丁剔除
        if game is not None:
            patches = self._confirm_patch_languages(game, patches)
            if not patches:
                self.progress_label.setText("已跳过语言不符的补丁，任务未开始")
                self.log(">>> 没有剩余补丁，本次任务未开始")
                return
        self._reuse = self.chk_cache.isChecked()
        self._queue = list(patches)
        self._queue_total = len(patches)
        self._busy = True
        self.progress_bar.setValue(0)
        self.log(
            f">>> 开始批量任务，共 {self._queue_total} 个补丁；"
            f"复用={'开' if self._reuse else '关'}；归档目录：{self.downloads_root}"
        )
        self._update_controls(True)
        self._start_next()

    def _start_next(self) -> None:
        if not self._queue:
            self._busy = False
            self._update_controls(False)
            self.progress_label.setText(f"全部任务结束（共 {self._queue_total} 项）")
            self.log(">>> 队列执行完毕")
            return
        patch = self._queue.pop(0)
        worker = PatchWorker(
            patch,
            self._game_dir,
            self.cache_root,
            self.downloads_root,
            reuse=getattr(self, "_reuse", True),
            root=self.root,
            parent=self,
        )
        worker.log.connect(self.log)
        worker.progress.connect(self._on_progress)
        worker.state.connect(self._on_state)
        worker.installer_ready.connect(self._on_installer_ready)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        self._update_controls(True)
        worker.start()

    def _on_progress(self, percent: int, text: str) -> None:
        self.progress_bar.setValue(percent)
        self.progress_label.setText(text)

    def _on_state(self, patch_id: str, state: str, message: str) -> None:
        patch = next((p for g in self.games for p in g.patches if p.id == patch_id), None)
        if patch:
            try:
                patch.state = PatchState(state)
            except ValueError:
                patch.state = PatchState.IDLE
            patch.message = message
        card = self.cards.get(patch_id)
        if card:
            card.refresh()

    def _on_worker_finished(self, success: bool, summary: str) -> None:
        patch = self._worker.patch if self._worker else None
        if patch:
            latest = list_backups(self.backups_root,
                                  patch.game.appid if patch.game else self.current_appid,
                                  patch.id)
            card = self.cards.get(patch.id)
            if card:
                card.set_backup(latest[0] if latest else None)
        if not success:
            self.log(f"[任务失败] {summary}（继续处理队列中的下一个补丁）")
        self._worker = None
        self._start_next()

    def _on_installer_ready(self, patch_id: str, exe_path: str) -> None:
        """安装包类型：必须经用户确认后才执行，程序不代替用户点安装向导。

        后台线程正阻塞在 user_decision 上等待这里的结果，队列因此严格串行。
        """
        worker = self._worker
        patch = next((p for g in self.games for p in g.patches if p.id == patch_id), None)
        name = patch.name if patch else patch_id
        game_dir = getattr(self, "_game_dir", Path(""))
        try:
            answer = QMessageBox.question(
                self,
                "安装包已就绪",
                f"补丁「{name}」是可执行安装包，需要你在安装向导里手动完成安装。\n\n"
                f"文件：{exe_path}\n"
                f"建议安装到：{game_dir}\n\n现在运行安装程序吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if answer != QMessageBox.Yes:
                self.log(f"[跳过] 用户选择不运行 {name} 的安装程序，文件保留在缓存中。")
            else:
                message = launch_installer(patch, game_dir, Path(exe_path), self.log)
                self.log(f"[提示] {message}")
        except InstallError as exc:
            self.log(f"[错误] {exc}")
            QMessageBox.warning(self, "启动失败", str(exc))
        finally:
            if worker is not None and worker.user_decision is not None:
                worker.user_decision.set()

    def _cancel_current(self) -> None:
        if self._worker:
            self._worker.cancel()
        self._queue.clear()
        self.progress_label.setText("正在取消 …")

    def _update_controls(self, busy: bool) -> None:
        self.btn_install_all.setEnabled(not busy and bool(self._current_enabled()))
        self.btn_cancel.setEnabled(busy)
        self.btn_library_refresh.setEnabled(not busy)   # 安装中不允许重建游戏库
        for card in self.cards.values():
            card.refresh()

    # ------------------------------------------------------------- 其他操作
    def _rollback(self, patch_id: str) -> None:
        game = self._current_game()
        if not game:
            return
        backups = list_backups(self.backups_root, game.appid, patch_id)
        if not backups:
            QMessageBox.information(self, "没有备份", "这个补丁还没有可回滚的备份。")
            return
        backup = backups[0]
        answer = QMessageBox.question(
            self, "回滚补丁",
            f"将把 {backup.name} 这次安装前的原文件还原回游戏目录。\n"
            "（本次新写入、原本不存在的文件不会被自动删除）\n\n确定继续吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            count = restore_backup(backup, self.log)
            QMessageBox.information(self, "回滚完成", f"已还原 {count} 个文件。")
        except (InstallError, OSError) as exc:
            QMessageBox.warning(self, "回滚失败", str(exc))

    def _show_config_help(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("配置文件说明 · config/<APPID>.json")
        dialog.resize(780, 660)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        view = QTextEdit(dialog)
        view.setReadOnly(True)
        view.setPlainText(CONFIG_HELP)
        view.setStyleSheet(
            "background-color:#101822; color:#c7d5e0; border:1px solid #2a3d50;"
            " border-radius:3px; font-family:Consolas,'Microsoft YaHei',monospace; font-size:11px;"
        )
        layout.addWidget(view, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_open = QPushButton("打开配置目录", dialog)
        btn_open.setObjectName("secondaryButton")
        btn_open.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.config_dir)))
        )
        row.addWidget(btn_open)
        btn_close = QPushButton("关闭", dialog)
        btn_close.setObjectName("secondaryButton")
        btn_close.clicked.connect(dialog.accept)
        row.addWidget(btn_close)
        layout.addLayout(row)
        dialog.exec()

    def _show_about(self) -> None:
        dialog = AboutDialog(self)
        dialog.exec()

    # ------------------------------------------------------- 配置包（离线备份 / 分享）
    def _import_config_bundle(self) -> None:
        """设置 → 导入配置包：选压缩包，跳过已有补丁后写入 config/ 并刷新游戏库。"""
        if self._busy:
            QMessageBox.information(self, "正在安装", "请等待当前补丁任务结束后再导入配置包。")
            return
        chosen, _ = QFileDialog.getOpenFileName(
            self, "导入配置包", str(Path.home()),
            "配置包 (*.zip *.7z *.rar *.tar *.tar.gz *.tgz *.tar.bz2 *.tbz2 "
            "*.tar.xz *.txz *.json);;ZIP 配置包 (*.zip);;所有文件 (*)",
        )
        if not chosen:
            return
        path = Path(chosen)
        try:
            result = config_bundle.import_bundle(path, self.config_dir)
        except (config_bundle.BundleError, OSError) as exc:
            self.log(f"[配置包] 导入失败：{exc}")
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        for line in result.errors[:8]:
            self.log(f"[配置包] {line}")
        if len(result.errors) > 8:
            self.log(f"[配置包] 另有 {len(result.errors) - 8} 条问题未列出。")
        self.log(f"[配置包] 导入 {path.name}：{result.summary().splitlines()[0]}")
        if result.changed:
            # 导入写在 config/ 里，必须重新扫描，列表与头图才会出现新游戏 / 新补丁
            self.reload_configurations()
        QMessageBox.information(self, "导入配置包", result.summary())

    def _export_config_bundle(self) -> None:
        """设置 → 导出配置包：把本机 config/ 全部打成 ZIP。"""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        default = str(Path.home() / f"SteamPatchLibrary-configs-{stamp}.zip")
        chosen, _ = QFileDialog.getSaveFileName(
            self, "导出配置包", default, "ZIP 配置包 (*.zip)",
        )
        if not chosen:
            return
        dest = Path(chosen)
        if dest.suffix.lower() != ".zip":
            dest = dest.with_name(dest.name + ".zip")
        try:
            result = config_bundle.export_bundle(
                self.config_dir, dest, app_version=__version__
            )
        except (config_bundle.BundleError, OSError) as exc:
            self.log(f"[配置包] 导出失败：{exc}")
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        for line in result.warnings[:5]:
            self.log(f"[配置包] {line}")
        self.log(
            f"[配置包] 已导出 {result.games} 款游戏 / {result.patches} 个补丁："
            f"{result.path}（{result.size} 字节）"
        )
        QMessageBox.information(
            self, "导出配置包",
            f"已导出 {result.games} 款游戏、{result.patches} 个补丁。\n"
            f"文件：{result.path}\n大小：{result.size / 1024:.0f} KB\n\n"
            "把 ZIP 发给别人，在设置里点「导入配置包」即可；已有的补丁会自动跳过。"
        )

    # ------------------------------------------- 配置分享（单款游戏 / 混淆字符串）
    def _share_game(self, appid: str) -> None:
        """📤：把这款游戏的 <APPID>.json 编成一行混淆字符串，弹小窗展示。"""
        game = next((g for g in self.games if g.appid == appid), None)
        if game is None:
            QMessageBox.information(self, "分享配置", "请先从左侧选择一个游戏。")
            return
        # 以实际加载到的源文件为准；程序内对配置的加工不影响分享内容
        path = Path(game.source_file) if game.source_file else self.config_dir / f"{appid}.json"
        try:
            token = config_share.encode_config_file(path)
        except (config_share.ShareError, OSError) as exc:
            self.log(f"[分享配置] 生成失败：{exc}")
            QMessageBox.warning(self, "分享配置", str(exc))
            return
        self.log(
            f"[分享配置] 已生成 {game.display_name}（{len(game.enabled_patches)} 个补丁）"
            f"的分享字符串，{len(token)} 字符。"
        )
        ShareConfigDialog(game.display_name, token, self).exec()

    def _import_share_string(self) -> None:
        """顶栏「📥」：粘贴分享字符串，与本机同 APPID 配置取补丁并集后重扫游戏库。"""
        if self._busy:
            QMessageBox.information(
                self, "正在安装", "请等待当前补丁任务结束后再导入分享配置。"
            )
            return
        dialog = ImportShareDialog(self)
        while dialog.exec() == QDialog.Accepted:
            try:
                result = config_share.import_shared(dialog.text(), self.config_dir)
            except (config_share.ShareError, config_bundle.BundleError, OSError) as exc:
                self.log(f"[分享配置] 导入失败：{exc}")
                QMessageBox.warning(self, "导入失败", str(exc))
                dialog.set_status("这段字符串无法识别，请检查是否复制完整后重试。")
                # 窗口保留已粘贴的内容，改正后可以直接再点「导入」
                continue
            for line in result.warnings[:3]:
                self.log(f"[分享配置] {line}")
            for line in result.errors[:8]:
                self.log(f"[分享配置] {line}")
            self.log(f"[分享配置] {result.summary().splitlines()[0]}")
            if result.changed:
                self.reload_configurations()
            QMessageBox.information(
                self, "导入分享配置",
                result.summary()
                + "\n\n同一款游戏会保留双方补丁的并集，不会覆盖本机已有的补丁。",
            )
            break

    def _show_settings(self) -> None:
        old_steam_dir = Settings.load(self.root).steam_dir
        dialog = SettingsDialog(self.root, self, tools={
            "help": self._show_config_help,
            "add_local": self._show_add_local,
            "open_config": lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(self.config_dir))
            ),
            "open_downloads": lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(self.downloads_root))
            ),
            # 与游戏库标题旁的小刷新按钮走同一条流程（含忙时提示与日志）
            "reload": self._refresh_library,
            # 立即同步：后台线程，对话框可以继续开着
            "sync_repo": lambda: self._start_repo_sync(manual=True),
            "check_update": lambda: self._check_updates(manual=True),
            # 配置包：会再弹文件选择框，设置窗口先关掉（见 SettingsDialog._CLOSE_FIRST）
            "import_bundle": self._import_config_bundle,
            "export_bundle": self._export_config_bundle,
        })
        if dialog.exec() == SettingsDialog.Accepted:
            self._auto_sync_enabled = dialog._settings.auto_sync_configs
            self._auto_update_enabled = dialog._settings.auto_check_update
            if dialog._settings.is_proxy_configured():
                self.log(
                    f"已更新代理设置：{dialog._settings.proxy_url()}（下次下载 / 拉取头图时生效）"
                )
            else:
                self.log("代理已关闭，将使用系统网络设置。")
            if dialog._settings.steam_dir != old_steam_dir:
                # Steam 目录改了要立刻重探测，否则状态栏和游戏目录按钮还是旧的
                self.reload_configurations()
                self.log("Steam 目录已更新，游戏库已重新扫描。")

    def _show_add_local(self) -> None:
        """「本地添加」向导结束后：写日志、重载配置并选中新生成的条目。"""
        if self._busy:
            QMessageBox.information(self, "正在安装", "请等待当前补丁任务结束后再添加本地条目。")
            return
        dialog = AddLocalDialog(self.root, self.steam_info, self)
        if dialog.exec() != QDialog.Accepted or dialog.result is None:
            return
        result = dialog.result
        for line in result.logs:
            self.log(line)
        self.log(f"[本地添加] {dialog.final_summary}")

        # 三档：新条目只在归属档 / 全部档可见；当前档看不到就自动切过去。
        # 「全部」档下两种条目都可见，无需切换。
        if self._content_mode != MODE_ALL:
            if result.hidden_in_all_age and self._content_mode != MODE_R18:
                self.mode_switch.btn_r18.click()
                self.log("[本地添加] 新条目属 R18 内容，已切换到 R18 Only 档（红色）以便显示。")
            elif not result.hidden_in_all_age and self._content_mode == MODE_R18:
                self.mode_switch.btn_all.click()
                self.log("[本地添加] 新条目属一般向内容，已切换到一般向档（绿色）以便显示。")

        # 清掉搜索词，别让新条目被当前筛选条件挡住
        if self.search_box.text():
            self.search_box.blockSignals(True)
            self.search_box.clear()
            self.search_box.blockSignals(False)
        self.reload_configurations()
        if result.appid in self.items:
            self.select_game(result.appid)
            item = self.items.get(result.appid)
            if item is not None:
                self.game_scroll.ensureWidgetVisible(item)
            self.log(f"[本地添加] 已在游戏库中选中 APPID {result.appid}。")
        else:
            self.log("[本地添加] 配置已写入，切换内容模式或清空筛选即可看到新条目。")

    def _open_game_dir(self) -> None:
        game = self._current_game()
        if not game:
            return
        result = steam.locate_game(game.appid, self.steam_info, game.install_dir)
        if result.found:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.path)))
        else:
            QMessageBox.information(self, "目录不可用", result.reason)

    def _current_game(self) -> GameConfig | None:
        return next((g for g in self.games if g.appid == self.current_appid), None)

    def _current_enabled(self) -> list[PatchEntry]:
        game = self._current_game()
        if not game or not self._game_allowed(game):
            return []
        return [p for p in game.enabled_patches if self._patch_allowed(p)]

    def log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.append(f"[{stamp}] {message}")
        self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._busy and not self._exiting_for_update:
            answer = QMessageBox.question(
                self, "任务进行中", "还有补丁任务正在执行，确定要退出吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self._cancel_current()
            if self._worker and self._worker.isRunning():
                self._worker.wait(3000)
        if self._header_loader and self._header_loader.isRunning():
            self._header_loader.stop()
            self._header_loader.wait(9000)
        if self._repo_sync and self._repo_sync.isRunning():
            self._repo_sync.cancel()
            self._repo_sync.wait(4000)
        if self._update_checker and self._update_checker.isRunning():
            self._update_checker.wait(3000)
        if self._update_dl and self._update_dl.isRunning():
            self._update_dl.wait(3000)
        event.accept()
