import json
import sqlite3
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QAction, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .analytics_ui import AnalysisPage
from .cleaning import affected_rows, clean_dataset
from .engine import (
    DELIMITED,
    EXCEL,
    SUPPORTED,
    ImportOptions,
    guess_delimited,
    import_dataset,
    query_page,
    sheets,
)
from .filters import Condition, Filter, export_code, filter_page
from .help_ui import HelpPage
from .history import History
from .monitoring_ui import MonitorPage
from .pipeline_ui import PipelinePage
from .quality import aggregate, dashboard, profile
from .quality_ui import (
    CleaningDialog,
    CodeDialog,
    DashboardPage,
    FilterDialog,
    ProfilePage,
    display,
)
from .repository import Catalog
from .revision_ui import RevisionControls
from .rules import suggest_rules
from .session import Session
from .sql_ui import DEFAULT_QUERY, SqlPage
from .theme import ACCENT, ERROR, GAP, STYLE, HealthHeader
from .windows_entry import bundle_root
from .workers import Job
from .wrangling_ui import WrangleControls

PAGE_SIZE = 250
ROOT_INDEX = QModelIndex()


def label(text: str, role: str = "") -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("role", role)
    return widget


def dialog_buttons(dialog: QDialog) -> QDialogButtonBox:
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Aceptar")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class PageModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.schema = []
        self.offset = 0

    def replace(self, rows, schema, offset):
        self.beginResetModel()
        self.rows, self.schema, self.offset = rows, schema, offset
        self.endResetModel()

    def rowCount(self, parent=ROOT_INDEX):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=ROOT_INDEX):
        return 0 if parent.isValid() else len(self.schema)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        value = self.rows[index.row()][index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return "∅" if value is None else str(value)
        if role == Qt.ItemDataRole.ToolTipRole:
            return "Valor nulo" if value is None else str(value)
        if role == Qt.ItemDataRole.ForegroundRole and value is None:
            return QColor(ERROR)
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Vertical:
            return self.offset + section + 1 if role == Qt.ItemDataRole.DisplayRole else None
        if not 0 <= section < len(self.schema):
            return None
        name, kind = self.schema[section]
        if role == Qt.ItemDataRole.DisplayRole:
            return f"{name}\n{kind}"
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{name} ({kind})"
        return None


class MainWindow(QMainWindow):
    page_size = PAGE_SIZE

    def __init__(self, catalog: Catalog):
        super().__init__()
        self.catalog = catalog
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.job = None
        self.pending = []
        self.offset = 0
        self.dataset = None
        self.history = History({})
        self.active_filter = None
        self.visible_rows = 0
        self.dashboard_report = None
        self.profiles = {}
        self.setWindowTitle("Data Quality Lab")
        self.resize(1280, 760)
        self.last_analysis = None
        self.setMinimumSize(700, 480)
        self.setAcceptDrops(True)
        self.setStyleSheet(STYLE)

        menu = self.menuBar().addMenu("&Proyecto")
        self.new_action = menu.addAction("Nuevo proyecto", self.new_project, "Ctrl+N")
        self.edit_action = menu.addAction("Editar proyecto", self.edit_project)
        self.import_action = menu.addAction("Importar archivos…", self.choose_files, "Ctrl+I")
        menu.addSeparator()
        menu.addAction("Abrir carpeta de datos", self.open_data_folder)
        help_menu = self.menuBar().addMenu("A&yuda")
        root = bundle_root()
        manual = root / "manuales" / "index.html"
        if not manual.is_file():
            manual = root / "README.md"
        help_menu.addAction(
            "Abrir documentación", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(manual)))
        )
        help_menu.addAction(
            "Abrir datasets de demostración",
            lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(root / "examples" / "datasets"))
            ),
        )

        shell = QWidget()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        header = QFrame(objectName="header")
        header.setFixedHeight(46)
        actions = QHBoxLayout(header)
        actions.setContentsMargins(8, 0, 8, 0)
        actions.setSpacing(GAP)
        sidebar_toggle = QPushButton("☰")
        sidebar_toggle.setCheckable(True)
        sidebar_toggle.setChecked(True)
        sidebar_toggle.setAccessibleName("Mostrar navegación")
        sidebar_toggle.setToolTip("Mostrar u ocultar navegación")
        actions.addWidget(sidebar_toggle)
        self.breadcrumb = label("Proyecto / Dashboard", "breadcrumb")
        self.breadcrumb.setMinimumWidth(0)
        actions.addWidget(self.breadcrumb, 1)
        self.search_button = QPushButton("Buscar  Ctrl+K")
        self.search_button.setToolTip("Buscar vistas y acciones")
        self.search_button.clicked.connect(self.search_commands)
        actions.addWidget(self.search_button)
        search = QAction("Buscar acciones", self)
        search.setShortcut("Ctrl+K")
        search.triggered.connect(self.search_commands)
        self.addAction(search)
        self.analyze = QPushButton("Ejecutar análisis")
        self.analyze.setProperty("primary", True)
        self.analyze.clicked.connect(self.run_analysis)
        actions.addWidget(self.analyze)
        shell_layout.addWidget(header)

        workspace = QWidget(objectName="workspace")
        work = QHBoxLayout(workspace)
        work.setContentsMargins(0, 0, 0, 0)
        work.setSpacing(0)
        shell_layout.addWidget(workspace, 1)

        self.sidebar = QFrame(objectName="sidebar")
        self.sidebar.setFixedWidth(228)
        sidebar_toggle.toggled.connect(self.sidebar.setVisible)
        self.sidebar_toggle = sidebar_toggle
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)
        sidebar_scroll = QScrollArea(objectName="sidebarScroll")
        sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        sidebar_scroll.setWidgetResizable(True)
        sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sidebar_body = QWidget(objectName="sidebarBody")
        sidebar_scroll.setWidget(sidebar_body)
        sidebar_layout.addWidget(sidebar_scroll, 1)
        side = QVBoxLayout(sidebar_body)
        side.setContentsMargins(12, 12, 12, 10)
        side.setSpacing(GAP)
        side.addWidget(label("Data Quality Lab", "title"))
        side.addWidget(label("Proyectos", "section"))
        self.projects = QComboBox()
        self.projects.setAccessibleName("Proyecto activo")
        self.projects.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.projects.setMinimumContentsLength(12)
        side.addWidget(self.projects)
        self.new_button = QPushButton("Nuevo proyecto")
        self.new_button.clicked.connect(self.new_project)
        side.addWidget(self.new_button)
        self.edit_button = QPushButton("Editar proyecto")
        self.edit_button.clicked.connect(self.edit_project)
        side.addWidget(self.edit_button)
        side.addSpacing(14)
        side.addWidget(label("Datasets", "section"))
        self.datasets = QComboBox()
        self.datasets.setAccessibleName("Dataset activo")
        self.datasets.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.datasets.setMinimumContentsLength(12)
        side.addWidget(self.datasets)
        self.import_button = QPushButton("Importar archivos…")
        self.import_button.clicked.connect(self.choose_files)
        actions.insertWidget(actions.indexOf(self.analyze), self.import_button)
        work.addWidget(self.sidebar)

        central = QWidget()
        main = QVBoxLayout(central)
        main.setContentsMargins(GAP, GAP, GAP, GAP)
        main.setSpacing(GAP)
        self.metadata = label("", "data")
        self.metadata.setWordWrap(True)
        main.addWidget(self.metadata)

        self.tabs = QTabWidget(objectName="views")
        self.tabs.tabBar().hide()
        self.dashboard_page = DashboardPage()
        self.dashboard_page.clean.clicked.connect(self.clean_missing)
        self.dashboard_page.history.clicked.connect(self.show_score_history)
        self.dashboard_page.provenance.clicked.connect(self.show_provenance)
        self.profile_page = ProfilePage()
        self.profile_page.columns.currentIndexChanged.connect(self.ensure_analysis)
        self.profile_page.calculate.clicked.connect(self.calculate)
        self.profile_page.suggestions.clicked.connect(self.propose_profile_rules)
        self.tabs.addTab(self.dashboard_page, "Dashboard")
        self.tabs.addTab(self.profile_page, "Perfil por columna")
        explorer = QWidget()
        explorer_layout = QVBoxLayout(explorer)
        explorer_layout.setContentsMargins(0, 0, 0, 0)
        revision_bar = QHBoxLayout()
        explorer_layout.addLayout(revision_bar)
        self.tabs.addTab(explorer, "Explorador")
        self.sql_page = SqlPage(self, PageModel)
        self.tabs.addTab(self.sql_page, "SQL")
        self.analysis_page = AnalysisPage(self, PageModel)
        self.tabs.addTab(self.analysis_page, "Análisis")
        self.pipeline_page = PipelinePage(self)
        self.tabs.addTab(self.pipeline_page, "Pipelines")
        self.monitor_page = MonitorPage(self)
        self.tabs.addTab(self.monitor_page, "Monitoreo")
        self.help_page = HelpPage()
        self.tabs.addTab(self.help_page, "Documentación")
        self.tabs.currentChanged.connect(self.ensure_analysis)
        self.workspace_pages = QStackedWidget()
        self.workspace_pages.addWidget(self.tabs)
        self.preview = None
        main.addWidget(self.workspace_pages, 1)
        self.navigation = []
        side.addSpacing(GAP)
        side.addWidget(label("Vistas", "section"))
        for index in range(self.tabs.count()):
            button = QPushButton(self.tabs.tabText(index))
            button.setProperty("navigation", True)
            button.setCheckable(True)
            button.clicked.connect(lambda _, tab=index: self.open_view(tab))
            side.addWidget(button)
            self.navigation.append(button)
        side.addStretch()
        engine_status = label("DuckDB · Motor local", "muted")
        engine_status.setContentsMargins(12, 5, 12, 8)
        sidebar_layout.addWidget(engine_status)
        self.tabs.currentChanged.connect(self.update_navigation)

        toolbar = QHBoxLayout()
        self.filter_button = QPushButton("Filtros y columnas…")
        self.filter_button.clicked.connect(self.configure_filter)
        self.reset_filter_button = QPushButton("Restablecer")
        self.reset_filter_button.clicked.connect(lambda: self.apply_filter(None))
        self.code_button = QPushButton("Ver código…")
        self.code_button.clicked.connect(self.show_filter_code)
        self.filter_status = label("", "data")
        self.quick_filter = QComboBox()
        self.quick_filter.setAccessibleName("Filtro rápido de calidad")
        self.quick_filter.addItems(("Calidad de filas", "Todas las filas", "Con faltantes"))
        self.quick_filter.activated.connect(self.apply_quick_filter)
        toolbar.addWidget(self.quick_filter)
        toolbar.addWidget(self.filter_button)
        toolbar.addWidget(self.reset_filter_button)
        toolbar.addWidget(self.code_button)
        toolbar.addStretch()
        self.inspector_button = QPushButton("Detalles")
        self.inspector_button.setCheckable(True)
        self.inspector_button.setToolTip("Inspeccionar la celda o columna seleccionada")
        self.inspector_button.clicked.connect(self.toggle_inspector)
        explorer_layout.addLayout(toolbar)
        explorer_layout.addWidget(self.filter_status)

        self.content = QStackedWidget()
        empty = QFrame()
        empty.setProperty("panel", True)
        empty_layout = QVBoxLayout(empty)
        self.empty_message = label("", "section")
        self.empty_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_message.setWordWrap(True)
        empty_layout.addWidget(self.empty_message)
        self.content.addWidget(empty)
        self.table = QTableView()
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.column_header = HealthHeader(self.table)
        self.table.setHorizontalHeader(self.column_header)
        self.column_header.sectionClicked.connect(self.inspect_column)
        self.model = PageModel(self.table)
        self.table.setModel(self.model)
        self.table.selectionModel().currentChanged.connect(self.update_inspector_selection)
        self.revisions = RevisionControls(self, revision_bar)
        self.wrangling = WrangleControls(self, revision_bar)
        self.quality_shortcuts = []
        for title, control in (
            ("Reglas y validaciones", self.revisions.rules_button),
            ("Duplicados exactos", self.revisions.dupes_button),
        ):
            shortcut = QPushButton(title)
            shortcut.setProperty("navigation", True)
            shortcut.clicked.connect(control.click)
            side.insertWidget(side.count() - 1, shortcut)
            self.quality_shortcuts.append(shortcut)
        actions.insertWidget(actions.indexOf(self.analyze), self.revisions.export_button)
        revision_bar.addStretch()
        self.content.addWidget(self.table)
        explorer_layout.addWidget(self.content, 1)

        footer = QHBoxLayout()
        self.range_label = label("", "data")
        self.previous = QPushButton("Anterior")
        self.next = QPushButton("Siguiente")
        self.previous.clicked.connect(lambda: self.load_page(self.offset - PAGE_SIZE))
        self.next.clicked.connect(lambda: self.load_page(self.offset + PAGE_SIZE))
        footer.addWidget(self.range_label)
        footer.addStretch()
        footer.addWidget(self.inspector_button)
        footer.addWidget(self.previous)
        footer.addWidget(self.next)
        explorer_layout.addLayout(footer)
        detail_area = QWidget()
        self.detail_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, detail_area)
        self.detail_layout.setContentsMargins(0, 0, 0, 0)
        self.detail_layout.setSpacing(0)
        self.detail_layout.addWidget(central, 1)
        work.addWidget(detail_area, 1)
        self.inspector = QFrame(objectName="inspector")
        inspection = QVBoxLayout(self.inspector)
        inspection.setContentsMargins(12, 8, 12, 8)
        heading = QHBoxLayout()
        heading.addWidget(label("Inspector", "section"), 1)
        close = QPushButton("×")
        close.setAccessibleName("Cerrar inspector")
        close.clicked.connect(self.close_inspector)
        heading.addWidget(close)
        inspection.addLayout(heading)
        self.inspected_name = label("", "section")
        self.inspected_name.setWordWrap(True)
        inspection.addWidget(self.inspected_name)
        self.inspected_stats = label("", "data")
        self.inspected_stats.setWordWrap(True)
        inspection.addWidget(self.inspected_stats)
        self.inspected_samples = QListWidget()
        self.inspected_samples.setAccessibleName("Muestras de la página")
        self.inspected_samples.setProperty("samples", True)
        inspection.addWidget(label("Muestras de la página", "muted"))
        inspection.addWidget(self.inspected_samples, 1)
        self.inspect_profile = QPushButton("Abrir perfil completo")
        self.inspect_profile.clicked.connect(self.open_inspected_profile)
        inspect_actions = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.inspect_actions = inspect_actions
        inspect_actions.addWidget(self.inspect_profile)
        self.inspect_missing = QPushButton("Filtrar faltantes")
        self.inspect_missing.clicked.connect(lambda: self.apply_quick_filter(2, self.inspected))
        inspect_actions.addWidget(self.inspect_missing)
        self.inspect_edit = QPushButton("Editar celda…")
        self.inspect_edit.clicked.connect(self.edit_inspected_cell)
        inspect_actions.addWidget(self.inspect_edit)
        inspection.addLayout(inspect_actions)
        self.detail_layout.addWidget(self.inspector)
        self.position_inspector()
        self.close_inspector()
        self.inspected = None
        self.inspected_index = QModelIndex()
        self.tabs.currentChanged.connect(self.close_inspector)
        self.setCentralWidget(shell)
        self.update_navigation()

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(135)
        self.progress.hide()
        self.statusBar().setFixedHeight(26)
        self.statusBar().setSizeGripEnabled(False)
        self.status_summary = label("", "data")
        self.statusBar().addPermanentWidget(self.status_summary)
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().showMessage("Listo")
        self.projects.currentIndexChanged.connect(self.project_changed)
        self.datasets.currentIndexChanged.connect(lambda: self.dataset_changed())
        self.session_project = None
        self.restoring_session = False
        self.session_timer = QTimer(self)
        self.session_timer.setSingleShot(True)
        self.session_timer.setInterval(400)
        self.session_timer.timeout.connect(self.persist_session)
        self.tabs.currentChanged.connect(self.queue_session_save)
        self.profile_page.columns.currentTextChanged.connect(self.queue_session_save)
        self.sql_page.editor.textChanged.connect(self.queue_session_save)
        self.refresh_projects(catalog.active_project())

    def open_view(self, index):
        self.close_preview()
        self.tabs.setCurrentIndex(index)

    def show_preview(self, title, contents):
        self.close_preview()
        self.close_inspector()
        self.preview = QWidget()
        layout = QVBoxLayout(self.preview)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(label(title, "section"), 1)
        close = QPushButton("Volver a la vista")
        close.clicked.connect(self.close_preview)
        heading.addWidget(close)
        layout.addLayout(heading)
        layout.addWidget(contents, 1)
        self.workspace_pages.addWidget(self.preview)
        self.workspace_pages.setCurrentWidget(self.preview)
        self.breadcrumb.setText(f"Proyecto / {title}")
        close.setFocus()

    def close_preview(self):
        if self.preview is not None:
            self.workspace_pages.setCurrentWidget(self.tabs)
            self.workspace_pages.removeWidget(self.preview)
            self.preview.deleteLater()
            self.preview = None
            self.update_navigation()

    def update_navigation(self):
        active = self.tabs.currentIndex()
        for i, button in enumerate(self.navigation):
            button.setChecked(active == i)
        self.breadcrumb.setText(f"Proyecto / {self.tabs.tabText(active)}")

    def run_analysis(self):
        if self.dataset is None or self.job is not None:
            return
        self.close_preview()
        if self.tabs.currentWidget() is self.analysis_page:
            if self.analysis_page.run.isEnabled():
                self.analysis_page.execute()
            return
        self.dashboard_report = None
        self.column_header.report = None
        if self.tabs.currentWidget() is self.dashboard_page:
            self.ensure_analysis()
        else:
            self.tabs.setCurrentWidget(self.dashboard_page)

    def search_commands(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Buscar acciones")
        dialog.resize(460, 340)
        layout = QVBoxLayout(dialog)
        query = QLineEdit()
        query.setPlaceholderText("Buscar vistas y acciones…")
        query.setAccessibleName("Buscar acciones")
        layout.addWidget(query)
        choices = QListWidget()
        layout.addWidget(choices)
        commands = [
            (self.tabs.tabText(i), lambda tab=i: self.open_view(tab))
            for i in range(self.tabs.count())
            if self.job is None
        ]
        for button in (
            self.new_button,
            self.edit_button,
            self.import_button,
            self.analyze,
            self.revisions.rules_button,
            self.revisions.dupes_button,
            self.revisions.export_button,
        ):
            if button.isEnabled():
                commands.append((button.text(), button.click))
        matches = []

        def update(text):
            matches[:] = [
                command for command in commands if text.casefold() in command[0].casefold()
            ]
            choices.clear()
            choices.addItems([name for name, _ in matches])
            choices.setCurrentRow(0)

        def activate():
            row = choices.currentRow()
            if row >= 0:
                dialog.accept()
                matches[row][1]()

        update("")
        query.textChanged.connect(update)
        query.returnPressed.connect(activate)
        choices.itemActivated.connect(activate)
        query.setFocus()
        dialog.exec()

    def apply_quick_filter(self, choice, column=None):
        if not self.dataset or self.job is not None or not choice:
            return
        self.quick_filter.setCurrentIndex(0)
        schema = tuple(self.schema())
        columns = self.active_filter.columns if self.active_filter else schema
        if choice == 1:
            self.apply_filter(None if columns == schema else Filter(columns))
            return
        conditions = tuple(
            Condition(name, "Es faltante") for name in ((column,) if column else schema)
        )
        if conditions:
            self.apply_filter(Filter(columns, conditions, match_all=False))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "inspect_actions"):
            self.position_inspector()

    def position_inspector(self):
        compact = self.width() < 1080
        self.sidebar.setFixedWidth(192 if self.width() < 800 else 228)
        self.detail_layout.setDirection(
            QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        )
        self.inspect_actions.setDirection(
            QBoxLayout.Direction.LeftToRight if compact else QBoxLayout.Direction.TopToBottom
        )
        self.inspector.setMinimumWidth(0 if compact else 240)
        self.inspector.setMaximumWidth(16777215 if compact else 240)
        self.inspector.setMaximumHeight(210 if compact else 16777215)

    def close_inspector(self):
        self.inspector.hide()
        self.inspector_button.setChecked(False)

    def toggle_inspector(self, opened):
        if not opened:
            self.close_inspector()
            return
        index = self.table.currentIndex()
        self.inspect_column(index.column() if index.isValid() else 0, index)

    def update_inspector_selection(self, index, _previous):
        if self.inspector_button.isChecked() and index.isValid():
            self.inspect_column(index.column(), index)

    def inspect_column(self, column, index=ROOT_INDEX):
        if not 0 <= column < len(self.model.schema) or self.job is not None:
            return
        self.inspected, kind = self.model.schema[column]
        self.inspected_index = index
        self.inspected_name.setText(self.inspected)
        stats = [kind]
        report = self.dashboard_report
        if report is not None:
            missing = report.column_missing.get(self.inspected, 0)
            stats.append(f"{report.rows - missing:,} presentes · {missing:,} faltantes")
        else:
            stats.append("Completitud disponible al ejecutar el análisis")
        if index.isValid():
            stats.append(f"Fila {self.offset + index.row() + 1:,} de la vista")
        self.inspected_samples.clear()
        if index.isValid():
            value = self.model.data(index)
            excerpt = value if len(value) <= 72 else value[:69] + "…"
            stats.append(f"Valor seleccionado: {excerpt}")
            self.inspected_stats.setToolTip(self.model.data(index, Qt.ItemDataRole.ToolTipRole))
        else:
            self.inspected_stats.setToolTip("")
        self.inspected_stats.setText("\n".join(stats))
        values = ["∅" if row[column] is None else str(row[column]) for row in self.model.rows[:8]]
        for value in values:
            self.inspected_samples.addItem(value)
            self.inspected_samples.item(self.inspected_samples.count() - 1).setToolTip(value)
        self.inspect_edit.setEnabled(index.isValid() and self.active_filter is None)
        self.inspector_button.setChecked(True)
        self.inspector.show()

    def edit_inspected_cell(self):
        if self.inspect_edit.isEnabled() and self.inspected_index.isValid():
            self.table.setCurrentIndex(self.inspected_index)
            self.revisions.edit_cell()

    def open_inspected_profile(self):
        if self.inspected is not None and self.job is None:
            self.profile_page.columns.setCurrentText(self.inspected)
            self.tabs.setCurrentWidget(self.profile_page)

    def open_data_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.catalog.root)))

    def refresh_projects(self, selected):
        self.projects.blockSignals(True)
        self.projects.clear()
        for project in self.catalog.projects():
            self.projects.addItem(project["name"], project["id"])
        index = self.projects.findData(selected)
        self.projects.setCurrentIndex(max(0, index) if self.projects.count() else -1)
        self.projects.blockSignals(False)
        self.project_changed()

    def project_changed(self):
        self.persist_session()
        self.session_timer.stop()
        project_id = self.projects.currentData()
        self.session_project = project_id
        if project_id:
            self.catalog.select_project(project_id)
        session = Session.parse(self.catalog.workspace(project_id)) if project_id else Session()
        self.restoring_session = True
        try:
            index = next(
                (i for i in range(self.tabs.count()) if self.tabs.tabText(i) == session.view), 0
            )
            self.tabs.blockSignals(True)
            self.tabs.setCurrentIndex(index)
            self.tabs.blockSignals(False)
            self.update_navigation()
            self.refresh_datasets(session=session)
            self.sql_page.editor.setPlainText(
                session.draft
                if session.draft not in {None, DEFAULT_QUERY}
                else self.sql_page.default_query()
            )
        finally:
            self.restoring_session = False

    def queue_session_save(self):
        if self.session_project and not self.restoring_session:
            self.session_timer.start()

    def persist_session(self):
        if not self.session_project or self.restoring_session:
            return
        if self.job is not None and not self.model.schema and self.dataset is not None:
            self.queue_session_save()
            return
        snapshot = Session(
            self.dataset["id"] if self.dataset else None,
            self.tabs.tabText(self.tabs.currentIndex()),
            self.offset,
            self.active_filter,
            self.profile_page.columns.currentText(),
            None
            if self.sql_page.editor.toPlainText() == self.sql_page.default_query()
            else self.sql_page.editor.toPlainText(),
        )
        try:
            self.catalog.save_workspace(self.session_project, snapshot.serialize())
        except sqlite3.Error:
            self.statusBar().showMessage("No se pudo guardar el estado de la sesión.", 6000)

    def refresh_datasets(self, selected=None, *, offset=0, session=None):
        project_id = self.projects.currentData()
        versions = {}
        self.datasets.blockSignals(True)
        self.datasets.clear()
        if project_id:
            selected = selected or self.catalog.active_dataset(project_id)
            for row in self.catalog.datasets(project_id):
                dataset = dict(row)
                versions[dataset["id"]] = dataset
                self.datasets.addItem(row["name"], dataset)
                index = self.datasets.count() - 1
                self.datasets.setItemData(index, row["source"], Qt.ItemDataRole.ToolTipRole)
        index = next(
            (
                i
                for i in range(self.datasets.count())
                if self.datasets.itemData(i)["id"] == selected
            ),
            0,
        )
        self.datasets.setCurrentIndex(index if self.datasets.count() else -1)
        self.datasets.blockSignals(False)
        self.history = History(versions)
        self.dataset_changed(offset, session=session)

    def select_version(self, dataset_id):
        for index in range(self.datasets.count()):
            if self.datasets.itemData(index)["id"] == dataset_id:
                self.datasets.setCurrentIndex(index)
                return

    def dataset_changed(self, offset=0, *, session=None):
        self.close_preview()
        self.dataset = self.datasets.currentData()
        self.pipeline_page.context(self.projects.currentData())
        self.monitor_page.context(self.projects.currentData())
        self.analysis_page.context(self.dataset, self.history.versions)
        self.sql_page.context(
            self.projects.currentData(),
            self.history.versions,
            self.dataset["id"] if self.dataset else None,
        )
        self.active_filter = None
        self.visible_rows = self.dataset["rows"] if self.dataset else 0
        self.dashboard_report = None
        self.dashboard_page.set_validity(None)
        self.profiles.clear()
        self.last_analysis = None
        self.column_header.report = None
        self.close_inspector()
        self.inspected = None
        self.filter_status.clear()
        names = tuple(self.schema())
        self.profile_page.reset(names)
        restore_dataset = self.dataset and session and session.dataset == self.dataset["id"]
        if restore_dataset and session.column in names:
            self.profile_page.columns.blockSignals(True)
            self.profile_page.columns.setCurrentText(session.column)
            self.profile_page.columns.blockSignals(False)
        self.dashboard_page.reset(
            "Calculando al abrir el dashboard…"
            if names
            else "Selecciona un dataset para calcular sus métricas."
        )
        self.model.replace([], [], 0)
        self.offset = 0
        self.range_label.clear()
        if self.dataset:
            dataset = self.dataset
            self.catalog.select_dataset(dataset["project_id"], dataset["id"])
            columns = len(json.loads(dataset["schema"]))
            self.metadata.setText(
                f"{dataset['name']}  ·  {dataset['rows']:,} filas  ·  "
                f"{columns} columnas  ·  {dataset['source_size']:,} bytes de origen"
            )
            self.metadata.setToolTip(f"{dataset['source']}\nImportado: {dataset['imported']}")
            self.content.setCurrentWidget(self.table)
            last = (max(0, dataset["rows"] - 1) // PAGE_SIZE) * PAGE_SIZE
            if restore_dataset:
                offset = (session.offset // PAGE_SIZE) * PAGE_SIZE
                self.active_filter = session.spec
            self.load_page(min(offset, last), restoring=bool(restore_dataset))
        else:
            self.metadata.clear()
            self.metadata.setToolTip("")
            self.content.setCurrentIndex(0)
            self.empty_message.setText(
                "Importa un archivo para explorar sus datos."
                if self.projects.currentData()
                else "Crea un proyecto para comenzar."
            )
        self.sync_controls()

    def schema(self):
        return dict(json.loads(self.dataset["schema"])) if self.dataset else {}

    def dataset_path(self):
        return self.catalog.parquet(self.dataset["id"])

    def sync_controls(self):
        ready = self.job is None
        has_project = bool(self.projects.currentData())
        self.progress.setVisible(not ready)
        self.projects.setEnabled(ready and self.projects.count() > 0)
        self.datasets.setEnabled(ready and self.datasets.count() > 0)
        for control in (self.new_button, self.new_action):
            control.setEnabled(ready)
        for control in (self.import_button, self.import_action, self.edit_button, self.edit_action):
            control.setEnabled(ready and has_project)
        loaded = ready and self.dataset is not None and bool(self.model.schema)
        self.previous.setEnabled(loaded and self.offset > 0)
        self.next.setEnabled(loaded and self.offset + PAGE_SIZE < self.visible_rows)
        self.tabs.tabBar().setEnabled(ready)
        for button in self.navigation:
            button.setEnabled(ready)
        self.analysis_page.sync(ready)
        self.pipeline_page.sync(ready)
        self.monitor_page.sync(ready)
        self.analyze.setEnabled(ready and self.dataset is not None)
        self.quick_filter.setEnabled(loaded)
        self.inspector_button.setEnabled(loaded)
        self.inspect_missing.setEnabled(loaded)
        self.inspect_profile.setEnabled(loaded)
        self.inspect_edit.setEnabled(
            loaded and self.inspected_index.isValid() and self.active_filter is None
        )
        self.metadata.setVisible(self.dataset is not None)
        self.filter_status.setVisible(bool(self.filter_status.text()))
        report = self.dashboard_report
        rows = f"{report.rows:,}" if report else "—"
        score = f"{report.score:.1f}%" if report and report.score is not None else "—"
        latest = f"{self.last_analysis:%H:%M:%S}" if self.last_analysis else "—"
        self.status_summary.setText(
            f"Filas analizadas {rows}   ·   Calidad {score}   ·   Ejecución {latest}"
        )
        self.status_summary.setToolTip(
            "Filas del último análisis · Índice de calidad · Hora de ejecución"
        )

    def start_job(self, operation, success, failure, message):
        self.job = Job(operation)
        self.job.signals.succeeded.connect(lambda result: self.finish_job(success, result))
        self.job.signals.failed.connect(lambda error: self.finish_job(failure, error))
        self.sync_controls()
        self.statusBar().showMessage(message)
        self.pool.start(self.job)

    def finish_job(self, callback, result):
        self.job = None
        self.statusBar().showMessage("Listo")
        self.sync_controls()
        callback(result)

    def load_page(self, offset, *, restoring=False):
        if self.dataset is None or self.job is not None:
            return
        path = self.dataset_path()
        spec = self.active_filter

        def read():
            if spec is None:
                return query_page(path, offset, PAGE_SIZE), offset, None
            rows, total = filter_page(path, spec, offset, PAGE_SIZE, count=restoring)
            if total is not None:
                last = (max(0, total - 1) // PAGE_SIZE) * PAGE_SIZE
                if offset > last:
                    return filter_page(path, spec, last, PAGE_SIZE)[0], last, total
            return rows, offset, total

        def render(result):
            rows, position, total = result
            if total is not None:
                self.visible_rows = total
                self.filter_status.setText(
                    f"{len(spec.columns):,} columnas  ·  {total:,} de {self.dataset['rows']:,} filas"
                )
            self.render_page(rows, position)
            self.ensure_analysis()

        def failed(error):
            if restoring and spec is not None:
                self.active_filter = None
                self.filter_status.clear()
                self.load_page(0)
            elif restoring:
                self.statusBar().showMessage(f"No se pudo restaurar el dataset: {error}", 10000)
            else:
                self.show_error("No se pudo abrir el dataset", error)

        self.start_job(
            read,
            render,
            failed,
            "Leyendo página…",
        )

    def render_page(self, rows, offset):
        self.offset = offset
        schema = self.schema()
        columns = self.active_filter.columns if self.active_filter else schema
        self.close_inspector()
        self.inspected_index = QModelIndex()
        self.model.replace(rows, [(name, schema[name]) for name in columns], offset)
        self.table.scrollToTop()
        self.range_label.setText(
            f"Filas {offset + 1:,}–{offset + len(rows):,} de {self.visible_rows:,}"
            if rows
            else "0 filas"
        )
        self.sync_controls()
        self.queue_session_save()

    def ensure_analysis(self):
        if self.job is not None or self.dataset is None:
            return
        view = self.tabs.currentWidget()
        path = self.dataset_path()
        if view is self.dashboard_page and self.dashboard_report is None:
            view.reset("Calculando métricas del dataset…")
            dataset_id = self.dataset["id"]

            def measure():
                report = dashboard(path)
                self.catalog.record_score(dataset_id, report)
                return report

            def render(report):
                self.dashboard_report = report
                self.last_analysis = datetime.now()
                self.column_header.report = report
                self.column_header.viewport().update()
                view.render(report)
                self.sync_controls()

            self.start_job(
                measure,
                render,
                lambda error: view.reset(f"No se pudo calcular el dashboard. {error}"),
                "Calculando calidad…",
            )
        elif view is self.profile_page:
            name = view.columns.currentText()
            if not name:
                return
            view.pending("Calculando perfil…")
            if name in self.profiles:
                view.render(self.profiles[name])
                return

            def render(report):
                self.profiles[name] = report
                view.render(report)

            self.start_job(
                lambda: profile(path, name),
                render,
                lambda error: view.pending(f"No se pudo calcular el perfil. {error}"),
                "Calculando perfil…",
            )

    def propose_profile_rules(self):
        if self.dataset is None or self.job is not None:
            return
        report = self.profiles.get(self.profile_page.columns.currentText())
        if report is None:
            return
        options = suggest_rules(report)
        if not options:
            QMessageBox.information(self, "Reglas sugeridas", "Este perfil no generó propuestas.")
            return
        choice, accepted = QInputDialog.getItem(
            self,
            "Reglas sugeridas",
            "Elegí una propuesta para revisar y editar",
            [label for label, _ in options],
            editable=False,
        )
        if accepted:
            root = self.history.lineage(self.dataset["id"])[-1]["id"]
            self.revisions.add_rule(
                root, suggestion=next(item for item in options if item[0] == choice)
            )

    def analysis_dialog(self, title, explanation, draw):
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(850, 520)
        layout = QVBoxLayout(dialog)
        help_text = QLabel(explanation)
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        figure = Figure(layout="constrained")
        canvas = FigureCanvasQTAgg(figure)
        layout.addWidget(canvas, 1)
        draw(figure.subplots())
        close = QPushButton("Cerrar")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def show_score_history(self):
        if self.dataset is None or self.job is not None:
            return
        versions = self.history.lineage(self.dataset["id"])[::-1]

        def measure():
            scores = []
            for version in versions:
                key = version["id"]
                stored = self.catalog.dataset_score(key)
                if stored is None:
                    self.catalog.record_score(key, dashboard(self.catalog.parquet(key)))
                    stored = self.catalog.dataset_score(key)
                scores.append(stored["score"] if stored else float("nan"))
            return scores

        def present(scores):
            def draw(axes):
                positions = list(range(len(versions)))
                axes.plot(positions, scores, color=ACCENT, marker="o")
                labels = [f"{row['imported'][:10]}\n{row['id'][:8]}" for row in versions]
                step = max(1, (len(labels) + 7) // 8)
                ticks = sorted({*positions[::step], positions[-1]})
                axes.set_xticks(ticks, [labels[index] for index in ticks])
                axes.set_ylabel("DQ score (%)")
                axes.set_ylim(0, 105)
                axes.grid(axis="y", alpha=0.2)

            self.analysis_dialog(
                "Historial del DQ score",
                "Cada punto es una versión de la rama activa. El puntaje promedia completitud y "
                "unicidad. El cumplimiento de reglas se muestra por separado.",
                draw,
            )

        self.start_job(
            measure, present, lambda error: self.show_error("Historial", error), "Midiendo calidad…"
        )

    def show_provenance(self):
        if self.dataset is None or self.job is not None:
            return
        self.revisions.provenance()

    def calculate(self):
        view = self.profile_page
        path = self.dataset_path()
        name, function = view.columns.currentText(), view.function.currentText()
        numeric_text = view.numeric_text.isChecked()
        view.result.clear()
        self.start_job(
            lambda: aggregate(path, name, function, numeric_text),
            lambda value: view.result.setText(f"{function}({name}) = {display(value)}"),
            lambda error: view.result.setText(error),
            "Calculando función…",
        )

    def configure_filter(self):
        dialog = FilterDialog(tuple(self.schema()), self.active_filter, self)
        if dialog.exec():
            self.apply_filter(dialog.specification())

    def apply_filter(self, spec):
        path = self.dataset_path()
        source_rows = self.dataset["rows"]

        def evaluate():
            if spec is None:
                return query_page(path, 0, PAGE_SIZE), source_rows
            return filter_page(path, spec, 0, PAGE_SIZE, count=True)

        def render(result):
            rows, self.visible_rows = result
            self.active_filter = spec
            self.filter_status.setText(
                f"{len(spec.columns):,} columnas  ·  {self.visible_rows:,} de {source_rows:,} filas"
                if spec
                else ""
            )
            self.render_page(rows, 0)

        self.start_job(
            evaluate,
            render,
            lambda error: self.show_error("No se pudo aplicar el filtro", error),
            "Aplicando filtro…",
        )

    def show_filter_code(self):
        path = self.dataset_path()
        spec = self.active_filter
        options = json.loads(self.dataset["options"])
        original_suffix = Path(self.dataset["source"]).suffix.lower()
        import_options = options if "preserve_text" in options else None
        self.start_job(
            lambda: export_code(path, spec, import_options, original_suffix=original_suffix),
            lambda code: CodeDialog(code, self).exec(),
            lambda error: self.show_error("No se pudo generar el código", error),
            "Generando código…",
        )

    def clean_missing(self):
        names = tuple(self.schema())
        dialog = CleaningDialog(names, self.profile_page.columns.currentText(), self)
        if not dialog.exec():
            return
        dataset = self.dataset
        path = self.dataset_path()
        operation = dialog.operation()

        def failed(error):
            self.show_error("No se pudo limpiar el dataset", error)

        def review(count):
            if not count:
                self.show_error("Sin cambios", "Las columnas seleccionadas no tienen faltantes.")
                return
            if operation.action == "delete":
                verb = "eliminará" if count == 1 else "eliminarán"
            else:
                verb = "actualizará" if count == 1 else "actualizarán"
            affected = "1 fila" if count == 1 else f"{count:,} filas"
            choice = QMessageBox.question(
                self,
                "Confirmar limpieza",
                f"Se {verb} {affected} en una nueva copia del dataset. ¿Continuar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if choice == QMessageBox.StandardButton.Yes:
                self.start_job(
                    lambda: clean_dataset(self.catalog, dataset, operation),
                    self.refresh_datasets,
                    failed,
                    "Guardando dataset limpio…",
                )

        self.start_job(
            lambda: affected_rows(path, operation), review, failed, "Contando filas afectadas…"
        )

    def show_error(self, title, error):
        dialog = QMessageBox(QMessageBox.Icon.Warning, title, str(error), parent=self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.exec()

    def new_project(self):
        self.project_dialog()

    def edit_project(self):
        project_id = self.projects.currentData()
        project = next((row for row in self.catalog.projects() if row["id"] == project_id), None)
        if project:
            self.project_dialog(project)

    def project_dialog(self, project=None):
        dialog = QDialog(self)
        dialog.setWindowTitle("Editar proyecto" if project else "Nuevo proyecto")
        form = QFormLayout(dialog)
        name = QLineEdit(project["name"] if project else "")
        description = QPlainTextEdit(project["description"] if project else "")
        description.setMaximumHeight(100)
        form.addRow("Nombre", name)
        form.addRow("Descripción", description)
        buttons = dialog_buttons(dialog)
        accept = buttons.button(QDialogButtonBox.StandardButton.Ok)
        accept.setEnabled(bool(name.text().strip()))
        name.textChanged.connect(lambda value: accept.setEnabled(bool(value.strip())))
        form.addRow(buttons)
        if dialog.exec():
            try:
                project_id = self.catalog.save_project(
                    name.text(), description.toPlainText(), project["id"] if project else None
                )
            except (ValueError, sqlite3.Error) as error:
                self.show_error("No se pudo guardar el proyecto", error)
                return
            self.refresh_projects(project_id)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Importar datasets",
            "",
            "Datos (*.csv *.tsv *.txt *.xlsx *.xls *.json *.jsonl *.ndjson *.parquet)",
        )
        self.queue_files(paths)

    def queue_files(self, paths):
        if paths and self.job is None and self.projects.currentData():
            self.pending.extend(Path(path) for path in paths)
            self.import_next({})

    def import_next(self, results):
        project_id = self.projects.currentData()
        if not self.pending:
            if results.get("last"):
                self.refresh_datasets(results["last"])
                self.tabs.setCurrentWidget(self.dashboard_page)
            return
        source = self.pending.pop(0)
        suffix = source.suffix.lower()

        def configure(details):
            options = self.import_options(source, details)
            if options is None:
                self.import_next(results)
                return

            def imported(dataset_id):
                results["last"] = dataset_id
                self.import_next(results)

            self.start_job(
                lambda: import_dataset(self.catalog, project_id, source, options),
                imported,
                failed,
                f"Importando {source.name}…",
            )

        def failed(error):
            self.show_error(f"No se pudo importar {source.name}", error)
            self.import_next(results)

        if suffix in DELIMITED:
            self.start_job(lambda: guess_delimited(source), configure, failed, "Leyendo formato…")
        elif suffix in EXCEL:
            self.start_job(lambda: sheets(source), configure, failed, "Leyendo hojas…")
        else:
            configure(None)

    def import_options(self, source, details):
        suffix = source.suffix.lower()
        if suffix not in DELIMITED and suffix not in EXCEL:
            return ImportOptions()
        dialog = QDialog(self)
        dialog.setWindowTitle("Opciones de importación")
        form = QFormLayout(dialog)
        form.addRow(label(source.name, "section"))
        if suffix in EXCEL:
            sheet = QComboBox()
            sheet.addItems(details)
            form.addRow("Hoja", sheet)
        else:
            detected_delimiter, detected_encoding = details
            delimiter = QComboBox()
            for title, char in (
                ("Coma", ","),
                ("Punto y coma", ";"),
                ("Tabulación", "\t"),
                ("Barra vertical", "|"),
            ):
                delimiter.addItem(title, char)
            delimiter.setCurrentIndex(delimiter.findData(detected_delimiter))
            encoding = QComboBox()
            encoding.addItems(["utf-8-sig", "utf-16", "cp1252", "latin-1"])
            encoding.setCurrentText(detected_encoding)
            header = QCheckBox("La primera fila contiene encabezados")
            header.setChecked(True)
            preserve = QCheckBox("Conservar todas las columnas como texto")
            preserve.setChecked(True)
            preserve.setToolTip("Preserva ceros iniciales. Desmarca para inferir tipos.")
            form.addRow("Delimitador", delimiter)
            form.addRow("Codificación", encoding)
            form.addRow(header)
            form.addRow(preserve)
        form.addRow(dialog_buttons(dialog))
        if not dialog.exec():
            return None
        if suffix in EXCEL:
            return ImportOptions(sheet=sheet.currentText())
        return ImportOptions(
            delimiter.currentData(),
            encoding.currentText(),
            header.isChecked(),
            preserve.isChecked(),
        )

    def dragEnterEvent(self, event):
        if (
            self.job is None
            and self.projects.currentData()
            and any(
                url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in SUPPORTED
                for url in event.mimeData().urls()
            )
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        event.acceptProposedAction()
        self.queue_files(paths)

    def closeEvent(self, event):
        if (
            self.job is not None
            or self.pipeline_page.scheduled_job is not None
            or self.monitor_page.job is not None
        ):
            self.statusBar().showMessage("Espera a que termine la operación en curso.")
            event.ignore()
        else:
            self.session_timer.stop()
            self.persist_session()
            self.pipeline_page.timer.stop()
            self.monitor_page.timer.stop()
            self.sql_page.dispose()
            event.accept()
