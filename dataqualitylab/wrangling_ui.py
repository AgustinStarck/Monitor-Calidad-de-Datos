"""Visual builders for joins, concatenation, aggregation, and reshaping."""

import json

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .quality_ui import buttons, checked_list, checked_values, plain
from .revision_ui import notice
from .wrangling import (
    CONCAT_KINDS,
    FUNCTIONS,
    JOIN_KINDS,
    Aggregate,
    Concat,
    Group,
    Join,
    Pivot,
    Unpivot,
    apply_operation,
    preview,
)


class Fields(QWidget):
    def __init__(self, title, make_row, parent=None):
        super().__init__(parent)
        self.rows = []
        self.make_row = make_row
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        add = QPushButton(title)
        add.clicked.connect(self.add)
        layout.addWidget(add)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(125)
        container = QWidget()
        self.items = QVBoxLayout(container)
        self.items.setContentsMargins(2, 2, 2, 2)
        self.items.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll)
        self.add()

    def add(self):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        values = self.make_row(layout)
        remove = QPushButton("Quitar")
        remove.clicked.connect(lambda: self.remove(row))
        layout.addWidget(remove)
        self.items.insertWidget(len(self.rows), row)
        self.rows.append((row, values))

    def remove(self, target):
        self.rows = [entry for entry in self.rows if entry[0] is not target]
        self.items.removeWidget(target)
        target.deleteLater()


class WrangleDialog(QDialog):
    def __init__(self, action, dataset, versions, parent=None):
        super().__init__(parent)
        self.action = action
        self.names = list(dict(json.loads(dataset["schema"])))
        self.setWindowTitle(
            {
                "join": "Cruzar datasets",
                "concat": "Concatenar datasets",
                "group": "Agrupar y agregar",
                "pivot": "Pivot",
                "unpivot": "Unpivot",
            }[action]
        )
        self.resize(620, 420)
        self.form = QFormLayout(self)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setHorizontalSpacing(12)
        self.form.setVerticalSpacing(8)
        self.form.addRow(plain(dataset["name"], "section"))
        self.title = QLineEdit()
        self.title.setPlaceholderText("Automático")
        self.right = None
        if action in {"join", "concat"}:
            self.integration(versions, dataset)
        elif action == "group":
            self.keys = checked_list(self.names, set())
            self.keys.setMaximumHeight(150)
            self.form.addRow("Agrupar por (opcional)", self.keys)
            self.measures = Fields("Agregar medida", self.measure)
            self.form.addRow(self.measures)
        elif action == "pivot":
            self.keys = checked_list(self.names, set())
            self.keys.setMaximumHeight(150)
            self.form.addRow("Índice de filas (opcional)", self.keys)
            self.category = self.combo(self.names)
            self.value_column = self.combo(self.names)
            self.value_column.setCurrentIndex(min(1, len(self.names) - 1))
            self.function = self.combo(FUNCTIONS)
            self.function.currentTextChanged.connect(
                lambda function: self.value_column.setEnabled(function != "COUNT ROWS")
            )
            self.form.addRow("Categoría para columnas", self.category)
            self.form.addRow("Columna de valores", self.value_column)
            self.form.addRow("Agregación", self.function)
        else:
            self.keys = checked_list(self.names, set())
            self.form.addRow("Columnas a pasar a filas", self.keys)
            self.variable = QLineEdit("variable")
            self.value = QLineEdit("valor")
            self.form.addRow("Nombre de categoría", self.variable)
            self.form.addRow("Nombre de valor", self.value)
        self.form.addRow("Nombre de resultado", self.title)
        self.form.addRow(buttons(self, "Vista previa"))

    @staticmethod
    def combo(values):
        widget = QComboBox()
        widget.addItems(values)
        return widget

    def integration(self, versions, dataset):
        self.right = QComboBox()
        ordered = sorted(versions.values(), key=lambda version: version["id"] == dataset["id"])
        for version in ordered:
            title = version["name"]
            if version["id"] == dataset["id"]:
                title += " (dataset activo)"
            self.right.addItem(f"{title} · {version['id'][:8]}", version)
        self.form.addRow("Dataset derecho", self.right)
        self.mode = QComboBox()
        modes = JOIN_KINDS if self.action == "join" else CONCAT_KINDS
        for kind, title in modes.items():
            self.mode.addItem(title, kind)
        self.form.addRow("Tipo", self.mode)
        self.suffix = QLineEdit("_der")
        self.form.addRow("Sufijo de nombres repetidos", self.suffix)
        if self.action == "join":
            self.pairs = Fields("Agregar par de claves", self.key_pair)
            self.form.addRow(self.pairs)
            self.right.currentIndexChanged.connect(self.refresh_keys)
            self.mode.currentIndexChanged.connect(
                lambda: self.form.setRowVisible(self.pairs, self.mode.currentData() != "cross")
            )
        else:
            self.form.setRowVisible(self.suffix, False)
            self.mode.currentIndexChanged.connect(
                lambda: self.form.setRowVisible(
                    self.suffix, self.mode.currentData() == "horizontal"
                )
            )

    def right_columns(self):
        return list(dict(json.loads(self.right.currentData()["schema"])))

    def key_pair(self, layout):
        left = self.combo(self.names)
        right = self.combo(self.right_columns())
        right.setCurrentText(left.currentText())
        left.setAccessibleName("Clave izquierda")
        right.setAccessibleName("Clave derecha")
        layout.addWidget(left, 1)
        layout.addWidget(plain("="))
        layout.addWidget(right, 1)
        return left, right

    def refresh_keys(self):
        names = self.right_columns()
        for _, (left, right) in self.pairs.rows:
            selected = right.currentText()
            right.clear()
            right.addItems(names)
            if selected in names:
                right.setCurrentText(selected)
            elif left.currentText() in names:
                right.setCurrentText(left.currentText())

    def measure(self, layout):
        function = self.combo(FUNCTIONS)
        column = self.combo(self.names)
        name = QLineEdit()
        function.setAccessibleName("Función de agregación")
        column.setAccessibleName("Columna de agregación")
        name.setPlaceholderText("Nombre opcional")
        function.currentTextChanged.connect(lambda value: column.setEnabled(value != "COUNT ROWS"))
        for field in (function, column, name):
            layout.addWidget(field, 1)
        return function, column, name

    def operation(self):
        match self.action:
            case "join":
                mode = self.mode.currentData()
                pairs = [
                    (left.currentText(), right.currentText())
                    for _, (left, right) in self.pairs.rows
                ]
                if mode == "cross":
                    pairs = []
                left = tuple(a for a, _ in pairs)
                right = tuple(b for _, b in pairs)
                return Join(mode, left, right, self.suffix.text())
            case "concat":
                return Concat(self.mode.currentData(), self.suffix.text())
            case "group":
                specs = []
                for _, (function, column, alias) in self.measures.rows:
                    op = function.currentText()
                    specs.append(
                        Aggregate(
                            op, column.currentText() if op != "COUNT ROWS" else "", alias.text()
                        )
                    )
                return Group(checked_values(self.keys), tuple(specs))
            case "pivot":
                return Pivot(
                    checked_values(self.keys),
                    self.category.currentText(),
                    self.value_column.currentText(),
                    self.function.currentText(),
                )
            case _:
                return Unpivot(
                    checked_values(self.keys),
                    self.variable.text().strip(),
                    self.value.text().strip(),
                )


class WrangleControls:
    def __init__(self, window, toolbar):
        self.window = window
        self.button = QToolButton()
        self.button.setText("Integrar")
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.button)
        for title, action in (
            ("Join entre datasets…", "join"),
            ("Concatenar datasets…", "concat"),
            ("Agrupar y agregar…", "group"),
            ("Pivot…", "pivot"),
            ("Unpivot…", "unpivot"),
        ):
            menu.addAction(title, lambda _checked=False, selected=action: self.configure(selected))
        self.button.setMenu(menu)
        toolbar.addWidget(self.button)

    def configure(self, action):
        window = self.window
        dataset = window.dataset
        dialog = WrangleDialog(action, dataset, window.history.versions, window)
        if not dialog.exec():
            return
        selected = dialog.right.currentData()["id"] if dialog.right is not None else None
        operation = dialog.operation()
        name = dialog.title.text()
        error = lambda message: window.show_error("No se pudo transformar el dataset", message)

        def review(report):
            message = f"{report.rows:,} filas resultantes  ·  {len(report.columns):,} columnas"
            if report.join:
                join = report.join
                message += (
                    f"\nCardinalidad {join.cardinality}\n"
                    f"Izquierda: {join.left_matched:,} filas coinciden, {join.left_unmatched:,} sin "
                    f"coincidencia y {join.left_duplicate_keys:,} claves repetidas.\n"
                    f"Derecha: {join.right_matched:,} filas coinciden, {join.right_unmatched:,} sin "
                    f"coincidencia y {join.right_duplicate_keys:,} claves repetidas."
                )
            if report.rows > 500_000:
                message += (
                    "\nEl resultado supera 500.000 filas. Revisa el volumen antes de guardar."
                )
            views = [("Esquema", ("Columna", "Tipo"), report.columns)]
            if report.sample:
                views.insert(
                    0, ("Hasta 25 filas", tuple(col for col, _ in report.columns), report.sample)
                )
            if notice(window, "Vista previa de integración", message, views, apply="Crear dataset"):
                window.start_job(
                    lambda: apply_operation(
                        window.catalog, dataset, operation, report, selected, name
                    ),
                    window.refresh_datasets,
                    error,
                    "Guardando resultado…",
                )

        window.start_job(
            lambda: preview(window.catalog, dataset["id"], operation, selected),
            review,
            error,
            "Preparando vista previa…",
        )
