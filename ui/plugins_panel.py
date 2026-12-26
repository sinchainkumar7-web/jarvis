"""Extensions / Sandboxed Plugin Manager UI panel (Milestone 9)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core.plugin_manager import PluginError, PluginManager, PluginManifest
from security.auth_manager import AuthManager
from ui.files_panel import prompt_auth_if_pin_set


class PluginsPanel(QWidget):
    """Browse, inspect permissions/source, enable/disable, add, remove & run plugins."""

    audit_changed = Signal()

    def __init__(
        self,
        plugin_manager: PluginManager,
        auth_manager: Optional[AuthManager] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.manager = plugin_manager
        self.auth_manager = auth_manager
        self._plugins: list[PluginManifest] = []
        self._selected: Optional[PluginManifest] = None

        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel("EXTENSIONS & SANDBOXED PLUGINS")
        title.setObjectName("settingsTitle")
        top.addWidget(title)
        top.addStretch()

        badge = QLabel("SUBPROCESS ISOLATED")
        badge.setObjectName("statusBadge")
        badge.setProperty("state", "local")
        top.addWidget(badge)

        add_btn = QPushButton("+ Add Plugin Folder")
        add_btn.setObjectName("primaryBtn")
        add_btn.clicked.connect(self._on_add_plugin)
        top.addWidget(add_btn)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        top.addWidget(refresh_btn)
        outer.addLayout(top)

        banner = QFrame()
        banner.setStyleSheet(
            "background-color: #0f1319; border: 1px solid #293340; border-radius: 8px; padding: 6px;"
        )
        b_lay = QHBoxLayout(banner)
        b_lay.setContentsMargins(10, 4, 10, 4)
        b_lbl = QLabel(
            "Safety: Plugins default DISABLED hote hain aur alag subprocess (5s timeout, scrubbed env — "
            "no API keys leaked) me chalte hain. Note: ye full OS VM sandbox nahi hai — sirf reviewed plugins hi enable karein."
        )
        b_lbl.setStyleSheet("color: #fbbf24; font-size: 11px;")
        b_lbl.setWordWrap(True)
        b_lay.addWidget(b_lbl)
        outer.addWidget(banner)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Version", "Publisher", "Status"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setStyleSheet(
            "QTableWidget { background-color: #0b0e13; border: 1px solid #262f3a; border-radius: 8px; "
            "gridline-color: #0a1f38; color: #e6f6ff; }"
            "QHeaderView::section { background-color: #141921; color: #ff9c33; border: none; "
            "border-bottom: 1px solid #123357; padding: 6px; font-weight: 700; font-size: 11px; }"
            "QTableWidget::item:selected { background-color: #1c242e; color: #38d6ff; }"
        )
        self.table.itemSelectionChanged.connect(self._on_selected)
        splitter.addWidget(self.table)

        # Right inspector + test runner
        detail_box = QFrame()
        detail_box.setStyleSheet(
            "background-color: #0b0e13; border: 1px solid #262f3a; border-radius: 8px;"
        )
        d_lay = QVBoxLayout(detail_box)
        d_lay.setContentsMargins(12, 10, 12, 10)
        d_lay.setSpacing(8)

        self.meta_lbl = QLabel("Kisi plugin ko select karein permissions & source dekhne ke liye.")
        self.meta_lbl.setStyleSheet("color: #cdeaff; font-size: 12px;")
        self.meta_lbl.setWordWrap(True)
        d_lay.addWidget(self.meta_lbl)

        btn_row = QHBoxLayout()
        self.toggle_btn = QPushButton("Enable")
        self.toggle_btn.setObjectName("primaryBtn")
        self.toggle_btn.setEnabled(False)
        self.toggle_btn.clicked.connect(self._on_toggle_enabled)
        btn_row.addWidget(self.toggle_btn)

        self.source_btn = QPushButton("View Source")
        self.source_btn.setEnabled(False)
        self.source_btn.clicked.connect(self._on_view_source)
        btn_row.addWidget(self.source_btn)

        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setObjectName("dangerIconBtn")
        self.remove_btn.setEnabled(False)
        self.remove_btn.clicked.connect(self._on_remove_plugin)
        btn_row.addWidget(self.remove_btn)
        btn_row.addStretch()
        d_lay.addLayout(btn_row)

        run_row = QHBoxLayout()
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("Plugin input (e.g. 25 * 4 + 12 ya 5 km to m)")
        run_row.addWidget(self.input_edit, stretch=1)

        self.run_btn = QPushButton("Run Plugin")
        self.run_btn.setObjectName("primaryBtn")
        self.run_btn.setEnabled(False)
        self.run_btn.clicked.connect(self._on_run_plugin)
        run_row.addWidget(self.run_btn)
        d_lay.addLayout(run_row)

        self.output_browser = QTextBrowser()
        self.output_browser.setStyleSheet(
            "background-color: #07090c; border: 1px solid #232b35; border-radius: 6px; "
            "color: #dcefff; font-family: Consolas, 'Segoe UI', monospace; font-size: 12px; padding: 8px;"
        )
        d_lay.addWidget(self.output_browser, stretch=1)
        splitter.addWidget(detail_box)
        splitter.setSizes([380, 460])
        outer.addWidget(splitter, stretch=1)

    def refresh(self) -> None:
        self._plugins = self.manager.list_plugins()
        self._selected = None
        self.toggle_btn.setEnabled(False)
        self.source_btn.setEnabled(False)
        self.remove_btn.setEnabled(False)
        self.run_btn.setEnabled(False)

        self.table.setRowCount(len(self._plugins))
        for row, plugin in enumerate(self._plugins):
            self.table.setItem(row, 0, QTableWidgetItem(plugin.name))
            self.table.setItem(row, 1, QTableWidgetItem(plugin.version))
            self.table.setItem(row, 2, QTableWidgetItem(plugin.publisher))
            st_item = QTableWidgetItem("ENABLED" if plugin.enabled else "DISABLED")
            st_item.setForeground(Qt.GlobalColor.green if plugin.enabled else Qt.GlobalColor.gray)
            self.table.setItem(row, 3, st_item)

    def _on_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        idx = rows[0].row()
        if not (0 <= idx < len(self._plugins)):
            return
        plugin = self._plugins[idx]
        self._selected = plugin
        perms = ", ".join(plugin.permissions) if plugin.permissions else "NONE (zero file/network access)"
        self.meta_lbl.setText(
            f"<b>{plugin.name}</b> v{plugin.version} — by {plugin.publisher}<br>"
            f"{plugin.description}<br>"
            f"<span style='color:#fbbf24;'>Requested Permissions:</span> {perms}"
        )
        self.toggle_btn.setEnabled(True)
        self.toggle_btn.setText("Disable" if plugin.enabled else "Enable")
        self.source_btn.setEnabled(True)
        self.remove_btn.setEnabled(True)
        self.run_btn.setEnabled(plugin.enabled)
        if plugin.sample_input and not self.input_edit.text().strip():
            self.input_edit.setText(plugin.sample_input)

    def _on_toggle_enabled(self) -> None:
        if self._selected is None:
            return
        target_state = not self._selected.enabled
        if target_state:
            perms = ", ".join(self._selected.permissions) if self._selected.permissions else "NONE"
            ans = QMessageBox.question(
                self,
                "Enable Plugin Permission Review",
                f"Plugin: {self._selected.name} v{self._selected.version}\n"
                f"Publisher: {self._selected.publisher}\n"
                f"Permissions: {perms}\n\n"
                "Kya aapne plugin source review kar liya hai aur isse enable karna chahte hain?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            if not prompt_auth_if_pin_set(self, self.auth_manager, f"ENABLE_PLUGIN:{self._selected.plugin_id}"):
                self.audit_changed.emit()
                return
        try:
            updated = self.manager.set_enabled(self._selected.plugin_id, target_state)
        except PluginError as exc:
            QMessageBox.warning(self, "Plugin Blocked", str(exc))
            self.audit_changed.emit()
            return
        self.audit_changed.emit()
        self.output_browser.setPlainText(
            f"Plugin '{updated.name}' is now {'ENABLED' if updated.enabled else 'DISABLED'}."
        )
        self.refresh()

    def _on_view_source(self) -> None:
        if self._selected is None:
            return
        try:
            code = self.manager.read_source(self._selected.plugin_id)
        except PluginError as exc:
            QMessageBox.warning(self, "Source Error", str(exc))
            return
        self.output_browser.setPlainText(f"[SOURCE: {self._selected.entry_file}]\n" + "-" * 52 + "\n" + code)

    def _on_run_plugin(self) -> None:
        if self._selected is None:
            return
        try:
            out = self.manager.run_plugin(self._selected.plugin_id, self.input_edit.text().strip())
        except PluginError as exc:
            QMessageBox.warning(self, "Plugin Error", str(exc))
            self.audit_changed.emit()
            return
        self.audit_changed.emit()
        self.output_browser.setPlainText(f"[PLUGIN OUTPUT — {self._selected.name}]\n{out}")

    def _on_add_plugin(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Plugin Folder (manifest.json)", str(Path.home()))
        if not folder:
            return
        try:
            added = self.manager.install_from_folder(folder)
        except PluginError as exc:
            QMessageBox.warning(self, "Add Plugin Failed", str(exc))
            return
        self.audit_changed.emit()
        self.refresh()
        QMessageBox.information(
            self,
            "Plugin Added (DISABLED)",
            f"'{added.name}' add ho gaya hai (safety ke liye DISABLED hai).\n"
            "Source aur permissions review karke hi Enable karein.",
        )

    def _on_remove_plugin(self) -> None:
        if self._selected is None:
            return
        ans = QMessageBox.question(
            self,
            "Remove Plugin",
            f"Kya aap plugin '{self._selected.name}' remove karna chahte hain?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        if not prompt_auth_if_pin_set(self, self.auth_manager, f"REMOVE_PLUGIN:{self._selected.plugin_id}"):
            self.audit_changed.emit()
            return
        self.manager.remove_plugin(self._selected.plugin_id)
        self.audit_changed.emit()
        self.refresh()
