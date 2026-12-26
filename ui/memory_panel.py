"""Memory Manager UI panel for Stage 3 (view, approve, edit, search, delete, clear-all)."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.memory import MemoryError, MemoryItem, MemoryStore


class MemoryPanel(QWidget):
    """Manage persistent SQLite memories with explicit approval & secret protection."""

    audit_changed = Signal()

    def __init__(self, store: MemoryStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self._items: list[MemoryItem] = []
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel("PERSISTENT PERSONAL MEMORY (SQLITE · LOCAL)")
        title.setObjectName("settingsTitle")
        top.addWidget(title)
        top.addStretch()

        badge = QLabel("APPROVAL REQUIRED")
        badge.setObjectName("statusBadge")
        badge.setProperty("state", "online")
        top.addWidget(badge)
        outer.addLayout(top)

        note = QFrame()
        note.setStyleSheet(
            "background-color: #0f1319; border: 1px solid #293340; border-radius: 8px; padding: 6px;"
        )
        n_lay = QHBoxLayout(note)
        n_lay.setContentsMargins(10, 4, 10, 4)
        n_lbl = QLabel(
            "Sirf APPROVED memories hi future chat context me use hoti hain. "
            "Passwords, API keys, OTP aur CVV automatically blocked hain."
        )
        n_lbl.setStyleSheet("color: #7dd3fc; font-size: 11px;")
        n_lbl.setWordWrap(True)
        n_lay.addWidget(n_lbl)
        outer.addWidget(note)

        # Add new memory row
        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.cat_combo = QComboBox()
        self.cat_combo.addItems(["preference", "fact", "goal", "note"])
        add_row.addWidget(self.cat_combo)

        self.new_edit = QLineEdit()
        self.new_edit.setPlaceholderText("e.g. Mujhe short Hinglish jawab pasand hain")
        self.new_edit.returnPressed.connect(self._on_add)
        add_row.addWidget(self.new_edit, stretch=1)

        add_btn = QPushButton("+ Save Memory")
        add_btn.setObjectName("primaryBtn")
        add_btn.clicked.connect(self._on_add)
        add_row.addWidget(add_btn)
        outer.addLayout(add_row)

        # Search row
        search_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search memories...")
        self.search_edit.textChanged.connect(self.refresh)
        search_row.addWidget(self.search_edit, stretch=1)
        clear_all_btn = QPushButton("Clear All Memory")
        clear_all_btn.setObjectName("stopBtn")
        clear_all_btn.clicked.connect(self._on_clear_all)
        search_row.addWidget(clear_all_btn)
        outer.addLayout(search_row)

        # Memory table
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Status", "Category", "Memory", "Updated (UTC)"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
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
        self.table.itemSelectionChanged.connect(self._update_buttons)
        outer.addWidget(self.table, stretch=1)

        # Action buttons
        btn_row = QHBoxLayout()
        self.approve_btn = QPushButton("Approve / Toggle")
        self.approve_btn.setObjectName("primaryBtn")
        self.approve_btn.clicked.connect(self._on_toggle_approve)
        btn_row.addWidget(self.approve_btn)

        self.edit_btn = QPushButton("Edit")
        self.edit_btn.clicked.connect(self._on_edit)
        btn_row.addWidget(self.edit_btn)

        self.del_btn = QPushButton("Delete")
        self.del_btn.setObjectName("dangerIconBtn")
        self.del_btn.clicked.connect(self._on_delete)
        btn_row.addWidget(self.del_btn)
        btn_row.addStretch()

        self.count_lbl = QLabel("Memories: 0")
        self.count_lbl.setStyleSheet("color: #5b7da0; font-size: 11px;")
        btn_row.addWidget(self.count_lbl)
        outer.addLayout(btn_row)

    def _selected_item(self) -> Optional[MemoryItem]:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        idx = rows[0].row()
        if 0 <= idx < len(self._items):
            return self._items[idx]
        return None

    def _update_buttons(self) -> None:
        has_sel = self._selected_item() is not None
        self.approve_btn.setEnabled(has_sel)
        self.edit_btn.setEnabled(has_sel)
        self.del_btn.setEnabled(has_sel)

    def refresh(self) -> None:
        self._items = self.store.list_memories(search=self.search_edit.text().strip())
        self.table.setRowCount(len(self._items))
        for row, item in enumerate(self._items):
            st = QTableWidgetItem("APPROVED" if item.approved else "PENDING")
            st.setForeground(Qt.GlobalColor.green if item.approved else Qt.GlobalColor.yellow)
            self.table.setItem(row, 0, st)
            self.table.setItem(row, 1, QTableWidgetItem(item.category))
            self.table.setItem(row, 2, QTableWidgetItem(item.content))
            self.table.setItem(row, 3, QTableWidgetItem(item.updated_at))
        approved_count = sum(1 for m in self._items if m.approved)
        self.count_lbl.setText(f"Total: {len(self._items)} | Approved: {approved_count}")
        self._update_buttons()

    def _on_add(self) -> None:
        text = self.new_edit.text().strip()
        if not text:
            return
        ans = QMessageBox.question(
            self,
            "Approve Personal Memory",
            f"Kya aap is memory ko permanently save & approve karna chahte hain?\n\n\"{text}\"\n\n"
            "(Yes = Approve & use in future chats | No = Cancel)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.add_memory(text, category=self.cat_combo.currentText(), approved=True, source="user")
        except MemoryError as exc:
            QMessageBox.warning(self, "Memory Blocked", str(exc))
            return
        self.new_edit.clear()
        self.refresh()
        self.audit_changed.emit()

    def _on_toggle_approve(self) -> None:
        item = self._selected_item()
        if item is None:
            return
        self.store.set_approved(item.id, not item.approved)
        self.refresh()

    def _on_edit(self) -> None:
        item = self._selected_item()
        if item is None:
            return
        new_text, ok = QInputDialog.getText(self, "Edit Memory", "Update memory text:", text=item.content)
        if not ok or not new_text.strip():
            return
        try:
            self.store.update_memory(item.id, new_text)
        except MemoryError as exc:
            QMessageBox.warning(self, "Update Failed", str(exc))
            return
        self.refresh()

    def _on_delete(self) -> None:
        item = self._selected_item()
        if item is None:
            return
        ans = QMessageBox.question(
            self,
            "Delete Memory",
            f"Delete this memory permanently?\n\n\"{item.content}\"",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.store.delete_memory(item.id)
            self.refresh()

    def _on_clear_all(self) -> None:
        ans = QMessageBox.question(
            self,
            "Clear ALL Memories",
            "Kya aap saari saved personal memories permanently delete karna chahte hain?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.store.clear_all()
            self.refresh()
