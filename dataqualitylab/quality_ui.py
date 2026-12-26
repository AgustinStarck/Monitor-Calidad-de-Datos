"""Qt dashboard, column profile, and operation dialogs."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .cleaning import Cleaning
from .filters import OPERATORS, Condition, Filter, FilterCode
from .quality import FUNCTIONS, Dashboard, Profile, percentage
from .theme import GAP


def plain(text: str, role: str = "") -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setProperty("role", role)
    return widget


def display(value) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, float):
        return f"{value:.8g}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def percent(value: float | None) -> str:
    return "N/A" if value is None else f"{value:.1f} %"


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().deleteLater()
        elif item.layout() is not None:
            clear(item.layout())


def panel():
    widget = QFrame()
    widget.setProperty("panel", True)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(10, 8, 10, 8)
    layout.setSpacing(5)
    return widget, layout


class Bars(QWidget):
    def __init__(self, parent=None, *, tone=None):
        super().__init__(parent)
        self.tone = tone
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setColumnStretch(1, 1)
        self.grid.setVerticalSpacing(3)

    def show_values(self, entries, *, maximum=None):
        clear(self.grid)
        self.setMinimumHeight(0)
        ceiling = maximum if maximum is not None else max((n for _, n, _ in entries), default=0)
        if not entries:
            self.grid.addWidget(plain("Sin valores para graficar.", "muted"), 0, 0)
            return
        for row, (name, value, detail) in enumerate(entries):
            name_widget = plain(name if len(name) <= 37 else name[:34] + "…")
            name_widget.setToolTip(name)
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(round(value / ceiling * 1000) if ceiling else 0)
            bar.setFixedHeight(5)
            if self.tone:
                bar.setProperty("tone", self.tone)
            bar.setTextVisible(False)
            bar.setAccessibleName(name)
            bar.setAccessibleDescription(detail)
            bar.setToolTip(detail)
            self.grid.addWidget(name_widget, row, 0)
            self.grid.addWidget(bar, row, 1)
            self.grid.addWidget(plain(detail, "data"), row, 2)
        self.grid.activate()
        self.setMinimumHeight(self.grid.minimumSize().height())


def scroll_page():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    body = QWidget(objectName="workspace")
    layout = QVBoxLayout(body)
    layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(GAP)
    scroll.setWidget(body)
    return scroll, layout


class DashboardPage(QWidget):
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll, layout = scroll_page()
        outer.addWidget(scroll)
        self.status = plain("", "muted")
        layout.addWidget(self.status)
        self.results = QWidget()
        layout.addWidget(self.results)
        result = QVBoxLayout(self.results)
        result.setContentsMargins(0, 0, 0, 0)

        self.cards = {}
        self.indicators = {}
        grid = QGridLayout()
        for index, key in enumerate(
            (
                "Índice de calidad",
                "Completitud",
                "Unicidad",
                "Celdas faltantes",
                "Filas con faltantes",
                "Validez",
            )
        ):
            card, box = panel()
            box.addWidget(plain(key, "muted"))
            value = plain("N/A", "kpi")
            box.addWidget(value)
            self.cards[key] = value
            if key in ("Índice de calidad", "Completitud", "Unicidad", "Celdas faltantes"):
                indicator = QProgressBar()
                indicator.setRange(0, 1000)
                indicator.setFixedHeight(4)
                indicator.setTextVisible(False)
                indicator.setAccessibleName(key)
                indicator.setProperty(
                    "tone",
                    {
                        "Completitud": "valid",
                        "Unicidad": "warning",
                        "Celdas faltantes": "error",
                    }.get(key),
                )
                box.addWidget(indicator)
                self.indicators[key] = indicator
            grid.addWidget(card, index // 3, index % 3)
        result.addLayout(grid)
        self.cards["Índice de calidad"].setToolTip(
            "Promedio de completitud y unicidad. Otras dimensiones requieren reglas o referencias."
        )
        self.summary = plain("", "data")
        self.summary.setWordWrap(True)
        result.addWidget(self.summary)
        self.dimensions = plain("Consistencia, integridad, actualidad y exactitud · N/A", "muted")
        self.dimensions.setWordWrap(True)
        result.addWidget(self.dimensions)

        card, box = panel()
        self.bar_title = plain("Faltantes por columna", "section")
        box.addWidget(self.bar_title)
        help_text = plain(
            "Identificá las columnas que conviene revisar primero. Cada barra muestra "
            "qué proporción de filas tiene un valor faltante en esa columna.",
            "muted",
        )
        help_text.setWordWrap(True)
        box.addWidget(help_text)
        self.bars = Bars(tone="error")
        box.addWidget(self.bars)
        result.addWidget(card)
        self.clean = QPushButton("Limpiar faltantes…")
        self.clean.setProperty("primary", True)
        result.addWidget(self.clean, alignment=Qt.AlignmentFlag.AlignLeft)
        self.history = QPushButton("Historial del DQ score…")
        result.addWidget(self.history, alignment=Qt.AlignmentFlag.AlignLeft)
        self.provenance = QPushButton("Grafo de origen…")
        result.addWidget(self.provenance, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self.reset("Selecciona un dataset para calcular sus métricas.")

    def set_validity(self, value):
        self.cards["Validez"].setText(percent(value))

    def reset(self, status):
        self.results.hide()
        self.status.setText(status)

    def render(self, report: Dashboard):
        absent = report.missing_cells
        missing_percent = percent(percentage(absent, report.cells))
        self.cards["Celdas faltantes"].setText(f"{absent:,}  ·  {missing_percent}")
        self.cards["Completitud"].setText(percent(report.completeness))
        self.cards["Unicidad"].setText(percent(report.uniqueness))
        self.cards["Índice de calidad"].setText(percent(report.score))
        self.cards["Índice de calidad"].setAccessibleName("DQ score global")
        self.cards["Índice de calidad"].setToolTip(
            "DQ score global: promedio de completitud y unicidad."
        )
        self.cards["Filas con faltantes"].setText(f"{report.rows_missing:,}")
        self.cards["Validez"].setToolTip(
            "Disponible en Reglas de calidad al ejecutar las validaciones."
        )
        for name, value in (
            ("Índice de calidad", report.score),
            ("Completitud", report.completeness),
            ("Unicidad", None if report.uniqueness is None else 100 - report.uniqueness),
            ("Celdas faltantes", percentage(absent, report.cells)),
        ):
            indicator = self.indicators[name]
            indicator.setVisible(value is not None)
            indicator.setValue(round(value * 10) if value is not None else 0)
        self.indicators["Unicidad"].setAccessibleName("Porcentaje de duplicados excedentes")
        self.indicators["Unicidad"].setToolTip("Proporción de duplicados excedentes")
        empty_columns = (
            sum(n == report.rows for n in report.column_missing.values()) if report.rows else 0
        )
        types = "  ·  ".join(
            f"{name} {count:,}" for name, count in sorted(report.type_counts.items())
        )
        self.summary.setText(
            f"{report.rows:,} filas  ·  {len(report.column_missing):,} columnas  ·  "
            f"{report.cells:,} celdas  ·  {report.parquet_bytes / 1024:,.1f} KiB en Parquet\n"
            f"{report.cells - absent:,} celdas presentes  ·  {report.rows_missing:,} filas con faltantes "
            f"({percent(percentage(report.rows_missing, report.rows))})  ·  "
            f"{report.empty_rows:,} filas vacías  ·  {empty_columns:,} columnas vacías\n"
            f"{report.duplicate_groups:,} grupos duplicados  ·  {report.duplicate_rows:,} filas en grupos"
            f"  ·  {report.duplicate_excess:,} duplicados excedentes "
            f"({percent(percentage(report.duplicate_excess, report.rows))})\n{types}"
        )
        ranked = sorted(report.column_missing.items(), key=lambda entry: (-entry[1], entry[0]))
        limit = 20
        self.bar_title.setText(
            f"Faltantes por columna · primeras {limit} de {len(ranked):,}"
            if len(ranked) > limit
            else "Faltantes por columna"
        )
        self.bars.show_values(
            [
                (name, n, f"{n:,}  ·  {percent(percentage(n, report.rows))}")
                for name, n in ranked[:limit]
            ],
            maximum=report.rows,
        )
        self.status.setText("Análisis del dataset completo")
        self.results.show()


class ProfilePage(QWidget):
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll, layout = scroll_page()
        outer.addWidget(scroll)
        controls = QHBoxLayout()
        controls.addWidget(plain("Columna"))
        self.columns = QComboBox()
        self.columns.setAccessibleName("Columna del perfil")
        self.columns.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        controls.addWidget(self.columns, 1)
        layout.addLayout(controls)
        self.status = plain("", "muted")
        layout.addWidget(self.status)
        card, content = panel()
        self.metrics_card = card
        self.metrics = QGridLayout()
        content.addLayout(self.metrics)
        layout.addWidget(card)

        chart, charts = panel()
        self.chart_card = chart
        self.chart_tabs = QTabWidget()
        self.chart_tabs.tabBar().hide()
        picker_row = QHBoxLayout()
        picker_row.addWidget(plain("Gráfico", "section"))
        self.chart_picker = QComboBox()
        self.chart_picker.setAccessibleName("Gráfico del perfil")
        picker_row.addWidget(self.chart_picker)
        picker_row.addStretch()
        charts.addLayout(picker_row)
        self.chart_picker.currentIndexChanged.connect(self.chart_tabs.setCurrentIndex)
        self.chart_help = plain("", "muted")
        self.chart_help.setWordWrap(True)
        charts.addWidget(self.chart_help)
        self.chart_tabs.currentChanged.connect(self.update_chart_help)
        self.frequency = Bars()
        self.histogram = Bars()
        self.chart_tabs.addTab(self.frequency, "Valores frecuentes")
        self.chart_tabs.addTab(self.histogram, "Histograma")
        charts.addWidget(self.chart_tabs)

        card, box = panel()
        self.aggregate_card = card
        box.addWidget(plain("Funciones de columna", "section"))
        functions = QHBoxLayout()
        self.function = QComboBox()
        self.function.setAccessibleName("Función de columna")
        self.function.addItems(FUNCTIONS)
        self.calculate = QPushButton("Calcular")
        functions.addWidget(self.function)
        functions.addWidget(self.calculate)
        functions.addStretch()
        box.addLayout(functions)
        self.numeric_text = QCheckBox("Interpretar texto como números en SUM, AVG y MEDIAN")
        self.numeric_text.setToolTip(
            "Se informa un error si un valor presente no es un número finito."
        )
        box.addWidget(self.numeric_text)
        self.result = plain("", "data")
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.result)
        self.suggestions = QPushButton("Sugerir reglas desde el perfil…")
        layout.addWidget(self.suggestions, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(card)
        layout.addWidget(chart)
        layout.addStretch()
        self.reset(())

    def reset(self, names):
        self.columns.blockSignals(True)
        self.columns.clear()
        self.columns.addItems(names)
        self.columns.blockSignals(False)
        self.aggregate_card.setVisible(bool(names))
        self.numeric_text.setChecked(False)
        self.pending("Selecciona un dataset." if not names else "Selecciona una columna.")

    def pending(self, status):
        self.status.setText(status)
        self.metrics_card.hide()
        self.chart_card.hide()
        self.suggestions.hide()
        self.result.clear()

    def update_chart_help(self, index):
        self.chart_help.setText(
            "Cada barra cuenta los valores de un intervalo. Buscá dónde se concentran "
            "los datos y si hay intervalos aislados."
            if index == 1
            else "Cada barra cuenta cuántas veces aparece uno de los valores más comunes. "
            "Usalo para revisar categorías dominantes o variantes de escritura."
        )

    def render(self, report: Profile):
        clear(self.metrics)
        for index, (name, value) in enumerate(report.metrics.items()):
            row, group = divmod(index, 2)
            self.metrics.addWidget(plain(name, "muted"), row, group * 2)
            text = percent(value) if name == "Completitud" else display(value)
            output = plain(text, "data")
            output.setWordWrap(True)
            self.metrics.addWidget(output, row, group * 2 + 1)
        self.status.setText(f"{report.kind}  ·  Perfil del dataset completo")
        self.frequency.show_values([(name, n, f"{n:,}") for name, n in report.frequencies])
        self.histogram.show_values([(name, n, f"{n:,}") for name, n in report.histogram])
        self.chart_picker.blockSignals(True)
        self.chart_picker.clear()
        self.chart_picker.addItem("Valores frecuentes")
        if report.histogram:
            self.chart_picker.addItem("Histograma")
        self.chart_picker.setCurrentIndex(1 if report.histogram else 0)
        self.chart_picker.blockSignals(False)
        self.chart_picker.setEnabled(bool(report.histogram))
        self.chart_tabs.setCurrentIndex(self.chart_picker.currentIndex())
        self.update_chart_help(self.chart_picker.currentIndex())
        plot_height = max(
            self.frequency.minimumHeight(),
            self.histogram.minimumHeight() if report.histogram else 0,
        )
        self.chart_tabs.setMinimumHeight(plot_height + 4)
        self.metrics_card.show()
        self.chart_card.show()
        self.suggestions.show()


def checked_list(names, checked: set[str]) -> QListWidget:
    widget = QListWidget()
    for name in names:
        item = QListWidgetItem(name, widget)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if name in checked else Qt.CheckState.Unchecked)
    return widget


def checked_values(widget: QListWidget) -> tuple[str, ...]:
    return tuple(
        widget.item(index).text()
        for index in range(widget.count())
        if widget.item(index).checkState() == Qt.CheckState.Checked
    )


def buttons(dialog: QDialog, accept: str):
    result = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    result.button(QDialogButtonBox.StandardButton.Ok).setText(accept)
    result.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
    result.accepted.connect(dialog.accept)
    result.rejected.connect(dialog.reject)
    return result


class CleaningDialog(QDialog):
    def __init__(self, names, current, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Limpiar faltantes")
        self.resize(470, 360)
        form = QFormLayout(self)
        self.action = QComboBox()
        for label, value in (
            ("Rellenar con un valor", "constant"),
            ("Rellenar con la moda", "mode"),
            ("Rellenar con la media (flotantes)", "mean"),
            ("Rellenar con la mediana (flotantes)", "median"),
            ("Eliminar filas con algún faltante", "delete"),
        ):
            self.action.addItem(label, value)
        form.addRow("Operación", self.action)
        self.column = QComboBox()
        self.column.addItems(names)
        self.column.setCurrentText(current or names[0])
        form.addRow("Columna", self.column)
        self.selected = checked_list(names, set(names))
        form.addRow("Columnas evaluadas", self.selected)
        self.value = QLineEdit()
        form.addRow("Valor de relleno", self.value)
        note = plain("Se guardará un nuevo dataset en el proyecto.", "muted")
        form.addRow(note)
        self.actions = buttons(self, "Revisar cambios")
        form.addRow(self.actions)

        def update():
            action = self.action.currentData()
            form.setRowVisible(self.selected, action == "delete")
            form.setRowVisible(self.column, action != "delete")
            form.setRowVisible(self.value, action == "constant")
            enabled = action != "delete" or bool(checked_values(self.selected))
            self.actions.button(QDialogButtonBox.StandardButton.Ok).setEnabled(enabled)

        self.action.currentIndexChanged.connect(update)
        self.selected.itemChanged.connect(update)
        update()

    def operation(self):
        action = self.action.currentData()
        columns = (
            checked_values(self.selected) if action == "delete" else (self.column.currentText(),)
        )
        return Cleaning(action, columns, self.value.text() if action == "constant" else "")


class RuleRow(QWidget):
    def __init__(self, names, condition, remove, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.column = QComboBox()
        self.column.setAccessibleName("Columna del filtro")
        self.column.addItems(names)
        self.comparison = QComboBox()
        self.comparison.setAccessibleName("Operador del filtro")
        self.comparison.addItems(OPERATORS)
        self.value = QLineEdit()
        self.value.setAccessibleName("Valor del filtro")
        self.value.setPlaceholderText("Valor")
        delete = QPushButton("Quitar")
        delete.clicked.connect(lambda: remove(self))
        self.comparison.currentTextChanged.connect(
            lambda op: self.value.setEnabled(op not in {"Es faltante", "Está presente"})
        )
        self.column.setCurrentText(condition.column)
        self.comparison.setCurrentText(condition.operator)
        self.value.setText(condition.value)
        layout.addWidget(self.column, 1)
        layout.addWidget(self.comparison)
        layout.addWidget(self.value, 1)
        layout.addWidget(delete)

    def condition(self):
        return Condition(
            self.column.currentText(), self.comparison.currentText(), self.value.text()
        )


class FilterDialog(QDialog):
    def __init__(self, names, active: Filter | None, parent=None):
        super().__init__(parent)
        self.names = names
        self.rules = []
        self.setWindowTitle("Filtros y columnas")
        self.resize(670, 510)
        layout = QVBoxLayout(self)
        layout.addWidget(plain("Columnas visibles", "section"))
        self.projection = checked_list(names, set(active.columns if active else names))
        layout.addWidget(self.projection, 1)
        choices = QHBoxLayout()
        for title, state in (
            ("Marcar todas", Qt.CheckState.Checked),
            ("Desmarcar todas", Qt.CheckState.Unchecked),
        ):
            button = QPushButton(title)
            button.clicked.connect(lambda _, selected=state: self.select_all(selected))
            choices.addWidget(button)
        choices.addStretch()
        layout.addLayout(choices)
        matching = QHBoxLayout()
        matching.addWidget(plain("Condiciones", "section"))
        self.match = QComboBox()
        self.match.addItem("Cumplir todas (AND)", True)
        self.match.addItem("Cumplir alguna (OR)", False)
        self.match.setCurrentIndex(0 if not active or active.match_all else 1)
        matching.addWidget(self.match)
        matching.addStretch()
        add = QPushButton("Agregar condición")
        add.clicked.connect(lambda: self.add_rule(Condition(names[0], "=")))
        matching.addWidget(add)
        layout.addLayout(matching)
        layout.addWidget(
            plain("Las comparaciones usan el tipo importado de cada columna.", "muted")
        )
        scroll, self.rules_layout = scroll_page()
        layout.addWidget(scroll, 1)
        for rule in active.conditions if active else ():
            self.add_rule(rule)
        self.rules_layout.addStretch()
        action = buttons(self, "Aplicar filtro")
        apply = action.button(QDialogButtonBox.StandardButton.Ok)
        self.projection.itemChanged.connect(
            lambda: apply.setEnabled(bool(checked_values(self.projection)))
        )
        layout.addWidget(action)

    def select_all(self, state):
        for index in range(self.projection.count()):
            self.projection.item(index).setCheckState(state)

    def add_rule(self, condition):
        row = RuleRow(self.names, condition, self.remove_rule)
        self.rules_layout.insertWidget(len(self.rules), row)
        self.rules.append(row)

    def remove_rule(self, row):
        self.rules.remove(row)
        self.rules_layout.removeWidget(row)
        row.deleteLater()

    def specification(self):
        return Filter(
            checked_values(self.projection),
            tuple(row.condition() for row in self.rules),
            self.match.currentData(),
        )


class CodeDialog(QDialog):
    def __init__(self, code: FilterCode, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Código del filtro")
        self.resize(770, 530)
        layout = QVBoxLayout(self)
        layout.addWidget(
            plain(
                "Entrada por defecto: datos.parquet. Los scripts Python lo buscan junto al script. "
                "Para SQL, ejecutá desde la carpeta de los datos.",
                "muted",
            )
        )
        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()
        languages = QHBoxLayout()
        languages.addWidget(plain("Lenguaje", "section"))
        language = QComboBox()
        language.setAccessibleName("Lenguaje del código")
        languages.addWidget(language)
        languages.addStretch()
        layout.addLayout(languages)
        self.scripts = (
            (code.sql, "SQL · DuckDB", "sql"),
            (code.pandas, "pandas", "py"),
            (code.duckdb, "DuckDB · Python", "py"),
            (code.postgres, "PostgreSQL · Python", "py"),
        )
        for content, name, _ in self.scripts:
            editor = QPlainTextEdit(content)
            editor.setReadOnly(True)
            editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            editor.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
            self.tabs.addTab(editor, name)
            language.addItem(name)
        language.currentIndexChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(language.setCurrentIndex)
        layout.addWidget(self.tabs)
        actions = QHBoxLayout()
        actions.addStretch()
        copy = QPushButton("Copiar")
        copy.clicked.connect(self.copy)
        save = QPushButton("Guardar archivo…")
        save.clicked.connect(self.save)
        close = QPushButton("Cerrar")
        close.clicked.connect(self.accept)
        actions.addWidget(copy)
        actions.addWidget(save)
        actions.addWidget(close)
        layout.addLayout(actions)

    def copy(self):
        QApplication.clipboard().setText(self.scripts[self.tabs.currentIndex()][0])

    def save(self):
        from pathlib import Path

        content, _, suffix = self.scripts[self.tabs.currentIndex()]
        path, _ = QFileDialog.getSaveFileName(
            self, "Guardar código", f"filtro.{suffix}", f"Archivo de código (*.{suffix})"
        )
        if path:
            try:
                Path(path).write_text(content, encoding="utf-8")
            except OSError as error:
                QMessageBox.warning(self, "No se pudo guardar el código", str(error))
