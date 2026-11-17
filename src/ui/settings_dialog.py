"""设置对话框：网络代理 + 工具与目录（原顶栏的说明 / 目录 / 本地添加 / 重扫入口）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..settings import (
    CONFIG_SYNC_PAUSED, CONFIG_SYNC_PAUSE_REASON, Settings, VALID_PROXY_TYPES,
)
from .theme import ACCENT_DEEP, BASE, BASE_DARK, BORDER, TEXT, TEXT_BRIGHT, TEXT_MUTED

QSS = f"""
QDialog {{ background-color: {BASE}; }}
QLabel#sectionTitle {{ color: {TEXT_BRIGHT}; font-size: 13px; font-weight: 600; }}
QLabel#helpText {{ color: {TEXT_MUTED}; font-size: 11px; }}
QFrame#groupBox {{ background-color: {BASE_DARK}; border: 1px solid {BORDER}; border-radius: 4px; }}
QCheckBox {{ color: {TEXT}; spacing: 7px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid #4a6a86; border-radius: 2px; background: #0e141c; }}
QCheckBox::indicator:checked {{ background-color: {ACCENT_DEEP}; border-color: {ACCENT_DEEP}; }}
QCheckBox:disabled {{ color: {TEXT_MUTED}; }}
QCheckBox::indicator:disabled {{ border-color: #3a4a58; }}
QLineEdit#setEdit {{
    background-color: #0e141c; border: 1px solid {BORDER}; border-radius: 3px;
    padding: 7px 10px; color: {TEXT}; selection-background-color: {ACCENT_DEEP};
}}
QLineEdit#setEdit:focus {{ border-color: {ACCENT_DEEP}; }}
QLineEdit#setEdit:disabled {{ color: #5d6b76; border-color: #2a3a48; }}
QComboBox#setEdit {{
    background-color: #0e141c; border: 1px solid {BORDER}; border-radius: 3px;
    padding: 6px 10px; color: {TEXT};
}}
QComboBox#setEdit:focus {{ border-color: {ACCENT_DEEP}; }}
QComboBox#setEdit::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right;
    width: 18px; border: none; }}
QComboBox#setEdit QAbstractItemView {{
    background-color: #0e141c; color: {TEXT}; selection-background-color: {ACCENT_DEEP};
    border: 1px solid {BORDER};
}}
QPushButton#saveButton {{
    background-color: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #8bc53f, stop:1 #5c911c);
    color: #ffffff; font-size: 13px; font-weight: 600; border: none; border-radius: 3px;
    padding: 9px 22px;
}}
QPushButton#saveButton:hover {{ background-color: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #a4d95b, stop:1 #6ba323); }}
QPushButton#saveButton:pressed {{ background-color: #4c7a17; }}
QPushButton#cancelButton {{
    background-color: #2a475e; color: {TEXT_BRIGHT}; border: 1px solid #3f6585;
    border-radius: 3px; padding: 9px 20px;
}}
QPushButton#cancelButton:hover {{ background-color: #3b6383; }}
QPushButton#toolButton {{
    background-color: #22384b; color: {TEXT_BRIGHT}; border: 1px solid #33506a;
    border-radius: 3px; padding: 8px 12px; text-align: left;
}}
QPushButton#toolButton:hover {{ background-color: #2f5477; border-color: #4a7ba6; }}
QPushButton#toolButton:pressed {{ background-color: #1b2c3c; }}
"""


class SettingsDialog(QDialog):
    def __init__(self, root, parent=None, tools=None):
        super().__init__(parent)
        self.root = root
        # 工具回调：{"help", "add_local", "open_config", "open_downloads", "sync_repo", "reload"}
        # 由主窗口注入，设置对话框本身不依赖主窗口类型。
        self._tools: dict = dict(tools or {})
        self.setWindowTitle("设置 · SteamPatchLibrary")
        self.setModal(True)
        self.resize(520, 660)
        self.setStyleSheet(QSS)

        self._settings = Settings.load(root)
        self._build_ui()
        self._load_into_controls()
        # 按内容算高度，但不超过屏幕可用高度的 90%：
        # 超限时 QScrollArea 自动出现滚动条，Deck 800px 屏也能完整操作。
        self.layout().activate()
        hint = self.scroll.widget().sizeHint()
        width = max(hint.width() + 20, 520)
        max_h = max(400, int(QApplication.primaryScreen().availableGeometry().height() * 0.9))
        self.resize(width, min(hint.height() + 4, max_h))

    def _build_ui(self) -> None:
        # 内容放进滚动区：设置项越加越多（代理 / Steam 目录 / 工具），
        # Steam Deck 只有 800px 高，固定撑开会超出屏幕；超限时改为滚动。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        content = QWidget(self.scroll)
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        title = QLabel("网络代理", self)
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        group = QWidget(self)
        group.setObjectName("groupBox")
        g_layout = QVBoxLayout(group)
        g_layout.setContentsMargins(14, 14, 14, 14)
        g_layout.setSpacing(12)
        layout.addWidget(group)

        self.chk_enabled = QCheckBox("启用代理", group)
        self.chk_enabled.toggled.connect(self._on_enabled_toggled)
        g_layout.addWidget(self.chk_enabled)

        # 代理类型
        type_row = QHBoxLayout()
        type_row.setSpacing(10)
        type_label = QLabel("类型", group)
        type_label.setObjectName("helpText")
        type_row.addWidget(type_label)
        self.combo_type = QComboBox(group)
        self.combo_type.setObjectName("setEdit")
        self.combo_type.addItem("HTTP 代理", "http")
        self.combo_type.addItem("SOCKS5 代理", "socks5")
        self.combo_type.setMinimumWidth(120)
        type_row.addWidget(self.combo_type)
        type_row.addStretch(1)
        g_layout.addLayout(type_row)

        row = QHBoxLayout()
        row.setSpacing(10)
        host_label = QLabel("地址", group)
        host_label.setObjectName("helpText")
        row.addWidget(host_label)
        self.edit_host = QLineEdit(group)
        self.edit_host.setObjectName("setEdit")
        self.edit_host.setPlaceholderText("例如 127.0.0.1")
        self.edit_host.setMinimumWidth(200)
        row.addWidget(self.edit_host, 1)

        port_label = QLabel("端口", group)
        port_label.setObjectName("helpText")
        row.addWidget(port_label)
        self.edit_port = QLineEdit(group)
        self.edit_port.setObjectName("setEdit")
        self.edit_port.setPlaceholderText("例如 7890")
        self.edit_port.setValidator(QIntValidator(1, 65535, self))
        self.edit_port.setMaximumWidth(90)
        row.addWidget(self.edit_port)
        g_layout.addLayout(row)

        help_text = QLabel(
            "勾选并填写后，所有联网下载（补丁包与游戏头图）都会经过该代理；"
            "SOCKS5 会通过代理远程解析域名（socks5h）。留空或取消勾选则使用系统网络设置。",
            group,
        )
        help_text.setObjectName("helpText")
        help_text.setWordWrap(True)
        g_layout.addWidget(help_text)

        # ---- Steam 目录：多版本共存 / 绿色版 / 注册表指错时手动指定 ----
        steam_title = QLabel("Steam 目录", self)
        steam_title.setObjectName("sectionTitle")
        layout.addWidget(steam_title)

        steam_group = QWidget(self)
        steam_group.setObjectName("groupBox")
        s_layout = QVBoxLayout(steam_group)
        s_layout.setContentsMargins(14, 14, 14, 14)
        s_layout.setSpacing(10)

        steam_tip = QLabel(
            "留空则自动探测（注册表 / 环境变量 / 常见安装位置）。"
            "如果程序找不到 Steam，或装了多个版本、绿色版而自动探测指错，"
            "在这里手动选择 Steam 客户端所在目录（该目录下应有 steamapps 文件夹）。",
            steam_group,
        )
        steam_tip.setObjectName("helpText")
        steam_tip.setWordWrap(True)
        s_layout.addWidget(steam_tip)

        steam_row = QHBoxLayout()
        steam_row.setSpacing(8)
        self.edit_steam_dir = QLineEdit(steam_group)
        self.edit_steam_dir.setObjectName("setEdit")
        self.edit_steam_dir.setPlaceholderText("例如 D:\\Steam 或 ~/.local/share/Steam（留空=自动探测）")
        self.edit_steam_dir.setToolTip("Steam 客户端根目录，其下应有 steamapps 文件夹")
        steam_row.addWidget(self.edit_steam_dir, 1)

        btn_browse = QPushButton("浏览…", steam_group)
        btn_browse.setObjectName("toolButton")
        btn_browse.setCursor(Qt.PointingHandCursor)
        btn_browse.setToolTip("选择 Steam 客户端所在目录")
        btn_browse.clicked.connect(self._browse_steam_dir)
        steam_row.addWidget(btn_browse)

        btn_clear = QPushButton("清空", steam_group)
        btn_clear.setObjectName("toolButton")
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.setToolTip("清空后恢复自动探测")
        btn_clear.clicked.connect(lambda: self.edit_steam_dir.clear())
        steam_row.addWidget(btn_clear)
        s_layout.addLayout(steam_row)
        layout.addWidget(steam_group)

        # ---- 工具与目录：原先挤在顶栏的一排按钮都收在这里 ----
        tools_title = QLabel("工具与目录", self)
        tools_title.setObjectName("sectionTitle")
        layout.addWidget(tools_title)

        tools_group = QWidget(self)
        tools_group.setObjectName("groupBox")
        t_layout = QVBoxLayout(tools_group)
        t_layout.setContentsMargins(14, 14, 14, 14)
        t_layout.setSpacing(10)

        # 启动时自动补齐配置：与下面的「立即同步配置」是同一套逻辑（现已永久停用）
        self.chk_auto_sync = QCheckBox("启动时自动从仓库同步缺失的配置", tools_group)
        if CONFIG_SYNC_PAUSED:
            # 配置已改为随安装包分发，勾了也不会生效；禁用并标注，
            # 避免用户以为设置没保存上或程序坏了。
            self.chk_auto_sync.setText(self.chk_auto_sync.text() + "（已停用）")
            self.chk_auto_sync.setEnabled(False)
            self.chk_auto_sync.setToolTip(
                f"配置同步已停用：{CONFIG_SYNC_PAUSE_REASON}。\n"
                "补丁库配置随每次 Release 的安装包一起分发，程序不再访问仓库拉配置；\n"
                "想增删补丁请直接改本机 config/ 目录里的 <APPID>.json，再重新扫描游戏库。"
            )
        t_layout.addWidget(self.chk_auto_sync)
        self.chk_auto_update = QCheckBox("启动时检查新版本（Release 频道）", tools_group)
        self.chk_auto_update.setToolTip(
            "发现新版本会弹窗提示，确认后自动下载、校验、替换并重启"
        )
        t_layout.addWidget(self.chk_auto_update)

        self.chk_prefer_aria2 = QCheckBox("优先用 aria2 下载补丁（断点续传、更快）", tools_group)
        self.chk_prefer_aria2.setToolTip(
            "关闭后改用内置下载器；aria2 不可用时也会自动回退到内置下载器"
        )
        t_layout.addWidget(self.chk_prefer_aria2)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        specs = [
            ("help", "配置说明", "config/<APPID>.json 的字段写法与完整示例", 0, 0),
            ("add_local", "本地添加…", "从本机补丁包生成一条新配置（自动刮削游戏资料）", 0, 1),
            ("open_config", "打开配置目录", "打开 config 文件夹，每个 APPID 一个 JSON 文件", 1, 0),
            ("open_downloads", "打开下载目录", "打开 downloads/<APPID>/，补丁包归档位置", 1, 1),
        ]
        if CONFIG_SYNC_PAUSED:
            # 配置同步已永久停用，手动入口整个隐藏（不是禁用，避免点了白等）。
            # 「检查更新」挪到左半格，其余空位正好放配置包的导入 / 导出两个按钮。
            specs += [
                ("check_update", "检查更新", "查询 Release 频道是否有新版本", 2, 0),
                ("import_bundle", "导入配置包",
                 "从 ZIP / 7z / tar.gz 等压缩包导入配置；已有的补丁自动跳过，同 APPID 只追加新补丁", 2, 1),
                ("export_bundle", "导出配置包",
                 "把本机 config/ 里的全部 <APPID>.json 打包成 ZIP，便于备份或分享", 3, 0),
                ("reload", "重新扫描游戏库", "重新读取 config/ 并刷新左侧游戏列表", 3, 1),
            ]
        else:
            specs += [
                ("sync_repo", "立即同步配置", "现在就检查仓库，补下载本地缺失的配置文件", 2, 0),
                ("check_update", "检查更新", "查询 Release 频道是否有新版本", 2, 1),
                ("import_bundle", "导入配置包",
                 "从 ZIP / 7z / tar.gz 等压缩包导入配置；已有的补丁自动跳过，同 APPID 只追加新补丁", 3, 0),
                ("export_bundle", "导出配置包",
                 "把本机 config/ 里的全部 <APPID>.json 打包成 ZIP，便于备份或分享", 3, 1),
                ("reload", "重新扫描游戏库", "重新读取 config/ 并刷新左侧游戏列表", 4, 0),
            ]
        self.tool_buttons: dict[str, QPushButton] = {}
        for key, text, tip, row, col in specs:
            btn = QPushButton(text, tools_group)
            btn.setObjectName("toolButton")
            btn.setToolTip(tip)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._run_tool(k))
            self.tool_buttons[key] = btn
            if key == "reload" and row == 4:
                grid.addWidget(btn, row, col, 1, 2)
            else:
                grid.addWidget(btn, row, col)
        t_layout.addLayout(grid)

        tools_hint = QLabel(
            "配置包用于离线备份与分享：导出把 config/ 里全部 <APPID>.json 打成 ZIP；"
            "导入支持 ZIP / 7z / RAR / tar.gz / 单份 JSON，已有的补丁会自动跳过，"
            "同一 APPID 只追加新补丁，导入后自动重新扫描游戏库。"
            "更新会下载并校验 Release 里的安装包再自动替换重启；"
            "「配置说明」「本地添加」和配置包导入导出都会先关掉设置窗口再打开。",
            tools_group,
        )
        tools_hint.setObjectName("helpText")
        tools_hint.setWordWrap(True)
        t_layout.addWidget(tools_hint)
        layout.addWidget(tools_group)
        layout.addStretch(1)

        # 按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.setObjectName("cancelButton")
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)
        self.btn_save = QPushButton("保存", self)
        self.btn_save.setObjectName("saveButton")
        self.btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(self.btn_save)
        layout.addLayout(btn_row)

    def _load_into_controls(self) -> None:
        s = self._settings
        self.chk_enabled.setChecked(s.proxy_enabled)
        idx = self.combo_type.findData(s.proxy_type if s.proxy_type in VALID_PROXY_TYPES else "http")
        self.combo_type.setCurrentIndex(max(idx, 0))
        self.edit_host.setText(s.proxy_host)
        self.edit_port.setText(str(s.proxy_port) if s.proxy_port else "")
        self._on_enabled_toggled(s.proxy_enabled)
        self.chk_auto_sync.setChecked(s.auto_sync_configs)
        self.chk_auto_update.setChecked(s.auto_check_update)
        self.chk_prefer_aria2.setChecked(s.prefer_aria2)
        self.edit_steam_dir.setText(s.steam_dir)

    def _browse_steam_dir(self) -> None:
        """选 Steam 根目录：从当前值或常见位置起步，确认后回填。"""
        import os
        from pathlib import Path

        start = self.edit_steam_dir.text().strip()
        if not start or not Path(start).expanduser().is_dir():
            candidates = [
                Path(os.environ.get("ProgramFiles(x86)", "")) / "Steam",
                Path(os.environ.get("ProgramFiles", "")) / "Steam",
                Path.home() / ".local" / "share" / "Steam",
            ]
            start = next((str(p) for p in candidates if p.is_dir()), str(Path.home()))
        chosen = QFileDialog.getExistingDirectory(self, "选择 Steam 客户端目录", start)
        if chosen:
            self.edit_steam_dir.setText(chosen)

    def _on_enabled_toggled(self, checked: bool) -> None:
        self.combo_type.setEnabled(checked)
        self.edit_host.setEnabled(checked)
        self.edit_port.setEnabled(checked)

    # 这些动作会再弹一个模态窗口，先把设置关掉（等同取消，不保存未保存的修改）。
    # 配置包的导入 / 导出会弹文件选择框与结果提示，也一并先关掉，避免三层模态叠着。
    _CLOSE_FIRST = {"help", "add_local", "import_bundle", "export_bundle"}

    def _run_tool(self, key: str) -> None:
        callback = self._tools.get(key)
        if callback is None:
            return
        if key in self._CLOSE_FIRST:
            self.reject()
            QTimer.singleShot(0, callback)
        else:
            callback()

    def _on_save(self) -> None:
        host = self.edit_host.text().strip()
        port_text = self.edit_port.text().strip()
        enabled = self.chk_enabled.isChecked()
        proxy_type = self.combo_type.currentData() or "http"

        if enabled:
            if not host:
                self._warn("请填写代理地址。")
                return
            if not port_text:
                self._warn("请填写代理端口。")
                return
            try:
                port = int(port_text)
            except ValueError:
                self._warn("端口必须是数字（1–65535）。")
                return
            if not (1 <= port <= 65535):
                self._warn("端口必须在 1–65535 之间。")
                return
        else:
            port = 0

        new_settings = Settings(
            # 内容模式由游戏库开关控制，这里整份原样保留（含「全部」档）
            content_mode=self._settings.content_mode,
            r18_mode=self._settings.r18_mode,
            # 界面语言由顶栏简繁开关控制：以磁盘上的最新值为准（对话框开着时也可能切过），
            # 否则保存代理设置会把语言退回对话框打开时的那一档
            language=Settings.load(self.root).language,
            # 启动同步开关由本对话框勾选框决定
            auto_sync_configs=self.chk_auto_sync.isChecked(),
            auto_check_update=self.chk_auto_update.isChecked(),
            prefer_aria2=self.chk_prefer_aria2.isChecked(),
            steam_dir=self.edit_steam_dir.text().strip(),
            # 「跳过此版本」是用户点过的一次性选择，别因为保存代理设置被清空
            skipped_version=self._settings.skipped_version,
            proxy_enabled=enabled,
            proxy_type=proxy_type,
            proxy_host=host,
            proxy_port=port,
        )
        new_settings.save(self.root)
        self._settings = new_settings
        self.accept()

    def _warn(self, message: str) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(self, "设置不完整", message)
