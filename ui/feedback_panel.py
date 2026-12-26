"""Feedback & Approval Queue UI panel (Stage 5)."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core.feedback import FeedbackEntry, FeedbackError, FeedbackStore
from core.training_manager import export_verified_jsonl, get_fine_tuning_eligibility_note


class FeedbackPanel(QWidget):
    """Review, edit, approve, reject, or delete user feedback & corrections."""

    def __init__(self, store: FeedbackStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self._entries: list[FeedbackEntry] = []
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel("FEEDBACK & CONTROLLED LEARNING QUEUE")
        title.setObjectName("settingsTitle")
        top.addWidget(title)
        top.addStretch()

        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["all", "pending", "approved", "rejected"])
        self.filter_combo.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.filter_combo)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        top.addWidget(refresh_btn)
        outer.addLayout(top)

        note = QFrame()
        note.setStyleSheet(
            "background-color: #0f1319; border: 1px solid #293340; border-radius: 8px; padding: 6px;"
        )
        n_lay = QHBoxLayout(note)
        n_lay.setContentsMargins(10, 4, 10, 4)
        n_lbl = QLabel(
            "Honest Note: Approved corrections sirf reference context ke roop me use hote hain — "
            "ye model ke underlying weights change NAHI karte. Unreviewed feedback alag rehta hai."
        )
        n_lbl.setStyleSheet("color: #7dd3fc; font-size: 11px;")
        n_lbl.setWordWrap(True)
        n_lay.addWidget(n_lbl)
        outer.addWidget(note)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Status", "Rating", "Question", "Correction"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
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
        self.table.itemSelectionChanged.connect(self._on_select)
        outer.addWidget(self.table, stretch=1)

        self.detail_view = QTextBrowser()
        self.detail_view.setMaximumHeight(120)
        self.detail_view.setStyleSheet(
            "background-color: #07090c; border: 1px solid #232b35; border-radius: 6px; "
            "color: #dcefff; font-size: 12px; padding: 8px;"
        )
        outer.addWidget(self.detail_view)

        btn_row = QHBoxLayout()
        self.approve_btn = QPushButton("Approve")
        self.approve_btn.setObjectName("primaryBtn")
        self.approve_btn.clicked.connect(lambda: self._set_sel_status("approved"))
        btn_row.addWidget(self.approve_btn)

        self.reject_btn = QPushButton("Reject")
        self.reject_btn.clicked.connect(lambda: self._set_sel_status("rejected"))
        btn_row.addWidget(self.reject_btn)

        self.edit_btn = QPushButton("Edit Correction")
        self.edit_btn.clicked.connect(self._on_edit)
        btn_row.addWidget(self.edit_btn)

        self.del_btn = QPushButton("Delete")
        self.del_btn.setObjectName("dangerIconBtn")
        self.del_btn.clicked.connect(self._on_delete)
        btn_row.addWidget(self.del_btn)
        btn_row.addStretch()

        ft_info_btn = QPushButton("Fine-Tuning Status")
        ft_info_btn.clicked.connect(self._on_ft_status)
        btn_row.addWidget(ft_info_btn)

        export_btn = QPushButton("Export Training JSONL")
        export_btn.setObjectName("primaryBtn")
        export_btn.clicked.connect(self._on_export_jsonl)
        btn_row.addWidget(export_btn)
        outer.addLayout(btn_row)

    def _selected(self) -> Optional[FeedbackEntry]:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        idx = rows[0].row()
        return self._entries[idx] if 0 <= idx < len(self._entries) else None

    def _on_select(self) -> None:
        e = self._selected()
        if e is None:
            return
        self.detail_view.setPlainText(
            f"Q: {e.question}\n"
            f"Original Answer: {e.answer}\n"
            f"Correction: {e.correction or '(none)'}"
        )

    def refresh(self) -> None:
        filt = self.filter_combo.currentText()
        self._entries = self.store.list_entries(None if filt == "all" else filt)
        self.table.setRowCount(len(self._entries))
        for row, e in enumerate(self._entries):
            st = QTableWidgetItem(e.status.upper())
            if e.status == "approved":
                st.setForeground(Qt.GlobalColor.green)
            elif e.status == "rejected":
                st.setForeground(Qt.GlobalColor.red)
            else:
                st.setForeground(Qt.GlobalColor.yellow)
            self.table.setItem(row, 0, st)
            self.table.setItem(row, 1, QTableWidgetItem("👍" if e.rating == "up" else "👎"))
            self.table.setItem(row, 2, QTableWidgetItem(e.question[:120]))
            self.table.setItem(row, 3, QTableWidgetItem(e.correction[:120]))

    def _set_sel_status(self, status: str) -> None:
        e = self._selected()
        if e is None:
            return
        self.store.set_status(e.id, status)
        self.refresh()

    def _on_edit(self) -> None:
        e = self._selected()
        if e is None:
            return
        new_corr, ok = QInputDialog.getMultiLineText(self, "Edit Correction", "Preferred Answer:", e.correction)
        if not ok:
            return
        try:
            self.store.update_correction(e.id, new_corr)
        except FeedbackError as exc:
            QMessageBox.warning(self, "Blocked", str(exc))
            return
        self.refresh()

    def _on_delete(self) -> None:
        e = self._selected()
        if e is None:
            return
        self.store.delete_entry(e.id)
        self.detail_view.clear()
        self.refresh()

    def _on_ft_status(self) -> None:
        QMessageBox.information(self, "Model Fine-Tuning Status", get_fine_tuning_eligibility_note())

    def _on_export_jsonl(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Output Folder for Training JSONL")
        if not folder:
            return
        report = export_verified_jsonl(self.store, folder)
        QMessageBox.information(
            self,
            "Verified Dataset Exported",
            f"Train examples: {report.exported_train} -> {report.train_path.name}\n"
            f"Eval examples:  {report.exported_eval} -> {report.eval_path.name}\n"
            f"Skipped duplicates: {report.skipped_duplicates}\n"
            f"Skipped secrets:    {report.skipped_secrets}\n"
            f"Skipped empty:      {report.skipped_empty}\n\n"
            "Note: Koi paid training job automatically start NAHI hua hai.",
        )
