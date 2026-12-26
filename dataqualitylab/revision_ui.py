"""Qt workflows for editing, validating, comparing, and exporting datasets."""

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .editing import (
    ACTIONS,
    TYPES,
    convert_column,
    deduplicate,
    duplicates,
    edit,
    preview_conversion,
)
from .exporting import export_dataset
from .history import compare, parent_id
from .quality import dashboard, percentage
from .quality_ui import buttons, checked_list, checked_values, display, percent, plain
from .rules import COMPARISONS, EXPECTED_TYPES, RULES, Rule, evaluate, save_rule
from .theme import ERROR, VALID, WARNING


def table(headers, rows):
    view = QTableWidget()
    view.setColumnCount(len(headers))
    view.setHorizontalHeaderLabels(headers)
    view.setRowCount(len(rows))
    view.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    view.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    view.setAlternatingRowColors(True)
    view.verticalHeader().setDefaultSectionSize(25)
    for row, record in enumerate(rows):
        for col, value in enumerate(record):
            item = QTableWidgetItem(display(value))
            item.setToolTip(display(value))
            view.setItem(row, col, item)
    view.horizontalHeader().setStretchLastSection(True)
    return view


def notice(parent, title, message, views=(), *, apply=None):
    inline = apply is None and hasattr(parent, "show_preview")
    container = QWidget() if inline else QDialog(parent)
    if not inline:
        container.setWindowTitle(title)
        container.resize(760, 480 if views else 210)
    layout = QVBoxLayout(container)
    summary = plain(message)
    summary.setWordWrap(True)
    summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(summary)
    if views:
        pages = QStackedWidget()
        picker = QComboBox()
        picker.setAccessibleName("Sección de la vista previa")
        for name, headers, rows in views:
            pages.addWidget(table(headers, rows))
            picker.addItem(name)
        if len(views) > 1:
            picker.currentIndexChanged.connect(pages.setCurrentIndex)
            layout.addWidget(picker, alignment=Qt.AlignmentFlag.AlignLeft)
        else:
            layout.addWidget(plain(views[0][0], "section"))
        layout.addWidget(pages, 1)
    if inline:
        parent.show_preview(title, container)
        return False
    if apply:
        layout.addWidget(buttons(container, apply))
    else:
        close = QPushButton("Cerrar")
        close.clicked.connect(container.accept)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
    return bool(container.exec())


def confirm(parent, title, message):
    return (
        QMessageBox.question(
            parent,
            title,
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        == QMessageBox.StandardButton.Yes
    )


def export_destination(parent, stem):
    formats = {"Excel (*.xlsx)": ".xlsx", "CSV (*.csv)": ".csv", "Parquet (*.parquet)": ".parquet"}
    target, fmt = QFileDialog.getSaveFileName(parent, "Exportar datos", stem, ";;".join(formats))
    if not target:
        return None
    destination = Path(target)
    if not destination.suffix:
        destination = destination.with_suffix(formats.get(fmt, ".xlsx"))
        if destination.exists() and not confirm(
            parent, "Reemplazar archivo", f"¿Reemplazar «{destination.name}»?"
        ):
            return None
    return destination


class RevisionControls:
    def __init__(self, window, toolbar):
        self.window = window
        self.controls = []
        self.edit_actions = []
        self.export_button = self.button(toolbar, "Exportar…", self.export)
        self.edit_button, menu = self.menu(toolbar, "Editar datos")
        for label, callback, filtered in (
            ("Editar celda…", self.edit_cell, False),
            ("Agregar fila vacía", self.add_row, False),
            ("Eliminar fila seleccionada…", self.delete_row, False),
            ("Agregar columna…", self.add_column, True),
            ("Renombrar columna…", self.rename_column, True),
            ("Eliminar columna…", self.delete_column, True),
            ("Convertir tipo…", self.convert, True),
        ):
            self.edit_actions.append((menu.addAction(label, callback), filtered))
        self.dupes_button = self.button(toolbar, "Duplicados…", self.duplicates)
        self.rules_button = self.button(toolbar, "Reglas…", self.rules)
        _, history = self.menu(toolbar, "Historial")
        self.undo_action = history.addAction("Deshacer", self.undo)
        self.undo_action.setShortcut("Ctrl+Z")
        window.addAction(self.undo_action)
        self.redo_action = history.addAction("Rehacer…", self.redo)
        self.redo_action.setShortcut("Ctrl+Y")
        window.addAction(self.redo_action)
        self.history_action = history.addAction("Ver versiones…", self.versions)
        self.compare_action = history.addAction("Comparar antes y después…", self.compare)
        window.table.doubleClicked.connect(self.edit_cell)

    def button(self, toolbar, text, callback):
        widget = QPushButton(text)
        widget.clicked.connect(callback)
        self.controls.append(widget)
        toolbar.addWidget(widget)
        return widget

    def menu(self, toolbar, text):
        widget = QToolButton()
        widget.setText(text)
        widget.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(widget)
        widget.setMenu(menu)
        toolbar.addWidget(widget)
        self.controls.append(widget)
        return widget, menu

    def sync(self, loaded):
        window = self.window
        for item in self.controls:
            item.setEnabled(loaded)
        for action, permits_filter in self.edit_actions:
            action.setEnabled(loaded and (permits_filter or window.active_filter is None))
        dataset = window.dataset
        history = window.history
        self.undo_action.setEnabled(loaded and parent_id(dataset) in history.versions)
        self.redo_action.setEnabled(loaded and bool(history.children(dataset["id"])))
        self.history_action.setEnabled(loaded)
        self.compare_action.setEnabled(loaded and len(history.related(dataset["id"])) > 1)

    def start(self, operation, success, status):
        self.window.start_job(
            operation,
            success,
            lambda error: self.window.show_error("No se pudo completar la operación", error),
            status,
        )

    def selected(self):
        window = self.window
        index = window.table.currentIndex()
        if window.job is not None or window.dataset is None or window.active_filter is not None:
            return None
        if not index.isValid():
            window.show_error(
                "Selecciona una celda", "Elige una celda de la fila que quieres editar."
            )
            return None
        return index

    def change(self, action, offset=None, **values):
        window = self.window
        dataset = window.dataset
        offset = window.offset if offset is None else offset
        self.start(
            lambda: edit(window.catalog, dataset, action, **values),
            lambda version: window.refresh_datasets(version, offset=offset),
            "Guardando versión…",
        )

    def edit_cell(self):
        window = self.window
        index = self.selected()
        if index is None:
            return
        column = window.model.schema[index.column()][0]
        row = window.offset + index.row()
        value = window.model.rows[index.row()][index.column()]
        dialog = QDialog(window)
        dialog.setWindowTitle("Editar celda")
        form = QFormLayout(dialog)
        form.addRow(plain(f"Fila {row + 1:,}  ·  {column}", "section"))
        field = QPlainTextEdit("" if value is None else str(value))
        field.setMaximumHeight(85)
        null = QCheckBox("Guardar como nulo")
        null.setChecked(value is None)
        field.setEnabled(value is not None)
        null.toggled.connect(lambda checked: field.setEnabled(not checked))
        form.addRow("Valor", field)
        form.addRow(null)
        form.addRow(buttons(dialog, "Guardar cambio"))
        if dialog.exec():
            self.change(
                "edit_cell",
                column=column,
                row=row,
                value=None if null.isChecked() else field.toPlainText(),
            )

    def add_row(self):
        window = self.window
        index = window.dataset["rows"]
        self.change("add_row", offset=(index // window.page_size) * window.page_size)

    def delete_row(self):
        index = self.selected()
        if index is not None:
            row = self.window.offset + index.row()
            if confirm(
                self.window, "Eliminar fila", f"¿Eliminar la fila {row + 1:,} en una nueva versión?"
            ):
                self.change("delete_row", row=row)

    def pick_column(self, title):
        names = list(self.window.schema())
        selected = self.window.table.currentIndex()
        name = self.window.model.schema[selected.column()][0] if selected.isValid() else names[0]
        column, accepted = QInputDialog.getItem(
            self.window, title, "Columna", names, names.index(name), False
        )
        return column if accepted else None

    def add_column(self):
        dialog = QDialog(self.window)
        dialog.setWindowTitle("Agregar columna vacía")
        form = QFormLayout(dialog)
        name = QLineEdit()
        target = QComboBox()
        target.addItems(TYPES)
        form.addRow("Nombre", name)
        form.addRow("Tipo", target)
        form.addRow(buttons(dialog, "Agregar columna"))
        if dialog.exec():
            self.change("add_column", column=name.text().strip(), target=target.currentText())

    def rename_column(self):
        column = self.pick_column("Renombrar columna")
        if column is not None:
            target, ok = QInputDialog.getText(
                self.window, "Renombrar columna", "Nuevo nombre", text=column
            )
            if ok:
                self.change("rename_column", column=column, target=target.strip())

    def delete_column(self):
        column = self.pick_column("Eliminar columna")
        if column is not None and confirm(
            self.window, "Eliminar columna", f"¿Eliminar «{column}» en una nueva versión?"
        ):
            self.change("delete_column", column=column)

    def convert(self):
        window = self.window
        column = self.pick_column("Convertir tipo")
        if column is None:
            return
        target, ok = QInputDialog.getItem(
            window, "Convertir tipo", "Tipo de destino", list(TYPES), editable=False
        )
        if not ok:
            return
        dataset, path = window.dataset, window.dataset_path()

        def reviewed(report):
            views = [("Conversiones de ejemplo", ("Antes", "Después"), report.examples)]
            if report.invalid:
                views.append(("Incompatibles", ("Valor",), [(v,) for v in report.invalid_examples]))
            message = (
                f"{report.valid:,} compatibles  ·  {report.missing:,} faltantes  ·  "
                f"{report.invalid:,} incompatibles"
            )
            if report.invalid:
                message += "\nCorrige los valores incompatibles para guardar esta conversión."
            if target == "Número decimal (flotante)":
                message += "\nEl tipo flotante representa decimales con precisión binaria."
            if (
                notice(
                    window,
                    "Vista previa de conversión",
                    message,
                    views,
                    apply=None if report.invalid else "Aplicar conversión",
                )
                and not report.invalid
            ):
                self.start(
                    lambda: convert_column(window.catalog, dataset, column, target),
                    window.refresh_datasets,
                    "Convirtiendo columna…",
                )

        self.start(
            lambda: preview_conversion(path, column, target), reviewed, "Validando conversión…"
        )

    def duplicates(self):
        window = self.window
        dialog = QDialog(window)
        dialog.setWindowTitle("Duplicados")
        dialog.resize(460, 380)
        form = QFormLayout(dialog)
        names = tuple(window.schema())
        columns = checked_list(names, set(names))
        form.addRow("Columnas clave", columns)
        keep = QComboBox()
        keep.addItem("Conservar primera fila", "first")
        keep.addItem("Conservar última fila", "last")
        keep.addItem("Eliminar todas las filas del grupo", "none")
        form.addRow("Tratamiento", keep)
        form.addRow(buttons(dialog, "Revisar duplicados"))
        if not dialog.exec():
            return
        selected, method = checked_values(columns), keep.currentData()
        dataset, path = window.dataset, window.dataset_path()

        def reviewed(report):
            removed = report.members if method == "none" else report.excess
            message = (
                f"{report.groups:,} grupos duplicados  ·  {report.members:,} filas en grupos\n"
                f"Filas que se eliminarían con este tratamiento: {removed:,}."
            )
            views = (("Hasta 30 grupos", (*selected, "Filas en grupo"), report.sample),)
            if (
                notice(
                    window,
                    "Vista previa de duplicados",
                    message,
                    views,
                    apply="Guardar nueva versión" if removed else None,
                )
                and removed
            ):
                self.start(
                    lambda: deduplicate(window.catalog, dataset, selected, method),
                    window.refresh_datasets,
                    "Tratando duplicados…",
                )

        self.start(lambda: duplicates(path, selected), reviewed, "Buscando duplicados…")

    def undo(self):
        window = self.window
        if self.undo_action.isEnabled():
            window.select_version(parent_id(window.dataset))

    def redo(self):
        window = self.window
        if not self.redo_action.isEnabled():
            return
        versions = window.history.children(window.dataset["id"])
        target = (
            versions[0] if len(versions) == 1 else self.pick_version("Rehacer una rama", versions)
        )
        if target:
            window.select_version(target["id"])

    def pick_version(self, title, versions, preferred=None):
        labels = [
            f"{v['name']}  ·  {v['imported'][:19].replace('T', ' ')}  ·  {v['id'][:8]}"
            for v in versions
        ]
        initial = next((i for i, item in enumerate(versions) if item["id"] == preferred), 0)
        selected, accepted = QInputDialog.getItem(
            self.window, title, "Versión", labels, initial, False
        )
        return versions[labels.index(selected)] if accepted else None

    def versions(self):
        window = self.window
        items = window.history.related(window.dataset["id"])
        dialog = QDialog(window)
        dialog.setWindowTitle("Historial de versiones")
        dialog.resize(820, 460)
        layout = QVBoxLayout(dialog)
        data = []
        for version in items:
            options = json.loads(version["options"])
            operation = options.get("operation", {})
            action = operation.get("action")
            description = ACTIONS.get(action, "Limpieza" if operation else "Importación")
            data.append(
                (
                    "Activa" if version["id"] == window.dataset["id"] else "",
                    description,
                    version["imported"][:19].replace("T", " "),
                    options.get("affected_rows"),
                    (parent_id(version) or "")[:8],
                    version["id"][:8],
                    json.dumps(operation, ensure_ascii=False) if operation else "",
                )
            )
        view = table(
            (
                "Estado",
                "Operación",
                "Fecha UTC",
                "Filas afectadas",
                "Padre",
                "Versión",
                "Parámetros",
            ),
            data,
        )
        view.selectRow(
            next(i for i, item in enumerate(items) if item["id"] == window.dataset["id"])
        )
        layout.addWidget(view)
        layout.addWidget(buttons(dialog, "Abrir versión"))
        view.doubleClicked.connect(dialog.accept)
        if dialog.exec() and view.currentRow() >= 0:
            window.select_version(items[view.currentRow()]["id"])

    def compare(self):
        window = self.window
        after = window.dataset
        items = [v for v in window.history.related(after["id"]) if v["id"] != after["id"]]
        before = self.pick_version("Elegir versión para comparar", items, parent_id(after))
        if before is None:
            return

        def compute():
            return compare(
                window.catalog.parquet(before["id"]),
                window.catalog.parquet(after["id"]),
                dict(json.loads(before["schema"])),
                dict(json.loads(after["schema"])),
            )

        def reviewed(report):
            old, new = report.before, report.after
            schema = list(dict.fromkeys([*report.schema_before, *report.schema_after]))
            summary = (
                ("Filas", old.rows, new.rows, new.rows - old.rows),
                (
                    "Columnas",
                    len(report.schema_before),
                    len(report.schema_after),
                    len(report.schema_after) - len(report.schema_before),
                ),
                (
                    "Faltantes",
                    old.missing_cells,
                    new.missing_cells,
                    new.missing_cells - old.missing_cells,
                ),
                (
                    "Duplicados excedentes",
                    old.duplicate_excess,
                    new.duplicate_excess,
                    new.duplicate_excess - old.duplicate_excess,
                ),
                ("Completitud", percent(old.completeness), percent(new.completeness), ""),
                ("Unicidad", percent(old.uniqueness), percent(new.uniqueness), ""),
                ("Índice de calidad", percent(old.score), percent(new.score), ""),
            )
            message = f"{before['name']}\n→ {after['name']}"
            if report.removed is None:
                message += (
                    "\nEl esquema cambió. Se muestran métricas y muestras de ambas versiones."
                )
                left, right = "Muestra anterior", "Muestra posterior"
            else:
                message += (
                    f"\n{report.removed:,} filas retiradas y {report.added:,} incorporadas "
                    "por coincidencia de fila completa. Una edición puede aparecer en ambas."
                )
                left, right = "Retiradas (hasta 25)", "Incorporadas (hasta 25)"
            notice(
                window,
                "Comparación antes y después",
                message,
                (
                    ("Métricas", ("Indicador", "Antes", "Después", "Diferencia"), summary),
                    (
                        "Esquema",
                        ("Columna", "Tipo anterior", "Tipo posterior"),
                        [
                            (name, report.schema_before.get(name), report.schema_after.get(name))
                            for name in schema
                        ],
                    ),
                    (left, tuple(report.schema_before), report.before_examples),
                    (right, tuple(report.schema_after), report.after_examples),
                ),
            )

        self.start(compute, reviewed, "Comparando versiones…")

    def export(self):
        window = self.window
        spec = None
        if window.active_filter is not None:
            selected, ok = QInputDialog.getItem(
                window,
                "Alcance de exportación",
                "Datos",
                ["Vista filtrada", "Dataset completo"],
                editable=False,
            )
            if not ok:
                return
            if selected == "Vista filtrada":
                spec = window.active_filter
        source = Path(window.dataset["source"])
        destination = export_destination(window, f"{source.stem}_resultado")
        if destination is None:
            return
        dataset_id = window.dataset["id"]
        self.start(
            lambda: export_dataset(window.catalog, dataset_id, destination, spec),
            lambda count: QMessageBox.information(
                window, "Exportación terminada", f"{count:,} filas guardadas en\n{destination}"
            ),
            "Exportando dataset…",
        )

    def rules(self, results=None):
        window = self.window
        # QPushButton may pass its checked state to this optional argument.
        results = results or []
        dataset = window.dataset
        root = window.history.lineage(dataset["id"])[-1]["id"]
        definitions = [dict(row) for row in window.catalog.quality_rules(root)]
        by_id = {result.rule_id: result for result in results}
        dialog = QDialog(window)
        dialog.setWindowTitle("Reglas de calidad")
        dialog.resize(1050, 500)
        layout = QVBoxLayout(dialog)
        checked = sum(result.evaluated for result in results)
        failed = sum(result.failed for result in results)
        if results:
            window.dashboard_page.set_validity(percentage(checked - failed, checked))
        layout.addWidget(
            plain(
                f"{len(definitions):,} reglas  ·  {checked:,} evaluaciones  ·  {failed:,} incumplimientos  ·  "
                f"Cumplimiento {percent(percentage(checked - failed, checked))}",
                "section",
            )
        )
        rows = []
        for definition in definitions:
            rule = Rule(**json.loads(definition["definition"]))
            result = by_id.get(definition["id"])
            rows.append(
                (
                    definition["name"],
                    rule.column,
                    rule.severity,
                    result.status if result else "Pendiente",
                    result.evaluated if result else None,
                    result.failed if result else None,
                )
            )
        view = table(
            ("Regla", "Columna", "Severidad", "Estado", "Evaluaciones", "Incumplimientos"), rows
        )
        control = QHBoxLayout()
        state = QComboBox()
        state.setAccessibleName("Estado de la regla")
        state.addItems(("Todos", "Con errores", "Con advertencias"))
        control.addWidget(state)
        control.addStretch()
        inspection_toggle = QPushButton("Ver ejemplos")
        inspection_toggle.setCheckable(True)
        inspection_toggle.setEnabled(bool(results))
        control.addWidget(inspection_toggle)
        layout.addLayout(control)
        work = QHBoxLayout()
        work.addWidget(view, 1)
        inspection = QFrame(objectName="inspector")
        inspection.setMinimumWidth(220)
        details = QVBoxLayout(inspection)
        details.addWidget(plain("Inspector de regla", "section"))
        description = plain("", "data")
        description.setWordWrap(True)
        details.addWidget(description)
        samples = table(("Fila", "Valor"), ())
        details.addWidget(samples, 1)
        work.addWidget(inspection)
        layout.addLayout(work, 1)
        inspection.hide()

        def toggle_examples(shown):
            inspection.setVisible(shown)
            inspection_toggle.setText("Ocultar ejemplos" if shown else "Ver ejemplos")

        inspection_toggle.toggled.connect(toggle_examples)

        def inspect():
            row = view.currentRow()
            result = by_id.get(definitions[row]["id"]) if row >= 0 else None
            description.setText(
                f"{result.status} · {result.failed:,} de {result.evaluated:,} evaluaciones"
                if result
                else "Selecciona una regla evaluada."
            )
            records = result.samples if result else ()
            samples.setRowCount(len(records))
            for index, (number, value) in enumerate(records):
                for column, cell in enumerate((number, value)):
                    item = QTableWidgetItem(display(cell))
                    item.setToolTip(display(cell))
                    samples.setItem(index, column, item)

        def visible_rules(choice):
            first = -1
            for index, (_, _, severity, _, _, failures) in enumerate(rows):
                tone = WARNING if severity == "Advertencia" else ERROR
                hidden = bool(
                    choice and (not failures or tone != (ERROR if choice == 1 else WARNING))
                )
                view.setRowHidden(index, hidden)
                if not hidden and first < 0:
                    first = index
            if first < 0:
                view.setCurrentCell(-1, -1)
            else:
                view.selectRow(first)
            inspect()

        for index, (_, _, severity, _, evaluated, failures) in enumerate(rows):
            if evaluated is not None:
                color = WARNING if severity == "Advertencia" else ERROR
                view.item(index, 3).setForeground(QColor(color if failures else VALID))
        view.itemSelectionChanged.connect(inspect)
        state.currentIndexChanged.connect(visible_rules)
        visible_rules(0)
        actions = QHBoxLayout()
        for label, code, enabled in (
            ("Agregar regla…", 2, True),
            ("Editar regla…", 6, bool(rows)),
            ("Ejecutar reglas", 3, bool(rows)),
            ("Eliminar regla…", 5, bool(rows)),
            ("Cerrar", 0, True),
        ):
            button = QPushButton(label)
            button.setEnabled(enabled)
            button.clicked.connect(lambda _, action=code: dialog.done(action))
            actions.addWidget(button)
        layout.addLayout(actions)
        action = dialog.exec()
        if action == 2:
            self.add_rule(root)
        elif action == 3:
            path = window.dataset_path()
            reference_ids = {Rule(**json.loads(row["definition"])).reference for row in definitions}
            references = {
                key: window.catalog.parquet(key)
                for key in reference_ids
                if key in window.history.versions
            }
            self.start(
                lambda: evaluate(path, definitions, references), self.rules, "Evaluando reglas…"
            )
        elif action in {5, 6} and view.currentRow() >= 0:
            definition = definitions[view.currentRow()]
            if action == 6:
                self.add_rule(root, definition)
            elif confirm(
                window, "Eliminar regla", f"¿Eliminar «{definition['name']}» del proyecto?"
            ):
                window.catalog.delete_rule(root, definition["id"])
                window.dashboard_page.set_validity(None)
                self.rules()

    def provenance(self):
        window = self.window
        selected = window.dataset["id"]
        versions = window.history.versions
        levels, edges = window.history.provenance(selected)

        def measure():
            return {
                key: dashboard(window.catalog.parquet(key))
                for key in levels
                if key in versions and window.catalog.parquet(key).is_file()
            }

        def present(reports):
            def draw(axes):
                positions = {}
                depth = max(levels.values())
                for level in range(depth + 1):
                    items = [key for key, value in levels.items() if value == level]
                    for index, key in enumerate(items):
                        positions[key] = (depth - level, (index + 1) / (len(items) + 1))
                for source, target in edges:
                    axes.annotate(
                        "",
                        xy=positions[target],
                        xytext=positions[source],
                        arrowprops={
                            "arrowstyle": "->",
                            "color": "#697789",
                            "shrinkA": 35,
                            "shrinkB": 35,
                        },
                    )
                for key, (x, y) in positions.items():
                    version = versions.get(key)
                    report = reports.get(key)
                    options = json.loads(version["options"]) if version else {}
                    action = (options.get("operation") or {}).get("action", "origen")
                    name = version["name"] if version else "Versión ausente"
                    summary = (
                        f"DQ {percent(report.score)} · {report.missing_cells:,} faltantes"
                        if report
                        else "Sin métricas"
                    )
                    axes.text(
                        x,
                        y,
                        f"{name[:28]}\n{action} · {key[:8]}\n{summary}",
                        ha="center",
                        va="center",
                        fontsize=8,
                        bbox={
                            "boxstyle": "round,pad=.45",
                            "facecolor": "#e1eaff" if key == selected else "#f2f4f7",
                            "edgecolor": ERROR if report and report.missing_cells else "#697789",
                        },
                    )
                axes.set(xlim=(-0.5, depth + 0.5), ylim=(0, 1))
                axes.set_axis_off()

            window.analysis_dialog(
                "Grafo de origen",
                "Las flechas van de los insumos registrados al resultado. El borde rojo indica "
                "faltantes. Compará las métricas entre pasos para encontrar dónde aparecen.",
                draw,
            )

        self.start(measure, present, "Leyendo el origen de los datasets…")

    def add_rule(self, root, definition=None, suggestion=None):
        window = self.window
        dialog = QDialog(window)
        dialog.setWindowTitle("Editar regla de calidad" if definition else "Crear regla de calidad")
        dialog.resize(525, 330)
        form = QFormLayout(dialog)
        name = QLineEdit()
        column = QComboBox()
        column.addItems(window.schema())
        if definition:
            original = Rule(**json.loads(definition["definition"]))
            name.setText(definition["name"])
            if column.findText(original.column) < 0:
                column.addItem(original.column)
            column.setCurrentText(original.column)
        kind = QComboBox()
        for label, value in RULES.items():
            kind.addItem(label, value)
        severity = QComboBox()
        severity.addItems(["Error", "Advertencia"])
        parameter = QPlainTextEdit()
        parameter.setMaximumHeight(76)
        maximum = QLineEdit()
        expected = QComboBox()
        expected.addItems(EXPECTED_TYPES)
        reference = QComboBox()
        for key, dataset in window.history.versions.items():
            reference.addItem(f"{dataset['name']} · {key[:8]}", key)
        target = QComboBox()
        operator = QComboBox()
        operator.addItems(COMPARISONS)
        if suggestion:
            name.setText(suggestion[0])
            original = suggestion[1]
            column.setCurrentText(original.column)
        if definition or suggestion:
            kind.setCurrentIndex(kind.findData(original.kind))
            severity.setCurrentText(original.severity)
            if original.kind == "type":
                expected.setCurrentText(original.parameter)
            else:
                parameter.setPlainText(original.parameter)
            maximum.setText(original.maximum)
            reference.setCurrentIndex(reference.findData(original.reference))
            operator.setCurrentText(original.maximum)
        form.addRow("Nombre", name)
        form.addRow("Columna", column)
        form.addRow("Validación", kind)
        form.addRow("Patrón, lista o mínimo", parameter)
        form.addRow("Máximo", maximum)
        form.addRow("Tipo esperado", expected)
        form.addRow("Dataset de referencia", reference)
        form.addRow("Columna a comparar", target)
        form.addRow("Operador", operator)
        form.addRow("Severidad", severity)
        form.addRow(buttons(dialog, "Guardar regla"))

        def update(*_):
            action = kind.currentData()
            form.setRowVisible(
                parameter, action in {"range", "allowed", "regex", "sql", "freshness"}
            )
            form.setRowVisible(maximum, action == "range")
            form.setRowVisible(expected, action == "type")
            form.setRowVisible(reference, action == "foreign_key")
            form.setRowVisible(target, action in {"compare", "foreign_key"})
            form.setRowVisible(operator, action == "compare")
            selected = target.currentText()
            target.clear()
            if action == "compare":
                target.addItems(window.schema())
            elif action == "foreign_key" and reference.currentData() in window.history.versions:
                target.addItems(
                    dict(json.loads(window.history.versions[reference.currentData()]["schema"]))
                )
            target.setCurrentText(selected)
            form.labelForField(parameter).setText(
                {
                    "freshness": "Antigüedad máxima (días)",
                    "sql": "Condición verdadera",
                }.get(action, "Patrón, lista o mínimo")
            )
            parameter.setPlaceholderText(
                {
                    "range": "Límite mínimo",
                    "allowed": "Un valor permitido por línea",
                    "regex": "Ejemplo [A-Z]{2}[0-9]+",
                    "sql": 'Ejemplo "importe" >= 0 AND "cantidad" > 0',
                    "freshness": "Ejemplo 7. Las fechas futuras también incumplen.",
                }.get(action, "")
            )

        kind.currentIndexChanged.connect(update)
        reference.currentIndexChanged.connect(update)
        update()
        if definition and original.kind in {"compare", "foreign_key"}:
            target.setCurrentText(original.parameter)
        if dialog.exec():
            action = kind.currentData()
            value = {
                "type": expected.currentText(),
                "compare": target.currentText(),
                "foreign_key": target.currentText(),
            }.get(action, parameter.toPlainText())
            rule = Rule(
                column.currentText(),
                action,
                value,
                operator.currentText() if action == "compare" else maximum.text(),
                severity.currentText(),
                (reference.currentData() or "") if action == "foreign_key" else "",
            )
            dataset_id, title = window.dataset["id"], name.text()

            def saved(_result):
                window.dashboard_page.set_validity(None)
                self.rules()

            self.start(
                lambda: save_rule(
                    window.catalog,
                    root,
                    dataset_id,
                    title,
                    rule,
                    definition["id"] if definition else None,
                ),
                saved,
                "Guardando regla…",
            )
