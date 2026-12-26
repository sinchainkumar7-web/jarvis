"""Declarative SKILL.md Manager panel (inside PIN-locked Admin Vault)."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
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
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.skill_manager import Skill, SkillError, SkillManager


class SkillsPanel(QWidget):
    """Create, edit, enable/disable, delete, and live-test JARVIS skills."""

    audit_changed = Signal()

    def __init__(self, skill_manager: SkillManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = skill_manager
        self._skills: list[Skill] = []
        self._selected: Optional[Skill] = None
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        # Header
        top = QHBoxLayout()
        title = QLabel("JARVIS SKILL SYSTEM (SKILL.MD)")
        title.setObjectName("settingsTitle")
        top.addWidget(title)
        top.addStretch()

        badge = QLabel("NO CODE EXECUTION · SAFE")
        badge.setObjectName("statusBadge")
        badge.setProperty("state", "online")
        top.addWidget(badge)

        new_btn = QPushButton("+ New Skill")
        new_btn.setObjectName("primaryBtn")
        new_btn.clicked.connect(self._on_new_skill)
        top.addWidget(new_btn)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        top.addWidget(refresh_btn)
        outer.addLayout(top)

        # Info banner + live trigger tester
        banner = QFrame()
        banner.setStyleSheet(
            "background-color: #0f1319; border: 1px solid #293340; border-radius: 6px;"
        )
        b_lay = QHBoxLayout(banner)
        b_lay.setContentsMargins(10, 6, 10, 6)
        b_lay.setSpacing(8)
        b_lbl = QLabel("Trigger Test:")
        b_lbl.setStyleSheet("color: #ff9c33; font-size: 11px; font-weight: 700; border: none;")
        b_lay.addWidget(b_lbl)

        self.test_input = QLineEdit()
        self.test_input.setPlaceholderText("Test message likhein (e.g. 'mujhe python error samjhao')...")
        self.test_input.textChanged.connect(self._on_test_trigger)
        b_lay.addWidget(self.test_input, stretch=1)

        self.test_result_lbl = QLabel("Type to check which skill activates")
        self.test_result_lbl.setStyleSheet("color: #8d99a6; font-size: 11px; border: none;")
        b_lay.addWidget(self.test_result_lbl)
        outer.addWidget(banner)

        # Main splitter: table left, editor right
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Type", "Triggers", "Status"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setStyleSheet(
            "QTableWidget { background-color: #0b0e13; border: 1px solid #262f3a; border-radius: 6px; "
            "gridline-color: #1c242e; color: #e8eef5; }"
            "QHeaderView::section { background-color: #141921; color: #ff9c33; border: none; "
            "border-bottom: 1px solid #2c3540; padding: 6px; font-weight: 700; font-size: 11px; }"
            "QTableWidget::item:selected { background-color: #1c242e; color: #38d6ff; }"
        )
        self.table.itemSelectionChanged.connect(self._on_selected)
        splitter.addWidget(self.table)

        editor = QFrame()
        editor.setStyleSheet(
            "QFrame { background-color: #0d1117; border: 1px solid #262f3a; border-radius: 6px; } "
            "QLabel { border: none; background: transparent; color: #cbd5e1; font-weight: 600; }"
        )
        e_lay = QVBoxLayout(editor)
        e_lay.setContentsMargins(12, 10, 12, 10)
        e_lay.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(6)
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("e.g. gym_coach (lowercase, _ or -)")
        form.addRow("Skill ID:", self.id_edit)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Fitness & Gym Coach")
        form.addRow("Name:", self.name_edit)

        self.desc_edit = QLineEdit()
        self.desc_edit.setPlaceholderText("Short description")
        form.addRow("Description:", self.desc_edit)

        self.triggers_edit = QLineEdit()
        self.triggers_edit.setPlaceholderText("comma-separated: gym, workout, diet, exercise")
        form.addRow("Triggers:", self.triggers_edit)
        e_lay.addLayout(form)

        instr_lbl = QLabel("INSTRUCTIONS (MARKDOWN):")
        instr_lbl.setStyleSheet("color: #ff9c33; font-size: 10px; font-weight: 800; border: none;")
        e_lay.addWidget(instr_lbl)

        self.instr_edit = QTextEdit()
        self.instr_edit.setPlaceholderText(
            "Write simple instructions for how JARVIS should respond when this skill activates..."
        )
        e_lay.addWidget(self.instr_edit, stretch=1)

        btn_row = QHBoxLayout()
        self.toggle_btn = QPushButton("Enable / Disable")
        self.toggle_btn.setEnabled(False)
        self.toggle_btn.clicked.connect(self._on_toggle)
        btn_row.addWidget(self.toggle_btn)

        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setObjectName("dangerIconBtn")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self._on_delete)
        btn_row.addWidget(self.delete_btn)

        btn_row.addStretch()

        save_btn = QPushButton("Save Skill")
        save_btn.setObjectName("primaryBtn")
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(save_btn)
        e_lay.addLayout(btn_row)

        splitter.addWidget(editor)
        splitter.setSizes([410, 440])
        outer.addWidget(splitter, stretch=1)

    def refresh(self) -> None:
        self._skills = self.manager.list_skills()
        self.table.setRowCount(len(self._skills))
        for row, sk in enumerate(self._skills):
            self.table.setItem(row, 0, QTableWidgetItem(sk.name))
            self.table.setItem(row, 1, QTableWidgetItem("Built-in" if sk.builtin else "Custom"))
            trig_preview = ", ".join(sk.triggers[:4])
            if len(sk.triggers) > 4:
                trig_preview += "…"
            self.table.setItem(row, 2, QTableWidgetItem(trig_preview))
            st_item = QTableWidgetItem("ON" if sk.enabled else "OFF")
            st_item.setForeground(Qt.GlobalColor.green if sk.enabled else Qt.GlobalColor.gray)
            self.table.setItem(row, 3, st_item)
        self._on_test_trigger(self.test_input.text())

    def _on_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self._selected = None
            self.toggle_btn.setEnabled(False)
            self.delete_btn.setEnabled(False)
            return
        idx = rows[0].row()
        if not (0 <= idx < len(self._skills)):
            return
        sk = self._skills[idx]
        self._selected = sk
        self.id_edit.setText(sk.skill_id)
        self.name_edit.setText(sk.name)
        self.desc_edit.setText(sk.description)
        self.triggers_edit.setText(", ".join(sk.triggers))
        self.instr_edit.setPlainText(sk.instructions)
        self.toggle_btn.setEnabled(True)
        self.toggle_btn.setText("Disable" if sk.enabled else "Enable")
        self.delete_btn.setEnabled(True)

    def _on_new_skill(self) -> None:
        self._selected = None
        self.table.clearSelection()
        self.id_edit.clear()
        self.name_edit.clear()
        self.desc_edit.clear()
        self.triggers_edit.clear()
        self.instr_edit.clear()
        self.toggle_btn.setEnabled(False)
        self.delete_btn.setEnabled(False)
        self.id_edit.setFocus()

    def _on_save(self) -> None:
        triggers = [t.strip() for t in self.triggers_edit.text().split(",") if t.strip()]
        is_builtin = self._selected.builtin if self._selected and self._selected.skill_id == self.id_edit.text().strip().lower() else False
        try:
            saved = self.manager.save_skill(
                skill_id=self.id_edit.text().strip(),
                name=self.name_edit.text().strip(),
                description=self.desc_edit.text().strip(),
                triggers=triggers,
                instructions=self.instr_edit.toPlainText().strip(),
                publisher="Built-in" if is_builtin else "Custom",
                enable_immediately=True if self._selected is None else self._selected.enabled,
            )
        except SkillError as exc:
            QMessageBox.warning(self, "Skill Validation", str(exc))
            return
        self.refresh()
        self.audit_changed.emit()
        QMessageBox.information(self, "Skill Saved", f"Skill '{saved.name}' save ho gayi!")

    def _on_toggle(self) -> None:
        if self._selected is None:
            return
        try:
            self.manager.set_enabled(self._selected.skill_id, not self._selected.enabled)
        except SkillError as exc:
            QMessageBox.warning(self, "Skill Error", str(exc))
            return
        self.refresh()
        self.audit_changed.emit()

    def _on_delete(self) -> None:
        if self._selected is None:
            return
        ans = QMessageBox.question(
            self,
            "Delete Skill",
            f"Kya aap skill '{self._selected.name}' ko delete karna chahte hain?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            self.manager.delete_skill(self._selected.skill_id)
        except SkillError as exc:
            QMessageBox.warning(self, "Delete Error", str(exc))
            return
        self._on_new_skill()
        self.refresh()
        self.audit_changed.emit()

    def _on_test_trigger(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            self.test_result_lbl.setText("Type to check which skill activates")
            self.test_result_lbl.setStyleSheet("color: #8d99a6; font-size: 11px; border: none;")
            return
        matched = self.manager.match_skills(clean)
        if matched:
            names = ", ".join(s.name for s in matched)
            self.test_result_lbl.setText(f"Active: {names}")
            self.test_result_lbl.setStyleSheet("color: #2df0b5; font-size: 11px; font-weight: 700; border: none;")
        else:
            self.test_result_lbl.setText("No skill matched (normal reply)")
            self.test_result_lbl.setStyleSheet("color: #ffb347; font-size: 11px; border: none;")
