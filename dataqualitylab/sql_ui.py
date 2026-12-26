"""SQL workbench for local snapshots, SQLite files, and PostgreSQL connections."""

import json
import re
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .engine import query_page
from .exporting import export_snapshot
from .quality import identifier
from .quality_ui import buttons, plain
from .revision_ui import confirm, export_destination
from .sql_queries import (
    CancelQuery,
    Postgres,
    Source,
    available_tables,
    default_table_names,
    project_aliases,
    run_query,
    save_query_result,
    validate_table_name,
)
from .theme import ACCENT, MUTED

DEFAULT_QUERY = "SELECT *\nFROM datos\nLIMIT 100;"
PREVIEW_PAGE = 250


class SqlHighlight(QSyntaxHighlighter):
    def highlightBlock(self, text):
        for expression, color in (
            (
                (
                    r"\b(SELECT|FROM|WITH|AS|JOIN|LEFT|RIGHT|OUTER|INNER|CROSS|SEMI|ANTI|ON|WHERE|AND|OR|"
                    r"NOT|GROUP|BY|HAVING|ORDER|LIMIT|OFFSET|ASC|DESC|OVER|PARTITION|CASE|WHEN|THEN|"
                    r"ELSE|END|DISTINCT|NULL|UNION|INTERSECT|EXCEPT|VALUES|PIVOT|UNPIVOT)\b"
                ),
                ACCENT,
            ),
            (r"'(?:''|[^'])*'|--.*$", MUTED),
        ):
            style = QTextCharFormat()
            style.setForeground(QColor(color))
            for match in re.finditer(expression, text, flags=re.IGNORECASE):
                start = len(text[: match.start()].encode("utf-16-le")) // 2
                length = len(match.group().encode("utf-16-le")) // 2
                self.setFormat(start, length, style)


class SqlText(QPlainTextEdit):
    def __init__(self):
        super().__init__(DEFAULT_QUERY)
        self.setAccessibleName("Consulta SQL")
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.highlighter = SqlHighlight(self.document())
        self.completion = QCompleter([], self)
        self.completion.setWidget(self)
        self.completion.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completion.activated[str].connect(self.insert_completion)
        self.references = {}

    def suggest(self, names, references=None):
        self.references = references or {}
        self.completion.model().setStringList(sorted(set(names), key=str.casefold))

    def insert_completion(self, text):
        cursor = self.textCursor()
        if self.completion.completionPrefix():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.insertText(self.references.get(text, text))
        self.setTextCursor(cursor)

    def keyPressEvent(self, event):
        if self.completion.popup().isVisible() and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Escape,
            Qt.Key.Key_Tab,
            Qt.Key.Key_Backtab,
        ):
            event.ignore()
            return
        if (
            event.key() == Qt.Key.Key_Space
            and event.modifiers() == Qt.KeyboardModifier.ControlModifier
        ):
            cursor = self.textCursor()
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
            self.completion.setCompletionPrefix(cursor.selectedText())
            box = self.cursorRect()
            box.setWidth(300)
            self.completion.complete(box)
            return
        super().keyPressEvent(event)


class PostgresDialog(QDialog):
    def __init__(self, previous, parent):
        super().__init__(parent)
        self.setWindowTitle("Conectar a PostgreSQL")
        form = QFormLayout(self)
        self.host = QLineEdit(previous.host if previous else "localhost")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(previous.port if previous else 5432)
        self.database = QLineEdit(previous.database if previous else "postgres")
        self.user = QLineEdit(previous.user if previous else "postgres")
        self.password = QLineEdit(previous.password if previous else "")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.ssl = QComboBox()
        self.ssl.addItems(["prefer", "require", "verify-full", "disable"])
        if previous:
            self.ssl.setCurrentText(previous.sslmode)
        for title, widget in (
            ("Servidor", self.host),
            ("Puerto", self.port),
            ("Base", self.database),
            ("Usuario", self.user),
            ("Contraseña", self.password),
            ("SSL", self.ssl),
        ):
            form.addRow(title, widget)
        form.addRow(buttons(self, "Conectar en solo lectura"))

    def config(self):
        return Postgres(
            self.host.text().strip(),
            self.port.value(),
            self.database.text().strip(),
            self.user.text().strip(),
            self.password.text(),
            self.ssl.currentText(),
        )


class SqlPage(QWidget):
    def __init__(self, window, model_type):
        super().__init__()
        self.window = window
        self.project = None
        self.datasets = {}
        self.selected = None
        self.table_names = {}
        self.aliases = {}
        self.result = None
        self.offset = 0
        self.token = None
        self.sqlite_path = None
        self.postgres = None
        self.temporary = TemporaryDirectory(prefix="dataqualitylab-sql-")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.engine = QComboBox()
        for mode, name in (
            ("duckdb", "Proyecto · DuckDB"),
            ("sqlite", "Archivo SQLite"),
            ("postgres", "Servidor PostgreSQL"),
        ):
            self.engine.addItem(name, mode)
        top.addWidget(self.engine)
        self.choose = self.action(top, "Elegir origen…", self.choose_source)
        self.reload = self.action(top, "Listar tablas", self.list_tables)
        self.rename = self.action(top, "Cambiar nombre SQL…", self.rename_table)
        self.endpoint = plain("", "muted")
        top.addWidget(self.endpoint, 1)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Vertical)
        input_area = QSplitter(Qt.Orientation.Horizontal)
        self.tables = QListWidget()
        self.tables.setProperty("samples", True)
        self.tables.setAccessibleName("Datasets y tablas disponibles")
        self.tables.setToolTip("Doble clic para insertar la referencia SQL.")
        self.tables.itemDoubleClicked.connect(self.insert_reference)
        self.tables.currentItemChanged.connect(lambda *_: self.update_rename())
        self.editor = SqlText()
        input_area.addWidget(self.tables)
        input_area.addWidget(self.editor)
        input_area.setSizes([235, 640])
        splitter.addWidget(input_area)

        result_panel = QWidget()
        result_layout = QVBoxLayout(result_panel)
        result_layout.setContentsMargins(0, 3, 0, 0)
        result_bar = QHBoxLayout()
        self.status = plain("Ejecuta una consulta para ver los resultados.", "muted")
        self.status.setWordWrap(True)
        result_bar.addWidget(self.status, 1)
        self.previous = self.action(
            result_bar, "Anterior", lambda: self.page(self.offset - PREVIEW_PAGE)
        )
        self.next = self.action(
            result_bar, "Siguiente", lambda: self.page(self.offset + PREVIEW_PAGE)
        )
        result_layout.addLayout(result_bar)
        self.table = QTableView()
        self.model = model_type(self.table)
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setDefaultSectionSize(150)
        self.table.verticalHeader().setDefaultSectionSize(25)
        result_layout.addWidget(self.table, 1)
        splitter.addWidget(result_panel)
        splitter.setSizes([240, 245])
        layout.addWidget(splitter, 1)

        commands = QHBoxLayout()
        self.run = self.action(commands, "Ejecutar", self.execute)
        self.run.setProperty("primary", True)
        self.run.setShortcut("Ctrl+Return")
        self.plan = self.action(commands, "Ver plan", lambda: self.execute(explain=True))
        self.cancel_button = self.action(commands, "Cancelar", self.cancel)
        commands.addStretch()
        self.open_button = self.action(commands, "Abrir SQL…", self.open_query)
        self.save_button = self.action(commands, "Guardar SQL…", self.save_query)
        layout.insertLayout(1, commands)
        outputs = QHBoxLayout()
        outputs.addStretch()
        self.save_result = self.action(outputs, "Crear dataset…", self.create_dataset)
        self.export_result = self.action(outputs, "Exportar resultado…", self.export)
        layout.addLayout(outputs)
        self.engine.currentIndexChanged.connect(self.change_engine)
        self.setAccessibleName("Editor SQL")
        self.update_sources()

    @staticmethod
    def action(layout, title, callback):
        button = QPushButton(title)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def context(self, project, datasets, selected):
        previous = self.default_query()
        if self.project != project:
            self.clear_result()
        self.project = project
        self.datasets = datasets
        self.selected = selected
        self.refresh_names()
        if self.engine.currentData() == "duckdb":
            if self.editor.toPlainText() in {previous, DEFAULT_QUERY}:
                self.editor.setPlainText(self.default_query())
            self.update_sources()

    def refresh_names(self):
        self.defaults = default_table_names(self.datasets)
        self.overrides = self.window.catalog.sql_table_names(self.project) if self.project else {}
        self.table_names = self.defaults | self.overrides
        self.aliases = project_aliases(self.datasets, self.selected, self.overrides)

    def default_query(self):
        if self.engine.currentData() != "duckdb":
            return "SELECT 1;"
        name = self.table_names.get(self.selected)
        return f"SELECT *\nFROM {identifier(name)}\nLIMIT 100;" if name else DEFAULT_QUERY

    def update_rename(self):
        self.rename.setEnabled(
            self.window.job is None
            and self.engine.currentData() == "duckdb"
            and self.tables.currentItem() is not None
        )

    def rename_table(self):
        item = self.tables.currentItem()
        if item is None or self.engine.currentData() != "duckdb" or self.window.job is not None:
            return
        dataset = item.data(Qt.ItemDataRole.UserRole + 1)
        old_template = self.default_query()
        name, accepted = QInputDialog.getText(
            self,
            "Cambiar nombre SQL",
            "Nombre de tabla en este proyecto",
            text=self.table_names[dataset],
        )
        if not accepted:
            return
        try:
            self.refresh_names()
            name = validate_table_name(name, dataset, self.defaults, self.overrides)
            self.window.catalog.set_sql_table_name(self.project, dataset, name)
        except (ValueError, sqlite3.Error) as error:
            self.window.show_error("Nombre SQL", str(error))
            return
        self.refresh_names()
        self.update_sources(dataset)
        if self.editor.toPlainText() == old_template:
            self.editor.setPlainText(self.default_query())
        self.status.setText(f"Nombre SQL guardado: {name}")

    def clear_result(self):
        if self.result:
            self.result.path.unlink(missing_ok=True)
        self.result = None
        self.offset = 0
        self.model.replace([], [], 0)
        self.status.setText("Ejecuta una consulta para ver los resultados.")

    def change_engine(self):
        self.clear_result()
        name = self.table_names.get(self.selected)
        project_template = (
            f"SELECT *\nFROM {identifier(name)}\nLIMIT 100;" if name else DEFAULT_QUERY
        )
        if self.editor.toPlainText() in {DEFAULT_QUERY, project_template, "SELECT 1;"}:
            self.editor.setPlainText(self.default_query())
        self.update_sources()
        self.sync(self.window.job is None)

    def update_sources(self, selected=None):
        mode = self.engine.currentData()
        self.tables.clear()
        suggestions = []
        references = {}
        if mode == "duckdb":
            for dataset, alias in self.table_names.items():
                reference = identifier(alias)
                item = QListWidgetItem(f"{alias}  ·  {self.datasets[dataset]['name']}", self.tables)
                item.setData(Qt.ItemDataRole.UserRole, reference)
                item.setData(Qt.ItemDataRole.UserRole + 1, dataset)
                if dataset == (selected or self.selected):
                    self.tables.setCurrentItem(item)
                names = list(dict(json.loads(self.datasets[dataset]["schema"])))
                item.setToolTip("\n".join(names))
                suggestions.append(alias)
                references[alias] = reference
                suggestions.extend(
                    name if name.isidentifier() else identifier(name) for name in names
                )
            active = self.table_names.get(self.selected)
            label = f"Dataset activo: {active}" if active else ""
        elif mode == "sqlite":
            label = self.sqlite_path.name if self.sqlite_path else ""
        else:
            config = self.postgres
            label = f"{config.user}@{config.host}:{config.port}/{config.database}" if config else ""
        self.endpoint.setText(label)
        self.editor.suggest(suggestions, references)
        self.update_rename()

    def choose_source(self):
        mode = self.engine.currentData()
        if mode == "sqlite":
            path, _ = QFileDialog.getOpenFileName(
                self, "Abrir SQLite", "", "SQLite (*.sqlite *.sqlite3 *.db *.db3);;Todos (*.*)"
            )
            if not path:
                return
            self.sqlite_path = Path(path)
        elif mode == "postgres":
            dialog = PostgresDialog(self.postgres, self)
            if not dialog.exec():
                return
            self.postgres = dialog.config()
        else:
            return
        self.clear_result()
        self.update_sources()
        self.list_tables()

    def source(self):
        mode = self.engine.currentData()
        return Source(
            mode,
            self.sqlite_path if mode == "sqlite" else None,
            self.postgres if mode == "postgres" else None,
        )

    def list_tables(self):
        source = self.source()

        def show(tables):
            self.tables.clear()
            for name in tables:
                item = QListWidgetItem(name, self.tables)
                item.setData(Qt.ItemDataRole.UserRole, name)
            self.editor.suggest(tables)
            self.status.setText(f"{len(tables):,} tablas y vistas visibles.")

        self.window.start_job(
            lambda: available_tables(source), show, self.failure, "Consultando tablas…"
        )

    def insert_reference(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if self.editor.toPlainText().strip() in {"", DEFAULT_QUERY, self.default_query()}:
            self.editor.setPlainText(f"SELECT *\nFROM {name}\nLIMIT 100;")
        else:
            self.editor.insertPlainText(name)
        self.editor.setFocus()

    def sync(self, ready):
        mode = self.engine.currentData()
        configured = (
            mode == "duckdb"
            or (mode == "sqlite" and self.sqlite_path is not None)
            or (mode == "postgres" and self.postgres is not None)
        )
        self.engine.setEnabled(ready)
        self.tables.setEnabled(ready)
        self.rename.setEnabled(ready and mode == "duckdb" and self.tables.currentItem() is not None)
        self.editor.setReadOnly(not ready)
        self.choose.setEnabled(ready and mode != "duckdb")
        self.reload.setEnabled(ready and configured and mode != "duckdb")
        self.run.setEnabled(ready and configured)
        self.plan.setEnabled(ready and configured)
        self.cancel_button.setEnabled(
            self.token is not None and not ready and not self.token.event.is_set()
        )
        self.open_button.setEnabled(ready)
        self.save_button.setEnabled(ready)
        self.save_result.setEnabled(ready and self.result is not None and self.project is not None)
        self.export_result.setEnabled(ready and self.result is not None)
        self.previous.setEnabled(ready and self.offset > 0)
        self.next.setEnabled(
            ready and self.result is not None and self.offset + PREVIEW_PAGE < self.result.rows
        )

    def execute(self, *, explain=False):
        query = self.editor.toPlainText()
        source = self.source()
        aliases = dict(self.aliases)
        self.token = token = CancelQuery()
        self.status.setText("Ejecutando consulta…")

        def done(result):
            self.token = None
            self.clear_result()
            self.result = result
            self.page(0)

        self.window.start_job(
            lambda: run_query(
                self.window.catalog,
                source,
                query,
                Path(self.temporary.name),
                aliases=aliases,
                cancel=token,
                explain=explain,
            ),
            done,
            self.failure,
            "Ejecutando SQL…",
        )

    def failure(self, error):
        self.token = None
        self.status.setText(error)
        self.sync(True)
        if error != "Consulta cancelada.":
            self.window.show_error("Consulta SQL", error)

    def cancel(self):
        if self.token:
            self.token.cancel()
            self.status.setText("Cancelando consulta…")
            self.sync(False)

    def page(self, offset):
        result = self.result
        if result is None:
            return

        def show(rows):
            self.offset = offset
            self.model.replace(rows, result.columns, offset)
            detail = (
                f"Filas {offset + 1:,}–{offset + len(rows):,} de {result.rows:,}"
                if rows
                else "0 filas"
            )
            self.status.setText(detail)
            self.table.scrollToTop()
            self.sync(True)

        self.window.start_job(
            lambda: query_page(result.path, offset, PREVIEW_PAGE),
            show,
            self.failure,
            "Leyendo resultado…",
        )

    def create_dataset(self):
        name, ok = QInputDialog.getText(self, "Crear dataset", "Nombre", text="Resultado SQL")
        if ok:
            result, project = self.result, self.project
            self.window.start_job(
                lambda: save_query_result(self.window.catalog, project, result, name),
                self.window.refresh_datasets,
                self.failure,
                "Guardando resultado SQL…",
            )

    def export(self):
        path = export_destination(self, "resultado_sql")
        if path is None:
            return
        result = self.result
        self.window.start_job(
            lambda: export_snapshot(
                self.window.catalog, result.path, path, source=result.source.sqlite_path
            ),
            lambda count: QMessageBox.information(
                self, "Exportación terminada", f"{count:,} filas en\n{path}"
            ),
            self.failure,
            "Exportando SQL…",
        )

    def open_query(self):
        path, _ = QFileDialog.getOpenFileName(self, "Abrir consulta", "", "SQL (*.sql)")
        if path:
            try:
                self.editor.setPlainText(Path(path).read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError) as error:
                self.failure(str(error))

    def save_query(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Guardar consulta", "consulta.sql", "SQL (*.sql)"
        )
        if path:
            path = Path(path)
            if not path.suffix:
                path = path.with_suffix(".sql")
                if path.exists() and not confirm(
                    self, "Reemplazar archivo", f"¿Reemplazar «{path.name}»?"
                ):
                    return
            try:
                if (
                    path.resolve().is_relative_to(self.window.catalog.root.resolve())
                    or path.resolve()
                    in (source.resolve() for source in self.window.catalog.protected_sources())
                    or (self.sqlite_path and path.resolve() == self.sqlite_path.resolve())
                ):
                    raise ValueError(
                        "Elige un archivo fuera del catálogo y distinto de los originales."
                    )
                path.write_text(self.editor.toPlainText(), encoding="utf-8")
            except (OSError, ValueError) as error:
                self.failure(str(error))

    def dispose(self):
        self.temporary.cleanup()
