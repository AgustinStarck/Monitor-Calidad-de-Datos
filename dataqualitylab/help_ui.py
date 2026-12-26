"""Offline documentation embedded in the desktop application."""

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .windows_entry import bundle_root

DOCUMENTS = {
    "Guía de uso": "docs/MANUAL_USUARIO.md",
    "Ejemplos con datasets": "examples/README.md",
    "Métricas de calidad": "docs/DATA_QUALITY_METRICS.md",
    "Conectores SQL": "docs/CONNECTORS.md",
    "Automatización": "docs/AUTOMATION.md",
    "Manual técnico": "docs/MANUAL_TECNICO.md",
}


class HelpPage(QWidget):
    def __init__(self):
        super().__init__()
        self.root = bundle_root()
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.topics = QComboBox()
        self.topics.setAccessibleName("Tema de documentación")
        self.topics.addItems(DOCUMENTS)
        controls.addWidget(self.topics, 1)
        self.back = QPushButton("Volver")
        self.back.clicked.connect(self.go_back)
        self.back.setEnabled(False)
        controls.addWidget(self.back)
        layout.addLayout(controls)
        self.reader = QTextBrowser()
        self.reader.setAccessibleName("Documentación de Data Quality Lab")
        self.reader.setOpenLinks(False)
        self.reader.anchorClicked.connect(self.follow_link)
        layout.addWidget(self.reader, 1)
        self.current = None
        self.history = []
        self.topics.currentTextChanged.connect(self.open_topic)
        self.open_topic(self.topics.currentText())

    def open_topic(self, topic):
        self.show_document(self.root / DOCUMENTS[topic])

    def show_document(self, path, *, remember=True):
        try:
            markdown = path.read_text(encoding="utf-8")
        except OSError:
            self.reader.setPlainText("No se pudo abrir este documento de la aplicación.")
            return
        if remember and self.current and self.current != path:
            self.history.append(self.current)
        self.current = path
        relative = path.relative_to(self.root).as_posix()
        self.topics.blockSignals(True)
        self.topics.setCurrentIndex(
            list(DOCUMENTS.values()).index(relative) if relative in DOCUMENTS.values() else -1
        )
        self.topics.blockSignals(False)
        self.reader.setMarkdown(markdown)
        self.reader.verticalScrollBar().setValue(0)
        self.back.setEnabled(bool(self.history))

    def go_back(self):
        if self.history:
            self.show_document(self.history.pop(), remember=False)

    def follow_link(self, url):
        if url.scheme() in {"https", "http"}:
            QDesktopServices.openUrl(url)
            return
        if self.current is None or url.scheme() not in {"", "file"}:
            return
        if not url.path():
            self.reader.scrollToAnchor(url.fragment())
            return
        path = Path(url.toLocalFile()) if url.isLocalFile() else self.current.parent / url.path()
        path = path.resolve()
        if not path.is_relative_to(self.root) or not path.exists():
            return
        if path.suffix.lower() == ".md":
            self.show_document(path)
            if url.hasFragment():
                self.reader.scrollToAnchor(url.fragment())
        else:
            # Open the containing folder, including for downloadable demo datasets.
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(path if path.is_dir() else path.parent))
            )
