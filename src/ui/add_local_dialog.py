"""「本地添加」向导：选补丁 → 填 APPID 或选安装目录 → 自动生成配置并刮削。

三步合在一个对话框里，字段都可直接改；真正干活的是 AddEntryWorker，
界面只负责收集输入、显示日志、把结果交回主窗口。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
)

from .. import local_add, steam
from ..settings import Settings
from .theme import QSS
from .workers import AddEntryWorker

DIALOG_QSS = QSS + """
QDialog { background-color: #1b2838; }
QGroupBox#addGroup {
    border: 1px solid #2a3d50; border-radius: 4px; margin-top: 15px;
    padding: 14px 10px 10px; font-weight: 600; color: #ffffff;
}
QGroupBox#addGroup::title {
    subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #66c0f4;
}
QLabel#addHint { color: #8f98a0; font-size: 11px; }
QLabel#addStatus { color: #66c0f4; font-size: 11px; }
QLineEdit {
    background-color: #101822; border: 1px solid #2a3d50; border-radius: 3px;
    padding: 6px 8px; color: #c7d5e0; selection-background-color: #1a9fff;
}
QLineEdit:focus { border-color: #1a9fff; }
QLineEdit:disabled { color: #77848d; }
QTableWidget {
    background-color: #101822; border: 1px solid #2a3d50; border-radius: 3px;
    color: #c7d5e0; gridline-color: #22303f;
}
QHeaderView::section {
    background-color: #1b3a55; color: #c7d5e0; border: none;
    padding: 5px 6px; font-weight: 600;
}
QComboBox {
    background-color: #101822; border: 1px solid #2a3d50; border-radius: 3px;
    padding: 4px 8px; color: #c7d5e0;
}
QComboBox QAbstractItemView {
    background-color: #2a475e; color: #ffffff; selection-background-color: #3b6383;
}
QTextEdit#addLog {
    background-color: #101822; border: 1px solid #2a3d50; border-radius: 3px;
    color: #9fb6c9; font-family: Consolas, "Microsoft YaHei", monospace; font-size: 11px;
}
QProgressBar#addProgress {
    background-color: #101822; border: 1px solid #2a3d50; border-radius: 3px;
    height: 8px; text-align: center;
}
QProgressBar#addProgress::chunk { background-color: #1a9fff; border-radius: 2px; }
"""


class AddLocalDialog(QDialog):
    """返回 result: local_add.AddEntryResult | None（用户取消时为 None）。"""

    LOCAL_PACKAGE_FILTER = (
        "补丁包 (*.zip *.7z *.rar *.exe *.msi);;压缩包 (*.zip *.7z *.rar);;所有文件 (*.*)"
    )

    def __init__(self, root: Path, steam_info: steam.SteamInfo, parent=None):
        super().__init__(parent)
        self.root = Path(root)
        self.config_dir = self.root / "config"
        self.steam_info = steam_info
        self._specs: list[local_add.LocalPatchSpec] = []
        self._worker: AddEntryWorker | None = None
        self._running = False
        self._cancelled = False
        self.result: local_add.AddEntryResult | None = None
        self.final_summary = ""

        self.setWindowTitle("本地添加 · 从补丁包生成配置")
        self.setStyleSheet(DIALOG_QSS)
        self.resize(780, 730)
        self.setMinimumSize(700, 600)
        self._build_ui()
        self._update_ok()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        title = QLabel("本地添加", self)
        title.setStyleSheet("color:#ffffff; font-size:18px; font-weight:600;")
        outer.addWidget(title)
        hint = QLabel(
            "① 选择本机补丁包  →  ② 输入 APPID 或选择安装目录（自动反查 APPID）  →  "
            "③ 自动刮削游戏名 / 头图 / R18 标记并生成 config/<APPID>.json",
            self,
        )
        hint.setObjectName("addHint")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        outer.addWidget(self._build_files_group(), 3)
        outer.addWidget(self._build_game_group())
        outer.addWidget(self._build_run_group())
        self._inputs = [
            self.btn_add_files, self.btn_remove, self.file_table,
            self.appid_edit, self.dir_edit, self.btn_browse,
            self.name_edit, self.chk_r18, self.chk_scrape, self.chk_move,
        ]

    def _build_files_group(self) -> QGroupBox:
        group = QGroupBox("① 选择补丁包", self)
        group.setObjectName("addGroup")
        layout = QVBoxLayout(group)
        layout.setSpacing(8)

        row = QHBoxLayout()
        self.btn_add_files = QPushButton("添加补丁文件…", group)
        self.btn_add_files.setObjectName("secondaryButton")
        self.btn_add_files.clicked.connect(self._add_files)
        row.addWidget(self.btn_add_files)
        self.btn_remove = QPushButton("移除选中", group)
        self.btn_remove.setObjectName("secondaryButton")
        self.btn_remove.clicked.connect(self._remove_selected)
        row.addWidget(self.btn_remove)
        row.addStretch(1)
        tip = QLabel("可多选；名称 / 类型 / 分类会从文件名自动识别，双击可修改", group)
        tip.setObjectName("addHint")
        row.addWidget(tip)
        layout.addLayout(row)

        self.file_table = QTableWidget(0, 4, group)
        self.file_table.setHorizontalHeaderLabels(["补丁文件", "补丁名称", "类型", "分类"])
        self.file_table.verticalHeader().setVisible(False)
        self.file_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.file_table.setEditTriggers(QTableWidget.DoubleClicked | QTableWidget.SelectedClicked)
        header = self.file_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.file_table.setMinimumHeight(150)
        layout.addWidget(self.file_table, 1)
        return group

    def _build_game_group(self) -> QGroupBox:
        group = QGroupBox("② 定位游戏", self)
        group.setObjectName("addGroup")
        layout = QVBoxLayout(group)
        layout.setSpacing(8)

        appid_row = QHBoxLayout()
        appid_label = QLabel("APPID", group)
        appid_label.setFixedWidth(68)
        appid_row.addWidget(appid_label)
        self.appid_edit = QLineEdit(group)
        self.appid_edit.setPlaceholderText("Steam APPID，纯数字；留空则由安装目录自动反查")
        self.appid_edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d*")))
        self.appid_edit.textChanged.connect(self._on_appid_changed)
        appid_row.addWidget(self.appid_edit, 1)
        layout.addLayout(appid_row)

        dir_row = QHBoxLayout()
        dir_label = QLabel("安装目录", group)
        dir_label.setFixedWidth(68)
        dir_row.addWidget(dir_label)
        self.dir_edit = QLineEdit(group)
        self.dir_edit.setPlaceholderText("可选：选择游戏安装目录，程序会从 appmanifest 反查 APPID")
        dir_row.addWidget(self.dir_edit, 1)
        self.btn_browse = QPushButton("浏览…", group)
        self.btn_browse.setObjectName("secondaryButton")
        self.btn_browse.clicked.connect(self._browse_dir)
        dir_row.addWidget(self.btn_browse)
        layout.addLayout(dir_row)

        self.detect_label = QLabel("填入 APPID 或选择目录后，这里会显示自动探测结果。", group)
        self.detect_label.setObjectName("addStatus")
        self.detect_label.setWordWrap(True)
        layout.addWidget(self.detect_label)

        name_row = QHBoxLayout()
        name_label = QLabel("游戏名称", group)
        name_label.setFixedWidth(68)
        name_row.addWidget(name_label)
        self.name_edit = QLineEdit(group)
        self.name_edit.setPlaceholderText("留空 = 使用自动刮削到的 Steam 中文名")
        name_row.addWidget(self.name_edit, 1)
        layout.addLayout(name_row)

        checks = QHBoxLayout()
        self.chk_scrape = QCheckBox("生成时联网刮削游戏名 / 头图 / 成人标记", group)
        self.chk_scrape.setChecked(True)
        self.chk_scrape.setToolTip(
            "读取 Steam 商店 appdetails，并把头图缓存到 cache/headers/<APPID>.jpg；"
            "联网失败也不影响生成配置。"
        )
        checks.addWidget(self.chk_scrape)
        checks.addStretch(1)
        layout.addLayout(checks)

        checks2 = QHBoxLayout()
        self.chk_r18 = QCheckBox("游戏本体为 R18 内容（一般向档隐藏）", group)
        self.chk_move = QCheckBox("移动补丁包到 downloads/（不勾选则复制）", group)
        self.chk_move.setChecked(True)
        checks2.addWidget(self.chk_r18)
        checks2.addStretch(1)
        checks2.addWidget(self.chk_move)
        layout.addLayout(checks2)
        return group

    def _build_run_group(self) -> QGroupBox:
        group = QGroupBox("③ 自动生成", self)
        group.setObjectName("addGroup")
        layout = QVBoxLayout(group)
        layout.setSpacing(8)

        self.status_label = QLabel("就绪", group)
        self.status_label.setObjectName("addStatus")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.progress = QProgressBar(group)
        self.progress.setObjectName("addProgress")
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)

        self.log_view = QTextEdit(group)
        self.log_view.setObjectName("addLog")
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(92)
        layout.addWidget(self.log_view)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("取消", group)
        self.btn_cancel.setObjectName("secondaryButton")
        self.btn_cancel.clicked.connect(self._on_cancel)
        buttons.addWidget(self.btn_cancel)
        self.btn_ok = QPushButton("生成配置", group)
        self.btn_ok.setObjectName("installButton")
        self.btn_ok.clicked.connect(self._on_generate)
        buttons.addWidget(self.btn_ok)
        layout.addLayout(buttons)
        return group

    # ------------------------------------------------------------ 补丁表格
    def _append_row(self, spec: local_add.LocalPatchSpec) -> None:
        row = self.file_table.rowCount()
        self.file_table.insertRow(row)
        file_item = QTableWidgetItem(spec.source.name)
        file_item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        file_item.setToolTip(str(spec.source))
        self.file_table.setItem(row, 0, file_item)
        self.file_table.setItem(row, 1, QTableWidgetItem(spec.name))

        type_combo = QComboBox(self.file_table)
        type_combo.addItem("压缩包 · 直装", "archive")
        type_combo.addItem("安装包 · 手动执行", "installer")
        type_combo.setCurrentIndex(0 if spec.type == "archive" else 1)
        self.file_table.setCellWidget(row, 2, type_combo)

        cat_combo = QComboBox(self.file_table)
        for label, value in (("语言包", "language"), ("R18 包", "r18"), ("其他补丁", "other")):
            cat_combo.addItem(label, value)
        idx = cat_combo.findData(spec.category)
        cat_combo.setCurrentIndex(max(idx, 0))
        self.file_table.setCellWidget(row, 3, cat_combo)

    def _add_files(self) -> None:
        start = str(Path.home() / "Downloads")
        if not Path(start).is_dir():
            start = str(Path.home())
        chosen, _ = QFileDialog.getOpenFileNames(
            self, "选择本机补丁包（可多选）", start, self.LOCAL_PACKAGE_FILTER
        )
        added = 0
        for name in chosen:
            path = Path(name)
            if not path.is_file() or any(s.source == path for s in self._specs):
                continue
            spec = local_add.guess_patch_spec(path)
            self._specs.append(spec)
            self._append_row(spec)
            added += 1
        if added:
            self.status_label.setText(f"已添加 {added} 个补丁包，可双击「补丁名称」修改。")
        self._update_ok()

    def _remove_selected(self) -> None:
        row = self.file_table.currentRow()
        if row < 0 or row >= len(self._specs):
            return
        self.file_table.removeRow(row)
        self._specs.pop(row)
        self._update_ok()

    def _collect_specs(self) -> list[local_add.LocalPatchSpec]:
        out: list[local_add.LocalPatchSpec] = []
        for row, spec in enumerate(self._specs):
            name_item = self.file_table.item(row, 1)
            type_combo = self.file_table.cellWidget(row, 2)
            cat_combo = self.file_table.cellWidget(row, 3)
            spec.name = (name_item.text().strip() if name_item else "") or spec.source.name
            if isinstance(type_combo, QComboBox):
                spec.type = type_combo.currentData()
            if isinstance(cat_combo, QComboBox):
                spec.category = cat_combo.currentData()
            out.append(spec)
        return out

    # ------------------------------------------------------------ 游戏定位
    def _on_appid_changed(self, text: str) -> None:
        text = (text or "").strip()
        if not text.isdigit():
            self._update_ok()
            return
        result = steam.locate_game(text, self.steam_info, "")
        if result.found:
            self.detect_label.setText(
                f"APPID {text}：{result.reason} → {result.path}"
                + (f"（{result.manifest_name}）" if result.manifest_name else "")
            )
        else:
            self.detect_label.setText(f"APPID {text}：{result.reason}")
        self._update_ok()

    def _browse_dir(self) -> None:
        start = str(Path.home())
        for lib in self.steam_info.libraries:
            common = Path(lib) / "steamapps" / "common"
            if common.is_dir():
                start = str(common)
                break
        chosen = QFileDialog.getExistingDirectory(self, "选择游戏安装目录", start)
        if not chosen:
            return
        self.dir_edit.setText(chosen)
        match = local_add.detect_appid_from_dir(chosen, self.steam_info.libraries)
        if match.ok:
            self.appid_edit.setText(match.appid)
            extra = f"「{match.name}」" if match.name else ""
            self.detect_label.setText(f"{match.reason} {extra}；安装目录会写入配置。")
        else:
            self.appid_edit.clear()
            self.detect_label.setText(
                f"{match.reason} 生成时会按目录名「{Path(chosen).name}」联网搜索 APPID，"
                "也可以直接在上面填 APPID。"
            )
        self._update_ok()

    def _update_ok(self) -> None:
        has_target = bool(self.appid_edit.text().strip() or self.dir_edit.text().strip())
        self.btn_ok.setEnabled(bool(self._specs) and has_target and not self._running)

    # ------------------------------------------------------------ 生成配置
    def _on_generate(self) -> None:
        specs = self._collect_specs()
        if not specs:
            QMessageBox.warning(self, "还没选补丁", "请先添加至少一个本机补丁包。")
            return
        appid = self.appid_edit.text().strip()
        install_dir = self.dir_edit.text().strip()
        if not appid and not install_dir:
            QMessageBox.warning(
                self, "缺少定位信息",
                "请填写 APPID，或选择游戏安装目录让程序自动反查 APPID。",
            )
            return
        if appid and not appid.isdigit():
            QMessageBox.warning(self, "APPID 无效", "APPID 必须是纯数字。")
            return
        if install_dir and not Path(install_dir).is_dir():
            QMessageBox.warning(self, "目录无效", f"安装目录不存在：\n{install_dir}")
            return
        if appid and (self.config_dir / f"{appid}.json").exists():
            answer = QMessageBox.question(
                self,
                "配置已存在",
                f"config/{appid}.json 已存在。\n\n"
                f"将把 {len(specs)} 个补丁追加到这份配置，保留原有游戏名、备注与补丁。\n\n继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if answer != QMessageBox.Yes:
                return

        request = local_add.AddEntryRequest(
            root=self.root,
            appid=appid,
            game_name=self.name_edit.text().strip(),
            install_dir=install_dir,
            r18=self.chk_r18.isChecked(),
            notes="",
            patches=specs,
            move_files=self.chk_move.isChecked(),
            scrape=self.chk_scrape.isChecked(),
            proxies=Settings.load(self.root).proxies(),
            steam_info=self.steam_info,
        )
        self._cancelled = False
        self.log_view.clear()
        self._set_running(True)
        self._worker = AddEntryWorker(request, self)
        self._worker.log.connect(self._on_log)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_log(self, message: str) -> None:
        self.log_view.append(message)
        self.status_label.setText(message)

    def _on_done(self, success: bool, summary: str, _appid: str) -> None:
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.wait(1000)          # 等 run() 真正退出，避免线程对象被提前销毁
        self._set_running(False)
        if success:
            self.result = worker.result if worker else None
            self.final_summary = summary
            self.accept()
            return
        if self._cancelled:
            self.reject()
            return
        self.status_label.setText(summary)
        QMessageBox.warning(self, "生成失败", summary)

    def _set_running(self, running: bool) -> None:
        self._running = running
        for widget in self._inputs:
            widget.setEnabled(not running)
        self.progress.setRange(0, 0 if running else 1)
        if not running:
            self.progress.setValue(0)
            self.btn_cancel.setEnabled(True)
        self.status_label.setText("正在反查 APPID / 刮削资料 / 归档补丁包 …" if running else "就绪")
        self._update_ok()

    def _on_cancel(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._cancelled = True
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)
            self.status_label.setText("正在取消 …")
            return
        self.reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._worker is not None and self._worker.isRunning():
            self._on_cancel()
            event.ignore()
            return
        super().closeEvent(event)
