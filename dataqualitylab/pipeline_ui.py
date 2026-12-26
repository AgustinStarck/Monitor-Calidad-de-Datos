"""Pipeline editor, run history and background monitoring."""

import json
from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import QThreadPool, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .automation import Automation
from .engine import DELIMITED, ImportOptions, guess_delimited, import_dataset
from .filters import OPERATORS
from .pipelines import MEASURES, STEPS, Pipeline, export_pipeline
from .quality_ui import buttons, plain
from .revision_ui import confirm
from .workers import Job


class StepDialog(QDialog):
    def __init__(self, step, parent):
        super().__init__(parent)
        self.setWindowTitle("Configurar paso")
        form = QFormLayout(self)
        self.kind = QComboBox()
        for key, name in STEPS.items():
            self.kind.addItem(name, key)
        self.cols = QPlainTextEdit("\n".join(step.get("columns", [])))
        self.cols.setMaximumHeight(90)
        self.cols.setPlaceholderText("Un nombre de columna por línea.")
        condition = (step.get("conditions") or [{}])[0]
        self.column = QLineEdit(step.get("column", condition.get("column", "")))
        self.operator = QComboBox()
        self.operator.addItems(OPERATORS)
        self.operator.setCurrentText(condition.get("operator", "="))
        self.value = QLineEdit(step.get("value", condition.get("value", "")))
        self.function = QComboBox()
        self.function.addItems(sorted(MEASURES))
        self.function.setCurrentText(step.get("function", "COUNT ROWS"))
        self.alias = QLineEdit(step.get("name", "resultado"))
        self.hint = plain("", "muted")
        self.hint.setWordWrap(True)
        form.addRow("Operación", self.kind)
        form.addRow("Columnas", self.cols)
        form.addRow(self.hint)
        form.addRow("Columna de condición o medida", self.column)
        form.addRow("Operador", self.operator)
        form.addRow("Valor", self.value)
        form.addRow("Función", self.function)
        form.addRow("Nombre de la medida", self.alias)
        form.addRow(buttons(self, "Guardar paso"))
        self.kind.setCurrentIndex(max(0, self.kind.findData(step.get("kind"))))

        def update():
            kind = self.kind.currentData()
            form.setRowVisible(self.column, kind in {"filter", "group"})
            form.setRowVisible(self.operator, kind == "filter")
            form.setRowVisible(self.value, kind in {"filter", "fill"})
            form.setRowVisible(self.function, kind == "group")
            form.setRowVisible(self.alias, kind == "group")
            self.hint.setText(
                {
                    "filter": "Dejá la lista vacía para conservar todas las columnas. La condición es opcional.",
                    "group": "Las columnas de la lista son las claves. COUNT ROWS no necesita una medida.",
                    "fill": "Indicá una columna y el texto o número de reemplazo.",
                }.get(kind, "Dejá la lista vacía para evaluar todas las columnas.")
            )

        self.kind.currentIndexChanged.connect(update)
        update()

    def definition(self):
        kind = self.kind.currentData()
        columns = [line.strip() for line in self.cols.toPlainText().splitlines() if line.strip()]
        step = {"kind": kind, "columns": columns}
        if kind == "filter" and self.column.text().strip():
            step["conditions"] = [
                {
                    "column": self.column.text().strip(),
                    "operator": self.operator.currentText(),
                    "value": self.value.text(),
                }
            ]
        if kind == "fill":
            step["value"] = self.value.text()
        if kind == "group":
            step.update(
                function=self.function.currentText(),
                column=self.column.text().strip(),
                name=self.alias.text(),
            )
        return step


class PipelineDialog(QDialog):
    def __init__(self, existing, dataset, parent):
        super().__init__(parent)
        self.setWindowTitle("Configurar pipeline")
        self.resize(710, 560)
        self.steps = list(existing.steps if existing else ())
        self.options = dict(existing.options) if existing else asdict(ImportOptions())
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(existing.name if existing else "")
        self.source = QLineEdit(existing.source if existing else "")
        browse = QPushButton("Elegir archivo…")
        browse.clicked.connect(self.browse)
        paths = QHBoxLayout()
        paths.addWidget(self.source, 1)
        paths.addWidget(browse)
        if dataset is not None:
            active = QPushButton("Usar dataset activo")
            active.clicked.connect(lambda: self.set_source(str(dataset)))
            paths.addWidget(active)
        form.addRow("Nombre", self.name)
        form.addRow("Entrada", paths)
        self.delimiter = QComboBox()
        for label, char in (
            ("Coma", ","),
            ("Punto y coma", ";"),
            ("Tabulación", "\t"),
            ("Barra", "|"),
        ):
            self.delimiter.addItem(label, char)
        self.encoding = QComboBox()
        self.encoding.addItems(["utf-8-sig", "utf-16", "cp1252", "latin-1"])
        self.header = QCheckBox("La primera fila tiene encabezados")
        self.preserve = QCheckBox("Conservar columnas como texto")
        self.sheet = QLineEdit()
        form.addRow("Separador CSV", self.delimiter)
        form.addRow("Codificación CSV", self.encoding)
        form.addRow(self.header)
        form.addRow(self.preserve)
        form.addRow("Hoja Excel (opcional)", self.sheet)
        self.interval = QSpinBox()
        self.interval.setRange(0, 525600)
        self.interval.setSpecialValueText("Sin programación")
        self.interval.setSuffix(" min")
        self.interval.setValue(existing.interval_minutes if existing else 0)
        self.watch = QCheckBox("Ejecutar al cambiar el archivo")
        self.watch.setChecked(bool(existing and existing.watch_file))
        form.addRow("Repetir cada", self.interval)
        form.addRow(self.watch)
        root.addLayout(form)
        root.addWidget(plain("Pasos en orden de ejecución", "section"))
        self.list = QListWidget()
        root.addWidget(self.list, 1)
        controls = QHBoxLayout()
        for label, action in (
            ("Agregar…", lambda: self.step(False)),
            ("Editar…", lambda: self.step(True)),
            ("Quitar", self.remove),
            ("Subir", lambda: self.move(-1)),
            ("Bajar", lambda: self.move(1)),
        ):
            button = QPushButton(label)
            button.clicked.connect(action)
            controls.addWidget(button)
        root.addLayout(controls)
        root.addWidget(buttons(self, "Guardar pipeline"))
        self.source.textChanged.connect(self.show_options)
        self.list.itemDoubleClicked.connect(lambda: self.step(True))
        self.fill_options()
        self.refresh()

    def show_options(self):
        form = self.layout().itemAt(0).layout()
        suffix = Path(self.source.text()).suffix.lower()
        for field in (self.delimiter, self.encoding, self.header, self.preserve):
            form.setRowVisible(field, suffix in DELIMITED)
        form.setRowVisible(self.sheet, suffix in {".xlsx", ".xls"})

    def fill_options(self):
        self.delimiter.setCurrentIndex(
            max(0, self.delimiter.findData(self.options.get("delimiter")))
        )
        self.encoding.setCurrentText(self.options.get("encoding", "utf-8-sig"))
        self.header.setChecked(self.options.get("header", True))
        self.preserve.setChecked(self.options.get("preserve_text", True))
        self.sheet.setText(self.options.get("sheet") or "")
        self.show_options()

    def set_source(self, file):
        self.options = asdict(ImportOptions())
        if Path(file).suffix.lower() in DELIMITED:
            try:
                self.options["delimiter"], self.options["encoding"] = guess_delimited(Path(file))
            except OSError:
                pass
        self.source.setText(file)
        self.fill_options()

    def browse(self):
        file, _ = QFileDialog.getOpenFileName(
            self,
            "Entrada del pipeline",
            "",
            "Datos (*.csv *.tsv *.txt *.xlsx *.xls *.json *.jsonl *.ndjson *.parquet)",
        )
        if file:
            self.set_source(file)

    def refresh(self, index=0):
        self.list.clear()
        for step in self.steps:
            columns = ", ".join(step.get("columns", ()))
            self.list.addItem(f"{STEPS[step['kind']]}{' · ' + columns if columns else ''}")
        self.list.setCurrentRow(index)

    def step(self, edit):
        index = self.list.currentRow()
        if edit and index < 0:
            return
        dialog = StepDialog(self.steps[index] if edit else {}, self)
        if dialog.exec():
            if edit:
                self.steps[index] = dialog.definition()
            else:
                index = len(self.steps)
                self.steps.append(dialog.definition())
            self.refresh(index)

    def remove(self):
        index = self.list.currentRow()
        if index >= 0:
            self.steps.pop(index)
            self.refresh(min(index, len(self.steps) - 1))

    def move(self, delta):
        index = self.list.currentRow()
        target = index + delta
        if index >= 0 and 0 <= target < len(self.steps):
            self.steps[index], self.steps[target] = self.steps[target], self.steps[index]
            self.refresh(target)

    def definition(self):
        options = ImportOptions(
            delimiter=self.delimiter.currentData(),
            encoding=self.encoding.currentText(),
            header=self.header.isChecked(),
            preserve_text=self.preserve.isChecked(),
            sheet=self.sheet.text().strip() or None,
        )
        return Pipeline(
            self.name.text().strip(),
            self.source.text().strip(),
            asdict(options),
            tuple(self.steps),
            self.interval.value(),
            self.watch.isChecked(),
        )


class PipelinePage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.store = Automation(window.catalog)
        self.project = None
        self.scheduled_job = None
        self.ready = True
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.pipelines = QComboBox()
        self.pipelines.setAccessibleName("Pipeline activo")
        row.addWidget(self.pipelines, 1)
        self.create = self.action(row, "Nuevo…", lambda: self.configure(False))
        self.edit = self.action(row, "Editar…", lambda: self.configure(True))
        self.run = self.action(row, "Ejecutar ahora", self.execute)
        self.run.setProperty("primary", True)
        root.addLayout(row)
        self.description = plain("", "muted")
        self.description.setWordWrap(True)
        root.addWidget(self.description)
        row = QHBoxLayout()
        self.load_json = self.action(row, "Importar JSON…", self.import_definition)
        self.save_json = self.action(row, "Guardar JSON…", self.export_definition)
        self.save_code = self.action(row, "Exportar Python / SQL…", self.export_code)
        row.addStretch()
        root.addLayout(row)
        root.addWidget(plain("Historial de ejecuciones", "section"))
        self.history = QListWidget()
        root.addWidget(self.history, 1)
        self.status = plain("", "muted")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        row = QHBoxLayout()
        self.report = self.action(row, "Abrir informe", self.open_report)
        self.result = self.action(row, "Importar resultado", self.import_result)
        self.recover = self.action(row, "Marcar interrumpida…", self.recover_run)
        row.addStretch()
        root.addLayout(row)
        self.pipelines.currentIndexChanged.connect(self.render)
        self.history.currentRowChanged.connect(lambda: self.sync(self.ready))
        self.records = {}
        self.runs = []
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    @staticmethod
    def action(layout, title, callback):
        button = QPushButton(title)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def context(self, project):
        if self.project != project:
            self.project = project
            self.refresh()

    def refresh(self, selected=None):
        selected = selected or self.pipelines.currentData()
        rows = self.store.list(self.project) if self.project else []
        self.records = {row["id"]: Pipeline.from_json(row["definition"]) for row in rows}
        self.pipelines.blockSignals(True)
        self.pipelines.clear()
        for key, record in self.records.items():
            self.pipelines.addItem(record.name, key)
        self.pipelines.setCurrentIndex(max(0, self.pipelines.findData(selected)) if rows else -1)
        self.pipelines.blockSignals(False)
        self.render()

    def selected_run(self):
        index = self.history.currentRow()
        return self.runs[index] if 0 <= index < len(self.runs) else None

    def render(self):
        previous = self.selected_run()
        key = self.pipelines.currentData()
        pipeline = self.records.get(key)
        self.runs = self.store.runs(key) if key else []
        self.history.clear()
        self.status.clear()
        if pipeline:
            interval = (
                f"cada {pipeline.interval_minutes} min"
                if pipeline.interval_minutes
                else "sin intervalo"
            )
            watch = " · monitoreo activo" if pipeline.watch_file else ""
            self.description.setText(
                f"{Path(pipeline.source).name} · {len(pipeline.steps)} pasos · {interval}{watch}"
            )
        else:
            self.description.setText("Creá un pipeline para reutilizar una secuencia de pasos.")
        names = {"success": "Completada", "error": "Error", "running": "En curso"}
        for run in self.runs:
            self.history.addItem(
                f"{run['started'][:19].replace('T', ' ')} UTC · {run['trigger']} · {names[run['status']]}"
            )
        if self.runs:
            self.history.setCurrentRow(
                next(
                    (
                        i
                        for i, run in enumerate(self.runs)
                        if previous and run["id"] == previous["id"]
                    ),
                    0,
                )
            )
        self.sync(self.ready)

    def sync(self, ready):
        self.ready = ready
        key = self.pipelines.currentData()
        run = self.selected_run()
        self.pipelines.setEnabled(ready and bool(key))
        for button in (self.create, self.load_json):
            button.setEnabled(ready and self.project is not None)
        for button in (self.edit, self.run, self.save_json, self.save_code):
            button.setEnabled(ready and bool(key))
        for button in (self.report, self.result):
            button.setEnabled(ready and bool(run and run["status"] == "success"))
        self.recover.setEnabled(
            ready and bool(run and run["status"] == "running") and self.scheduled_job is None
        )
        if run and run["status"] == "error":
            self.status.setText(run["detail"])
        elif run and run["status"] == "success":
            report = json.loads(run["detail"])
            self.status.setText(
                f"{report['rows']:,} filas · {report['missing']:,} faltantes en la salida"
            )
        else:
            self.status.clear()

    def failure(self, error):
        self.window.show_error("Pipelines", str(error))

    def configure(self, edit):
        key = self.pipelines.currentData() if edit else None
        path = self.window.dataset_path() if self.window.dataset else None
        dialog = PipelineDialog(self.records.get(key), path, self)
        if dialog.exec():
            try:
                self.refresh(self.store.save(self.project, dialog.definition(), key))
            except (TypeError, ValueError) as error:
                self.failure(error)

    def execute(self):
        key = self.pipelines.currentData()
        self.window.start_job(
            lambda: self.store.run_claim(self.store.claim(key, manual=True)),
            lambda _: self.refresh(key),
            self.failure,
            "Ejecutando pipeline…",
        )

    def tick(self):
        if self.scheduled_job is not None:
            return
        self.scheduled_job = Job(self.store.tick)
        self.scheduled_job.signals.succeeded.connect(self.finished_tick)
        self.scheduled_job.signals.failed.connect(self.finished_tick)
        QThreadPool.globalInstance().start(self.scheduled_job)

    def finished_tick(self, results):
        self.scheduled_job = None
        if results:
            self.refresh()

    def recover_run(self):
        run = self.selected_run()
        if run and confirm(
            self, "Ejecución interrumpida", "¿Confirmás que el proceso ya se detuvo?"
        ):
            self.store.recover(run["id"])
            self.refresh()

    def open_report(self):
        path = self.store.directory(self.selected_run()["id"]) / "informe.html"
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def import_result(self):
        path = self.store.directory(self.selected_run()["id"]) / "resultado.parquet"
        project = self.project
        self.window.start_job(
            lambda: import_dataset(self.window.catalog, project, path, ImportOptions()),
            self.window.refresh_datasets,
            self.failure,
            "Importando resultado…",
        )

    def import_definition(self):
        path, _ = QFileDialog.getOpenFileName(self, "Abrir pipeline", "", "JSON (*.json)")
        if path:
            try:
                value = Pipeline.from_json(Path(path).read_text(encoding="utf-8-sig"))
                self.refresh(self.store.save(self.project, value))
            except (OSError, TypeError, ValueError, KeyError) as error:
                self.failure(error)

    def write_file(self, name, suffix, content):
        path, _ = QFileDialog.getSaveFileName(
            self, "Guardar", name + suffix, f"Archivo (*{suffix})"
        )
        if path:
            try:
                target = Path(path)
                if target.suffix.lower() != suffix:
                    raise ValueError(f"Elegí un archivo con extensión {suffix}.")
                resolved = target.resolve()
                sources = [
                    *self.window.catalog.protected_sources(),
                    *(Path(value.source) for value in self.records.values()),
                ]
                if resolved.is_relative_to(self.window.catalog.root.resolve()) or any(
                    source.resolve() == resolved for source in sources
                ):
                    raise ValueError("Elegí un destino distinto de los originales y del catálogo.")
                target.write_text(content, encoding="utf-8")
            except (ValueError, OSError) as error:
                self.failure(error)

    def export_definition(self):
        pipeline = self.records[self.pipelines.currentData()]
        self.write_file("pipeline", ".json", pipeline.to_json())

    def export_code(self):
        pipeline = self.records[self.pipelines.currentData()]

        def show(code):
            dialog = QDialog(self)
            dialog.resize(730, 510)
            dialog.setWindowTitle("Código del pipeline")
            layout = QVBoxLayout(dialog)
            language = QComboBox()
            language.addItems(["Python", "SQL · DuckDB"])
            text = QPlainTextEdit(code[0])
            text.setReadOnly(True)
            language.currentIndexChanged.connect(lambda index: text.setPlainText(code[index]))
            layout.addWidget(language)
            layout.addWidget(text, 1)
            save = QPushButton("Guardar archivo…")
            save.clicked.connect(
                lambda: self.write_file(
                    "pipeline",
                    (".py", ".sql")[language.currentIndex()],
                    code[language.currentIndex()],
                )
            )
            layout.addWidget(save)
            dialog.exec()

        self.window.start_job(
            lambda: export_pipeline(pipeline), show, self.failure, "Generando código…"
        )
