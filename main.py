"""Entry point for JARVIS — Secure Personal AI Assistant."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from core.database import Database
from core.file_manager import ReadOnlyFileManager
from core.file_ops import SafeFileOperations
from core.paths import get_app_root
from core.plugin_manager import PluginManager
from security.audit_log import AuditLogger
from security.file_guard import FileGuard
from security.secret_store import SecretStore
from ui.main_window import MainWindow
from ui.theme import JARVIS_QSS


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("JARVIS")
    app.setStyleSheet(JARVIS_QSS)

    project_root = get_app_root()
    icon_path = project_root / "assets" / "jarvis_icon.ico"
    if not icon_path.is_file():
        icon_path = project_root / "assets" / "jarvis_icon.png"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    db_path = project_root / "data" / "jarvis.db"
    db = Database(db_path)
    secret_store = SecretStore()
    guard = FileGuard(db)
    audit_logger = AuditLogger(db_path)
    file_manager = ReadOnlyFileManager(guard, audit_logger)
    file_ops = SafeFileOperations(guard, audit_logger, db_path=db_path)
    plugin_manager = PluginManager(project_root / "plugins", db, audit_logger, file_guard=guard)

    window = MainWindow(
        db=db,
        secret_store=secret_store,
        file_manager=file_manager,
        audit_logger=audit_logger,
        file_ops=file_ops,
        plugin_manager=plugin_manager,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
