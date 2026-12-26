import sqlite3
import sys
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

from .repository import Catalog
from .ui import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Data Quality Lab")
    app.setStyle("Fusion")
    root = Path(
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    )
    try:
        catalog = Catalog(root)
        window = MainWindow(catalog)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        QMessageBox.critical(None, "Data Quality Lab", str(error))
        return 1
    window.show()
    return app.exec()
