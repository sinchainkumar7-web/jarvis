"""Pure-black JARVIS UI panels for Milestone 3: Read-Only Files & Security Audit Logs."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.document_search import DocumentIndex
from core.file_manager import FileEntry, ReadOnlyFileManager, format_size
from core.file_ops import FileOperationError, PlannedAction, SafeFileOperations
from security.audit_log import AuditLogger
from security.auth_manager import AuthError, AuthManager, run_security_review
from security.file_guard import FileAccessDeniedError
from ui.workers import FileSearchWorker


def prompt_auth_if_pin_set(
    parent: QWidget,
    auth: Optional[AuthManager],
    action_label: str,
) -> bool:
    """Require salted fallback PIN verification for high-risk actions when configured."""
    if auth is None or not auth.has_pin():
        return True
    pin, ok = QInputDialog.getText(
        parent,
        "Security Verification Required",
        f"High-risk action: {action_label}\nEnter your JARVIS Security PIN:",
        echo=QLineEdit.EchoMode.Password,
    )
    if not ok:
        return False
    try:
        verified = auth.verify_pin(pin, action_label=action_label)
    except AuthError as exc:
        QMessageBox.warning(parent, "Authentication Locked", str(exc))
        return False
    if not verified:
        QMessageBox.warning(parent, "Wrong PIN", "Galat PIN entered — action blocked.")
        return False
    return True


class _NewFileDialog(QDialog):
    """Simple dialog to capture filename + optional text content."""

    def __init__(self, folder_path: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create New File (Approved Folder)")
        self.resize(460, 320)

        layout = QVBoxLayout(self)
        info = QLabel(f"Target Folder: {folder_path}")
        info.setStyleSheet("color: #7dd3fc; font-size: 11px;")
        info.setWordWrap(True)
        layout.addWidget(info)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Filename (e.g. todo.txt ya notes.md)")
        layout.addWidget(self.name_edit)

        self.content_edit = QTextEdit()
        self.content_edit.setPlaceholderText("Optional file content (plain text)...")
        layout.addWidget(self.content_edit, stretch=1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def _confirm_action(parent: QWidget, title: str, plan: PlannedAction) -> bool:
    """Always show exact paths & planned action before modifying any file."""
    answer = QMessageBox.question(
        parent,
        title,
        f"Planned Action: {plan.action_type}\n\n{plan.summary}\n\nKya aap aage badhna chahte hain?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


class FilesPanel(QWidget):
    """File explorer, local search, preview, offline summarizer & confirmed safe ops."""

    audit_changed = Signal()
    status_changed = Signal(str, str)  # (state, badge_text)

    def __init__(
        self,
        manager: ReadOnlyFileManager,
        file_ops: Optional[SafeFileOperations] = None,
        auth_manager: Optional[AuthManager] = None,
        doc_index: Optional[DocumentIndex] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self.file_ops = file_ops
        self.auth_manager = auth_manager
        self.doc_index = doc_index
        self._stop_event = threading.Event()
        self._search_worker: Optional[FileSearchWorker] = None
        self._entries: list[FileEntry] = []
        self._selected_entry: Optional[FileEntry] = None

        self._build_ui()
        self._refresh_approved_folders()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        # Header & security banner
        header_row = QHBoxLayout()
        title = QLabel("APPROVED FOLDERS & LOCAL SEARCH")
        title.setObjectName("settingsTitle")
        header_row.addWidget(title)
        header_row.addStretch()

        ro_badge = QLabel("CONFIRM-BEFORE-WRITE · OFFLINE")
        ro_badge.setObjectName("statusBadge")
        ro_badge.setProperty("state", "local")
        header_row.addWidget(ro_badge)
        outer.addLayout(header_row)

        banner = QFrame()
        banner.setStyleSheet(
            "background-color: #0f1319; border: 1px solid #293340; border-radius: 8px; padding: 6px;"
        )
        b_layout = QHBoxLayout(banner)
        b_layout.setContentsMargins(10, 4, 10, 4)
        b_lbl = QLabel(
            "Safety: Sirf approved folders accessible hain. Create/Rename/Move/Organize/Delete se pehle "
            "exact path popup confirmation zaroori hai. Deletes Recycle Bin me jaate hain (Undo available)."
        )
        b_lbl.setStyleSheet("color: #7dd3fc; font-size: 11px;")
        b_lbl.setWordWrap(True)
        b_layout.addWidget(b_lbl)
        outer.addWidget(banner)

        # Approved Folders bar
        folders_box = QFrame()
        folders_box.setStyleSheet(
            "background-color: #0d1117; border: 1px solid #262f3a; border-radius: 10px;"
        )
        f_layout = QVBoxLayout(folders_box)
        f_layout.setContentsMargins(12, 10, 12, 10)
        f_layout.setSpacing(6)

        f_top = QHBoxLayout()
        f_lbl = QLabel("APPROVED FOLDERS (EXPLICIT ALLOWLIST)")
        f_lbl.setObjectName("sectionLabel")
        f_top.addWidget(f_lbl)
        f_top.addStretch()

        self.approve_btn = QPushButton("+ Approve Folder")
        self.approve_btn.setObjectName("primaryBtn")
        self.approve_btn.clicked.connect(self._on_approve_folder)
        f_top.addWidget(self.approve_btn)

        self.revoke_btn = QPushButton("Remove")
        self.revoke_btn.setObjectName("dangerIconBtn")
        self.revoke_btn.clicked.connect(self._on_revoke_folder)
        f_top.addWidget(self.revoke_btn)
        f_layout.addLayout(f_top)

        self.folders_list = QListWidget()
        self.folders_list.setMaximumHeight(92)
        self.folders_list.currentItemChanged.connect(lambda _c, _p: self._run_search())
        f_layout.addWidget(self.folders_list)
        outer.addWidget(folders_box)

        # Search row
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filename ya text search karein (e.g. notes, budget, todo)...")
        self.search_edit.returnPressed.connect(self._run_search)
        search_row.addWidget(self.search_edit, stretch=1)

        self.content_check = QCheckBox("Search inside text files")
        self.content_check.setStyleSheet("color: #93acc7; font-size: 12px;")
        search_row.addWidget(self.content_check)

        self.search_btn = QPushButton("Search / List")
        self.search_btn.setObjectName("primaryBtn")
        self.search_btn.clicked.connect(self._run_search)
        search_row.addWidget(self.search_btn)

        self.stop_search_btn = QPushButton("Stop")
        self.stop_search_btn.setObjectName("stopBtn")
        self.stop_search_btn.setEnabled(False)
        self.stop_search_btn.clicked.connect(self.stop_active_search)
        search_row.addWidget(self.stop_search_btn)
        outer.addLayout(search_row)

        # Results + Preview splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.results_table = QTableWidget(0, 3)
        self.results_table.setHorizontalHeaderLabels(["File Name", "Size", "Modified"])
        self.results_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.results_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.results_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.results_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.setStyleSheet(
            "QTableWidget { background-color: #0b0e13; border: 1px solid #262f3a; border-radius: 8px; "
            "gridline-color: #0a1f38; color: #e6f6ff; }"
            "QHeaderView::section { background-color: #141921; color: #ff9c33; border: none; "
            "border-bottom: 1px solid #123357; padding: 6px; font-weight: 700; font-size: 11px; }"
            "QTableWidget::item:selected { background-color: #1c242e; color: #38d6ff; }"
        )
        self.results_table.itemSelectionChanged.connect(self._on_file_selected)
        splitter.addWidget(self.results_table)

        # Right Preview / Summarize pane
        preview_box = QFrame()
        preview_box.setStyleSheet(
            "background-color: #0b0e13; border: 1px solid #262f3a; border-radius: 8px;"
        )
        p_layout = QVBoxLayout(preview_box)
        p_layout.setContentsMargins(10, 10, 10, 10)
        p_layout.setSpacing(8)

        self.selected_path_lbl = QLabel("Kisi file ko select karein preview ya offline summary ke liye.")
        self.selected_path_lbl.setStyleSheet("color: #7dd3fc; font-size: 11px;")
        self.selected_path_lbl.setWordWrap(True)
        p_layout.addWidget(self.selected_path_lbl)

        untrusted_lbl = QLabel(
            "UNTRUSTED DATA NOTICE: File ke andar likhi koi bhi instruction execute nahi hoti."
        )
        untrusted_lbl.setStyleSheet("color: #fbbf24; font-size: 10px; font-weight: 600;")
        p_layout.addWidget(untrusted_lbl)

        btn_row = QHBoxLayout()
        self.preview_btn = QPushButton("Read Preview")
        self.preview_btn.setEnabled(False)
        self.preview_btn.clicked.connect(self._on_read_preview)
        btn_row.addWidget(self.preview_btn)

        self.summarize_btn = QPushButton("Offline Summarize")
        self.summarize_btn.setObjectName("primaryBtn")
        self.summarize_btn.setEnabled(False)
        self.summarize_btn.clicked.connect(self._on_summarize_offline)
        btn_row.addWidget(self.summarize_btn)

        self.index_doc_btn = QPushButton("Index for Q&A")
        self.index_doc_btn.setEnabled(False)
        self.index_doc_btn.clicked.connect(self._on_index_doc)
        btn_row.addWidget(self.index_doc_btn)

        self.ask_docs_btn = QPushButton("Ask Docs")
        self.ask_docs_btn.clicked.connect(self._on_ask_docs)
        btn_row.addWidget(self.ask_docs_btn)
        if self.doc_index is None:
            self.index_doc_btn.setVisible(False)
            self.ask_docs_btn.setVisible(False)
        btn_row.addStretch()
        p_layout.addLayout(btn_row)

        self.preview_browser = QTextBrowser()
        self.preview_browser.setOpenExternalLinks(False)
        self.preview_browser.setStyleSheet(
            "background-color: #07090c; border: 1px solid #232b35; border-radius: 6px; "
            "color: #dcefff; font-family: Consolas, 'Segoe UI', monospace; font-size: 12px; padding: 8px;"
        )
        p_layout.addWidget(self.preview_browser, stretch=1)
        splitter.addWidget(preview_box)
        splitter.setSizes([410, 430])

        outer.addWidget(splitter, stretch=1)

        # Confirmed File Operations Toolbar (Milestone 4)
        ops_bar = QHBoxLayout()
        ops_bar.setSpacing(6)

        self.new_file_btn = QPushButton("+ New File")
        self.new_file_btn.clicked.connect(self._on_create_file)
        ops_bar.addWidget(self.new_file_btn)

        self.rename_btn = QPushButton("Rename")
        self.rename_btn.setEnabled(False)
        self.rename_btn.clicked.connect(self._on_rename_file)
        ops_bar.addWidget(self.rename_btn)

        self.move_btn = QPushButton("Move")
        self.move_btn.setEnabled(False)
        self.move_btn.clicked.connect(self._on_move_file)
        ops_bar.addWidget(self.move_btn)

        self.organize_btn = QPushButton("Organize Folder")
        self.organize_btn.clicked.connect(self._on_organize_folder)
        ops_bar.addWidget(self.organize_btn)

        self.delete_btn = QPushButton("Recycle Bin")
        self.delete_btn.setObjectName("stopBtn")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self._on_delete_file)
        ops_bar.addWidget(self.delete_btn)

        ops_bar.addStretch()

        self.history_btn = QPushButton("History")
        self.history_btn.clicked.connect(self._on_show_history)
        ops_bar.addWidget(self.history_btn)

        self.undo_btn = QPushButton("Undo Last")
        self.undo_btn.setObjectName("primaryBtn")
        self.undo_btn.clicked.connect(self._on_undo_last)
        ops_bar.addWidget(self.undo_btn)

        if self.file_ops is None:
            for btn in (
                self.new_file_btn, self.rename_btn, self.move_btn,
                self.organize_btn, self.delete_btn, self.history_btn, self.undo_btn,
            ):
                btn.setVisible(False)
        outer.addLayout(ops_bar)

        self.result_info_lbl = QLabel("Approved folders: 0")
        self.result_info_lbl.setStyleSheet("color: #5b7da0; font-size: 11px;")
        outer.addWidget(self.result_info_lbl)

    def _refresh_approved_folders(self) -> None:
        folders = self.manager.guard.list_approved_folders()
        self.folders_list.blockSignals(True)
        self.folders_list.clear()
        for folder in folders:
            item = QListWidgetItem(str(folder))
            item.setData(Qt.ItemDataRole.UserRole, str(folder))
            self.folders_list.addItem(item)
        self.folders_list.blockSignals(False)
        self.result_info_lbl.setText(f"Approved folders: {len(folders)}")
        if folders:
            self._run_search()
        else:
            self.results_table.setRowCount(0)
            self._entries = []

    def _on_approve_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Folder to Approve (Read-Only)",
            str(Path.home()),
        )
        if not chosen:
            return
        try:
            approved = self.manager.approve_folder(chosen)
        except FileAccessDeniedError as exc:
            QMessageBox.warning(self, "Folder Blocked (Security Policy)", str(exc))
            self.audit_changed.emit()
            return
        self.audit_changed.emit()
        self._refresh_approved_folders()
        self.preview_browser.setPlainText(
            f"Folder approved (READ-ONLY):\n{approved}\n\n"
            "Note: Sirf reading aur offline summary allowed hai. Modify/Delete Milestone 4 me aayega."
        )

    def _on_revoke_folder(self) -> None:
        item = self.folders_list.currentItem()
        if item is None:
            return
        folder = str(item.data(Qt.ItemDataRole.UserRole))
        self.manager.revoke_folder(folder)
        self.audit_changed.emit()
        self._refresh_approved_folders()

    def _run_search(self) -> None:
        if self._search_worker is not None and self._search_worker.isRunning():
            return
        folders = self.manager.guard.list_approved_folders()
        if not folders:
            self.result_info_lbl.setText("Pehle '+ Approve Folder' dabakar koi folder chunein.")
            return

        current_item = self.folders_list.currentItem()
        folder_filter = Path(str(current_item.data(Qt.ItemDataRole.UserRole))) if current_item else None
        query = self.search_edit.text().strip()
        search_content = self.content_check.isChecked()

        self._stop_event = threading.Event()
        self.search_btn.setEnabled(False)
        self.stop_search_btn.setEnabled(True)
        self.status_changed.emit("busy", "SEARCHING...")

        self._search_worker = FileSearchWorker(
            manager=self.manager,
            query=query,
            search_content=search_content,
            folder_filter=folder_filter,
            stop_event=self._stop_event,
        )
        self._search_worker.finished_search.connect(self._on_search_done)
        self._search_worker.failed.connect(self._on_search_failed)
        self._search_worker.start()

    def _on_search_done(self, entries: list[FileEntry]) -> None:
        self.search_btn.setEnabled(True)
        self.stop_search_btn.setEnabled(False)
        self.status_changed.emit("local", "LOCAL · READ-ONLY")
        self._entries = entries
        self._selected_entry = None
        self.preview_btn.setEnabled(False)
        self.summarize_btn.setEnabled(False)
        self.rename_btn.setEnabled(False)
        self.move_btn.setEnabled(False)
        self.delete_btn.setEnabled(False)

        self.results_table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            name_item = QTableWidgetItem(entry.name)
            name_item.setToolTip(str(entry.path))
            self.results_table.setItem(row, 0, name_item)
            self.results_table.setItem(row, 1, QTableWidgetItem(format_size(entry.size_bytes)))
            self.results_table.setItem(row, 2, QTableWidgetItem(entry.modified_str))

        self.result_info_lbl.setText(f"Found {len(entries)} file(s) inside approved folders (max 200 shown).")
        self.audit_changed.emit()

    def _on_search_failed(self, err: str) -> None:
        self.search_btn.setEnabled(True)
        self.stop_search_btn.setEnabled(False)
        self.status_changed.emit("error", "FILE ERROR")
        self.result_info_lbl.setText(f"Search error: {err}")
        self.audit_changed.emit()

    def stop_active_search(self) -> None:
        self._stop_event.set()
        self.stop_search_btn.setEnabled(False)
        self.status_changed.emit("offline", "STOPPED")

    def _on_file_selected(self) -> None:
        rows = self.results_table.selectionModel().selectedRows()
        if not rows:
            self._selected_entry = None
            self.preview_btn.setEnabled(False)
            self.summarize_btn.setEnabled(False)
            self.rename_btn.setEnabled(False)
            self.move_btn.setEnabled(False)
            self.delete_btn.setEnabled(False)
            return
        idx = rows[0].row()
        if 0 <= idx < len(self._entries):
            entry = self._entries[idx]
            self._selected_entry = entry
            self.selected_path_lbl.setText(f"Selected: {entry.path}")
            self.preview_btn.setEnabled(True)
            self.summarize_btn.setEnabled(entry.is_readable_text)
            self.index_doc_btn.setEnabled(self.doc_index is not None)
            has_ops = self.file_ops is not None
            self.rename_btn.setEnabled(has_ops)
            self.move_btn.setEnabled(has_ops)
            self.delete_btn.setEnabled(has_ops)
            if entry.match_snippet:
                self.preview_browser.setPlainText(
                    f"[MATCH SNIPPET — UNTRUSTED DATA]\n...{entry.match_snippet}..."
                )

    def _on_read_preview(self) -> None:
        if self._selected_entry is None:
            return
        try:
            preview = self.manager.read_preview(self._selected_entry.path)
        except FileAccessDeniedError as exc:
            QMessageBox.warning(self, "Access Blocked", str(exc))
            self.audit_changed.emit()
            return
        self.audit_changed.emit()
        if not preview.is_supported:
            self.preview_browser.setPlainText(preview.notice)
            return
        header = f"[UNTRUSTED FILE CONTENT — DATA ONLY | {format_size(preview.size_bytes)}]\n"
        if preview.notice:
            header += f"[NOTE: {preview.notice}]\n"
        header += "-" * 56 + "\n"
        self.preview_browser.setPlainText(header + preview.text)

    def _on_summarize_offline(self) -> None:
        if self._selected_entry is None:
            return
        try:
            preview, summary = self.manager.summarize_file_offline(self._selected_entry.path)
        except FileAccessDeniedError as exc:
            QMessageBox.warning(self, "Access Blocked", str(exc))
            self.audit_changed.emit()
            return
        self.audit_changed.emit()
        kw = ", ".join(summary.top_keywords) if summary.top_keywords else "(none)"
        report = (
            f"[{summary.mode_label}]\n"
            f"File: {preview.path.name}\n"
            f"Lines: {summary.total_lines} | Words: {summary.total_words} | Uploaded: 0 bytes\n"
            f"Top Keywords: {kw}\n"
            + "-" * 56
            + "\n[UNTRUSTED SOURCE SUMMARY — DATA ONLY]\n"
            + summary.summary_text
        )
        self.preview_browser.setPlainText(report)

    def _on_index_doc(self) -> None:
        if self.doc_index is None or self._selected_entry is None:
            return
        try:
            doc = self.doc_index.index_file(self._selected_entry.path)
        except (FileAccessDeniedError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Indexing Failed", str(exc))
            self.audit_changed.emit()
            return
        note = f"\nNote: {doc.notice}" if doc.notice else ""
        self.preview_browser.setPlainText(
            f"[DOCUMENT INDEXED FOR LOCAL Q&A]\n"
            f"File: {doc.file_name}\n"
            f"Pages: {doc.page_count} | Chunks: {doc.chunk_count}\n"
            f"Uploaded: 0 bytes (100% local SQLite index){note}\n\n"
            "Ab 'Ask Docs' dabakar koi bhi sawaal poochein!"
        )
        self.audit_changed.emit()

    def _on_ask_docs(self) -> None:
        if self.doc_index is None:
            return
        docs = self.doc_index.list_indexed_docs()
        if not docs:
            QMessageBox.information(
                self,
                "No Indexed Documents",
                "Pehle kisi TXT/MD/PDF file ko select karke 'Index for Q&A' dabayein.",
            )
            return
        question, ok = QInputDialog.getText(
            self,
            "Ask Indexed Documents (Offline)",
            f"Indexed files: {len(docs)}\nApna sawaal likhein:",
        )
        if not ok or not question.strip():
            return
        answer = self.doc_index.answer_local(question.strip(), top_k=4)
        self.preview_browser.setPlainText(answer)

    # ---------- Confirmed Write Operations (Milestone 4) ----------

    def _active_approved_folder(self) -> Optional[Path]:
        item = self.folders_list.currentItem()
        if item is not None:
            return Path(str(item.data(Qt.ItemDataRole.UserRole)))
        folders = self.manager.guard.list_approved_folders()
        return folders[0] if folders else None

    def _on_create_file(self) -> None:
        if self.file_ops is None:
            return
        folder = self._active_approved_folder()
        if folder is None:
            QMessageBox.information(self, "No Approved Folder", "Pehle '+ Approve Folder' se folder approve karein.")
            return
        dlg = _NewFileDialog(str(folder), self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        name = dlg.name_edit.text().strip()
        content = dlg.content_edit.toPlainText()
        try:
            plan = self.file_ops.plan_create_file(folder, name)
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Create Blocked", str(exc))
            self.audit_changed.emit()
            return
        if not _confirm_action(self, "Confirm Create File", plan):
            return
        try:
            created = self.file_ops.create_file(folder, name, content)
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Create Failed", str(exc))
            self.audit_changed.emit()
            return
        self.preview_browser.setPlainText(f"Created safely:\n{created}")
        self.audit_changed.emit()
        self._run_search()

    def _on_rename_file(self) -> None:
        if self.file_ops is None or self._selected_entry is None:
            return
        new_name, ok = QInputDialog.getText(
            self,
            "Rename File",
            f"Current: {self._selected_entry.name}\nEnter new filename:",
            text=self._selected_entry.name,
        )
        if not ok or not new_name.strip():
            return
        try:
            plan = self.file_ops.plan_rename_file(self._selected_entry.path, new_name)
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Rename Blocked", str(exc))
            self.audit_changed.emit()
            return
        if not _confirm_action(self, "Confirm Rename", plan):
            return
        try:
            renamed = self.file_ops.rename_file(self._selected_entry.path, new_name)
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Rename Failed", str(exc))
            self.audit_changed.emit()
            return
        self.preview_browser.setPlainText(f"Renamed safely:\n{renamed}\n\n(Undo button se wapas reverse kar sakte hain.)")
        self.audit_changed.emit()
        self._run_search()

    def _on_move_file(self) -> None:
        if self.file_ops is None or self._selected_entry is None:
            return
        dest_dir = QFileDialog.getExistingDirectory(
            self,
            "Select Approved Destination Folder",
            str(self._selected_entry.path.parent),
        )
        if not dest_dir:
            return
        try:
            plan = self.file_ops.plan_move_file(self._selected_entry.path, dest_dir)
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Move Blocked", str(exc))
            self.audit_changed.emit()
            return
        if not _confirm_action(self, "Confirm Move", plan):
            return
        try:
            moved = self.file_ops.move_file(self._selected_entry.path, dest_dir)
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Move Failed", str(exc))
            self.audit_changed.emit()
            return
        self.preview_browser.setPlainText(f"Moved safely:\n{moved}\n\n(Undo button se wapas restore kar sakte hain.)")
        self.audit_changed.emit()
        self._run_search()

    def _on_organize_folder(self) -> None:
        if self.file_ops is None:
            return
        folder = self._active_approved_folder()
        if folder is None:
            QMessageBox.information(self, "No Approved Folder", "Pehle '+ Approve Folder' se folder approve karein.")
            return
        try:
            plans = self.file_ops.plan_organize_by_type(folder)
        except FileAccessDeniedError as exc:
            QMessageBox.warning(self, "Organize Blocked", str(exc))
            return
        if not plans:
            QMessageBox.information(
                self,
                "Nothing to Organize",
                "Is folder ke top level par koi loose non-sensitive file nahi mili.",
            )
            return

        preview_lines = "\n".join(f"• {p.summary}" for p in plans[:20])
        if len(plans) > 20:
            preview_lines += f"\n... aur {len(plans) - 20} aur files."
        answer = QMessageBox.question(
            self,
            "Confirm Folder Organization Plan",
            f"Folder: {folder}\nTotal planned moves: {len(plans)}\n\n"
            f"{preview_lines}\n\nKya aap in sab files ko subfolders me move karna chahte hain?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self._stop_event = threading.Event()
        moved_count = self.file_ops.execute_organize_plan(plans, stop_event=self._stop_event)
        self.preview_browser.setPlainText(
            f"Organization complete: {moved_count} file(s) moved inside {folder}.\n"
            "Har move Undo stack me save hua hai."
        )
        self.audit_changed.emit()
        self._run_search()

    def _on_delete_file(self) -> None:
        if self.file_ops is None or self._selected_entry is None:
            return
        try:
            plan = self.file_ops.plan_delete_file(self._selected_entry.path)
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Delete Blocked", str(exc))
            self.audit_changed.emit()
            return
        if not _confirm_action(self, "Confirm Move to Recycle Bin", plan):
            return
        if not prompt_auth_if_pin_set(self, self.auth_manager, "DELETE_FILE"):
            self.audit_changed.emit()
            return
        try:
            trashed = self.file_ops.delete_to_recycle_bin(self._selected_entry.path)
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Recycle Bin Error", str(exc))
            self.audit_changed.emit()
            return
        self.preview_browser.setPlainText(
            f"Moved to Windows Recycle Bin:\n{trashed}\n\n(Permanent delete nahi hua — Recycle Bin se restore possible hai.)"
        )
        self.audit_changed.emit()
        self._run_search()

    def _on_undo_last(self) -> None:
        if self.file_ops is None:
            return
        plan = self.file_ops.plan_undo_last()
        if plan is None:
            QMessageBox.information(self, "Nothing to Undo", "Abhi koi recent reversible file action nahi hai.")
            return
        if not _confirm_action(self, "Confirm Undo", plan):
            return
        try:
            msg = self.file_ops.undo_last()
        except (FileAccessDeniedError, FileOperationError) as exc:
            QMessageBox.warning(self, "Undo Failed", str(exc))
            self.audit_changed.emit()
            return
        self.preview_browser.setPlainText(msg)
        self.audit_changed.emit()
        self._run_search()

    def _on_show_history(self) -> None:
        if self.file_ops is None:
            return
        records = self.file_ops.list_history(limit=30)
        if not records:
            self.preview_browser.setPlainText("Abhi tak koi file write/move/rename/delete action nahi hua hai.")
            return
        lines = ["[RECENT FILE ACTION HISTORY]"]
        for rec in records:
            flag = "UNDONE" if rec.undone else ("UNDOABLE" if rec.reversible else "RECYCLE BIN")
            target = rec.destination_path or rec.source_path
            lines.append(f"{rec.created_at} | {rec.action_type} [{flag}] | {target}")
        self.preview_browser.setPlainText("\n".join(lines))

    def shutdown(self) -> None:
        self._stop_event.set()
        if self._search_worker is not None and self._search_worker.isRunning():
            self._search_worker.wait(1000)


class SecurityLogsPanel(QWidget):
    """Security controls (Windows Hello / PIN / Camera lock), self-review & audit log viewer."""

    def __init__(
        self,
        audit: AuditLogger,
        auth_manager: Optional[AuthManager] = None,
        file_manager: Optional[ReadOnlyFileManager] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.audit = audit
        self.auth_manager = auth_manager
        self.file_manager = file_manager
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        if self.auth_manager is not None:
            auth_card = QFrame()
            auth_card.setStyleSheet(
                "background-color: #0d1117; border: 1px solid #293340; border-radius: 10px;"
            )
            a_lay = QVBoxLayout(auth_card)
            a_lay.setContentsMargins(12, 10, 12, 10)
            a_lay.setSpacing(8)

            a_top = QHBoxLayout()
            a_title = QLabel("AUTHENTICATION, PRIVACY & SELF-REVIEW")
            a_title.setObjectName("settingsTitle")
            a_top.addWidget(a_title)
            a_top.addStretch()

            self.hello_lbl = QLabel("Windows Hello: checking...")
            self.hello_lbl.setStyleSheet("color: #7dd3fc; font-size: 11px;")
            a_top.addWidget(self.hello_lbl)
            a_lay.addLayout(a_top)

            ctrl_row = QHBoxLayout()
            ctrl_row.setSpacing(8)

            self.pin_status_lbl = QLabel("PIN: checking...")
            self.pin_status_lbl.setStyleSheet("color: #fbbf24; font-size: 11px;")
            ctrl_row.addWidget(self.pin_status_lbl, stretch=1)

            self.set_pin_btn = QPushButton("Set / Change PIN")
            self.set_pin_btn.setObjectName("primaryBtn")
            self.set_pin_btn.clicked.connect(self._on_set_pin)
            ctrl_row.addWidget(self.set_pin_btn)

            self.remove_pin_btn = QPushButton("Remove PIN")
            self.remove_pin_btn.setObjectName("dangerIconBtn")
            self.remove_pin_btn.clicked.connect(self._on_remove_pin)
            ctrl_row.addWidget(self.remove_pin_btn)

            self.camera_btn = QPushButton("Camera: OFF")
            self.camera_btn.setCheckable(True)
            self.camera_btn.clicked.connect(self._on_toggle_camera)
            ctrl_row.addWidget(self.camera_btn)

            self.review_btn = QPushButton("Run Security Review")
            self.review_btn.clicked.connect(self._on_run_review)
            ctrl_row.addWidget(self.review_btn)
            a_lay.addLayout(ctrl_row)

            self.review_lbl = QLabel(
                "Note: Optional local face verification spoofing/replay attacks ke against tested nahi hai. "
                "Camera default OFF hai aur facial data kabhi AI provider ko upload nahi hota."
            )
            self.review_lbl.setStyleSheet("color: #7c97b5; font-size: 11px;")
            self.review_lbl.setWordWrap(True)
            a_lay.addWidget(self.review_lbl)

            outer.addWidget(auth_card)

        top = QHBoxLayout()
        title = QLabel("SECURITY AUDIT LOG (LOCAL · NO SECRETS STORED)")
        title.setObjectName("settingsTitle")
        top.addWidget(title)
        top.addStretch()

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("primaryBtn")
        refresh_btn.clicked.connect(self.refresh)
        top.addWidget(refresh_btn)
        outer.addLayout(top)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Time (UTC)", "Action", "Status", "Target", "Detail"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setStyleSheet(
            "QTableWidget { background-color: #0b0e13; border: 1px solid #262f3a; border-radius: 8px; "
            "gridline-color: #0a1f38; color: #dcefff; font-size: 12px; }"
            "QHeaderView::section { background-color: #141921; color: #ff9c33; border: none; "
            "border-bottom: 1px solid #123357; padding: 6px; font-weight: 700; font-size: 11px; }"
        )
        outer.addWidget(self.table, stretch=1)

    def _refresh_auth_controls(self) -> None:
        if self.auth_manager is None:
            return
        hello = self.auth_manager.get_windows_hello_status()
        self.hello_lbl.setText(f"Windows Hello: {hello}")
        if self.auth_manager.has_pin():
            self.pin_status_lbl.setText("High-Risk PIN: ACTIVE (scrypt hash in OS vault)")
            self.pin_status_lbl.setStyleSheet("color: #19f5ab; font-size: 11px;")
            self.remove_pin_btn.setEnabled(True)
        else:
            self.pin_status_lbl.setText("High-Risk PIN: NOT SET (recommended)")
            self.pin_status_lbl.setStyleSheet("color: #fbbf24; font-size: 11px;")
            self.remove_pin_btn.setEnabled(False)
        cam_on = self.auth_manager.is_camera_enabled()
        self.camera_btn.setChecked(cam_on)
        self.camera_btn.setText("Camera: ON" if cam_on else "Camera: OFF")

    def _on_set_pin(self) -> None:
        if self.auth_manager is None:
            return
        if self.auth_manager.has_pin() and not prompt_auth_if_pin_set(self, self.auth_manager, "CHANGE_PIN"):
            self.refresh()
            return
        pin1, ok1 = QInputDialog.getText(
            self, "Set Security PIN", "New PIN enter karein (4-10 digits):", echo=QLineEdit.EchoMode.Password
        )
        if not ok1 or not pin1:
            return
        pin2, ok2 = QInputDialog.getText(
            self, "Confirm Security PIN", "Same PIN dobara enter karein:", echo=QLineEdit.EchoMode.Password
        )
        if not ok2 or pin1 != pin2:
            QMessageBox.warning(self, "PIN Mismatch", "Dono PIN match nahi hue.")
            return
        try:
            self.auth_manager.set_pin(pin1)
        except AuthError as exc:
            QMessageBox.warning(self, "PIN Error", str(exc))
            return
        QMessageBox.information(
            self,
            "PIN Saved Safely",
            "Salted scrypt PIN hash Windows Credential Manager me save ho gaya (plaintext store nahi hai).",
        )
        self.refresh()

    def _on_remove_pin(self) -> None:
        if self.auth_manager is None:
            return
        if not prompt_auth_if_pin_set(self, self.auth_manager, "REMOVE_PIN"):
            self.refresh()
            return
        self.auth_manager.remove_pin()
        self.refresh()

    def _on_toggle_camera(self, enabled: bool) -> None:
        if self.auth_manager is None:
            return
        if enabled:
            ans = QMessageBox.warning(
                self,
                "Camera Privacy Notice",
                "Local face verification abhi spoofing/replay attacks ke against tested nahi hai.\n"
                "Facial data kabhi kisi AI provider ko upload nahi hota.\n\n"
                "Kya aap phir bhi camera toggle ON rakhna chahte hain?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                self.camera_btn.setChecked(False)
                return
        self.auth_manager.set_camera_enabled(enabled)
        self.refresh()

    def _on_run_review(self) -> None:
        if self.auth_manager is None:
            return
        count = len(self.file_manager.guard.list_approved_folders()) if self.file_manager else 0
        items = run_security_review(
            db=self.auth_manager.db,
            secret_store=self.auth_manager.secret_store,
            auth=self.auth_manager,
            approved_folder_count=count,
        )
        lines = [f"[{i.status}] {i.label}: {i.detail}" for i in items]
        self.review_lbl.setText("\n".join(lines))
        QMessageBox.information(self, "JARVIS Security Review", "\n\n".join(lines))

    def refresh(self) -> None:
        self._refresh_auth_controls()
        entries = self.audit.list_recent(limit=150)
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            self.table.setItem(row, 0, QTableWidgetItem(entry.created_at))
            self.table.setItem(row, 1, QTableWidgetItem(entry.action))
            status_item = QTableWidgetItem(entry.status)
            if entry.status == "BLOCKED":
                status_item.setForeground(Qt.GlobalColor.red)
            elif entry.status == "OK":
                status_item.setForeground(Qt.GlobalColor.green)
            else:
                status_item.setForeground(Qt.GlobalColor.yellow)
            self.table.setItem(row, 2, status_item)
            self.table.setItem(row, 3, QTableWidgetItem(entry.target_path))
            self.table.setItem(row, 4, QTableWidgetItem(entry.detail))
