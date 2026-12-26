"""Monitor configuration, metrics history, and local alert inbox."""

import json
from datetime import UTC, datetime
from pathlib import Path

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .monitoring import Monitoring
from .observability import Monitor
from .quality_ui import buttons, percent, plain
from .revision_ui import confirm, table
from .theme import ACCENT, SURFACE
from .workers import Job


class MonitorDialog(QDialog):
    def __init__(self, existing, password, parent):
        super().__init__(parent)
        self.setWindowTitle("Configurar monitor")
        self.resize(610, 520)
        order = QVBoxLayout(self)
        tab = QTabWidget()
        order.addWidget(tab)
        forms = []
        for title in ("Origen", "Frecuencia y alertas"):
            container = QWidget()
            tab.addTab(container, title)
            forms.append(QFormLayout(container))
        form, schedule = forms
        spec = existing or Monitor("", "sqlite", "")
        self.name = QLineEdit(spec.name)
        self.engine = QComboBox()
        self.engine.addItem("SQLite", "sqlite")
        self.engine.addItem("PostgreSQL", "postgres")
        self.engine.setCurrentIndex(self.engine.findData(spec.engine))
        self.file = QLineEdit(spec.file)
        self.file.setPlaceholderText("Ruta de la base SQLite")
        file_row = QHBoxLayout()
        file_row.addWidget(self.file, 1)
        browse = QPushButton("Elegir archivo…")
        browse.clicked.connect(self.browse)
        file_row.addWidget(browse)
        self.host = QLineEdit(spec.host or "localhost")
        self.port = self.integer(1, 65535, spec.port)
        self.database = QLineEdit(spec.database or "postgres")
        self.user = QLineEdit(spec.user or "postgres")
        self.schema = QLineEdit(spec.schema if spec.engine == "postgres" else "public")
        self.table = QLineEdit(spec.table)
        self.password = QLineEdit(password or "")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.ssl = QComboBox()
        self.ssl.addItems(["verify-full", "verify-ca", "require", "prefer", "disable"])
        self.ssl.setCurrentText(spec.sslmode)
        self.password_note = plain(
            "La contraseña escrita aquí se usa durante esta sesión. "
            "Podés dejarla vacía para usar la configuración de libpq.",
            "muted",
        )
        self.password_note.setWordWrap(True)
        form.addRow("Nombre", self.name)
        form.addRow("Motor", self.engine)
        form.addRow("Archivo", file_row)
        for label, widget in (
            ("Servidor", self.host),
            ("Puerto", self.port),
            ("Base", self.database),
            ("Usuario", self.user),
            ("Contraseña", self.password),
            ("SSL", self.ssl),
            ("Esquema", self.schema),
            ("Tabla o vista", self.table),
        ):
            form.addRow(label, widget)
        form.addRow(self.password_note)
        self.enabled = QCheckBox("Ejecutar periódicamente")
        self.enabled.setChecked(spec.enabled)
        self.interval = self.integer(1, 525600, spec.interval_minutes)
        self.interval.setSuffix(" min")
        self.sample = self.integer(2, 50000, spec.sample_size)
        self.drift = self.decimal(0.01, 1, spec.drift_threshold)
        self.volume = self.decimal(0.01, 1000000, spec.volume_threshold)
        self.volume.setSuffix(" %")
        self.missing = self.decimal(0.01, 100, spec.missing_threshold)
        self.missing.setSuffix(" pp")
        schedule.addRow(self.enabled)
        schedule.addRow("Intervalo", self.interval)
        schedule.addRow("Tamaño de muestra para distribución", self.sample)
        schedule.addRow("Distancia mínima de distribución (0–1)", self.drift)
        schedule.addRow("Cambio mínimo del volumen", self.volume)
        schedule.addRow("Aumento mínimo de faltantes", self.missing)
        note = plain(
            "Cada ejecución se compara con la última lectura exitosa de este origen.", "muted"
        )
        note.setWordWrap(True)
        schedule.addRow(note)
        order.addWidget(buttons(self, "Guardar monitor"))

        def update():
            sqlite = self.engine.currentData() == "sqlite"
            form.setRowVisible(file_row, sqlite)
            for widget in (
                self.host,
                self.port,
                self.database,
                self.user,
                self.password,
                self.ssl,
                self.schema,
                self.password_note,
            ):
                form.setRowVisible(widget, not sqlite)

        self.engine.currentIndexChanged.connect(update)
        update()

    @staticmethod
    def integer(low, high, value):
        field = QSpinBox()
        field.setRange(low, high)
        field.setValue(value)
        return field

    @staticmethod
    def decimal(low, high, value):
        field = QDoubleSpinBox()
        field.setDecimals(2)
        field.setRange(low, high)
        field.setValue(value)
        return field

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Abrir SQLite", "", "SQLite (*.sqlite *.sqlite3 *.db *.db3);;Todos (*.*)"
        )
        if path:
            self.file.setText(path)

    def definition(self):
        mode = self.engine.currentData()
        postgres = mode == "postgres"
        return Monitor(
            self.name.text().strip(),
            mode,
            self.table.text().strip(),
            schema=self.schema.text().strip() if postgres else "main",
            file="" if postgres else self.file.text().strip(),
            host=self.host.text().strip() if postgres else "",
            port=self.port.value(),
            database=self.database.text().strip() if postgres else "",
            user=self.user.text().strip() if postgres else "",
            sslmode=self.ssl.currentText(),
            interval_minutes=self.interval.value(),
            enabled=self.enabled.isChecked(),
            sample_size=self.sample.value(),
            drift_threshold=self.drift.value(),
            volume_threshold=self.volume.value(),
            missing_threshold=self.missing.value(),
        )


class MonitorPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.store = Monitoring(window.catalog)
        self.passwords = {}
        self.project = None
        self.job = None
        self.ready = True
        self.records = {}
        self.runs = []
        self.alerts = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.monitors = QComboBox()
        self.monitors.setAccessibleName("Monitor activo")
        top.addWidget(self.monitors, 1)
        self.new = self.action(top, "Nuevo monitor…", lambda: self.configure(False))
        self.edit = self.action(top, "Configurar…", lambda: self.configure(True))
        self.run = self.action(top, "Ejecutar ahora", self.execute)
        self.run.setProperty("primary", True)
        layout.addLayout(top)
        self.description = plain("", "muted")
        self.description.setWordWrap(True)
        layout.addWidget(self.description)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        history = QWidget()
        self.tabs.addTab(history, "Historial")
        rows = QVBoxLayout(history)
        self.metrics = plain("", "section")
        self.metrics.setWordWrap(True)
        rows.addWidget(self.metrics)
        self.history = QListWidget()
        self.history.setAccessibleName("Ejecuciones del monitor")
        rows.addWidget(self.history, 1)
        self.detail = plain("", "muted")
        self.detail.setWordWrap(True)
        rows.addWidget(self.detail)
        control = QHBoxLayout()
        self.view = self.action(control, "Ver esquema y distribución", self.view_snapshot)
        self.recover = self.action(control, "Marcar interrumpida…", self.recover_run)
        control.addStretch()
        self.chart = self.action(control, "Ver evolución…", self.show_chart)
        rows.addLayout(control)

        alert_page = QWidget()
        self.tabs.addTab(alert_page, "Alertas")
        inbox = QVBoxLayout(alert_page)
        self.inbox = QListWidget()
        self.inbox.setAccessibleName("Alertas de monitoreo")
        inbox.addWidget(self.inbox, 1)
        self.message = plain("", "muted")
        self.message.setWordWrap(True)
        inbox.addWidget(self.message)
        actions = QHBoxLayout()
        actions.addStretch()
        self.ack = self.action(actions, "Marcar como revisada", self.acknowledge)
        inbox.addLayout(actions)
        self.monitors.currentIndexChanged.connect(self.render)
        self.history.currentRowChanged.connect(lambda: self.sync(self.ready))
        self.inbox.currentRowChanged.connect(lambda: self.sync(self.ready))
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
        selected = selected or self.monitors.currentData()
        items = self.store.monitors(self.project) if self.project else []
        self.records = {item["id"]: item for item in items}
        self.monitors.blockSignals(True)
        self.monitors.clear()
        for key, item in self.records.items():
            self.monitors.addItem(Monitor.from_json(item["definition"]).name, key)
        self.monitors.setCurrentIndex(max(0, self.monitors.findData(selected)) if items else -1)
        self.monitors.blockSignals(False)
        self.render()

    @staticmethod
    def item_at(widget, items):
        index = widget.currentRow()
        return items[index] if 0 <= index < len(items) else None

    def render(self):
        key = self.monitors.currentData()
        record = self.records.get(key)
        self.runs = self.store.runs(key) if key else []
        self.alerts = self.store.alerts(key) if key else []
        self.history.clear()
        self.inbox.clear()
        unread = self.store.unread(key) if key else 0
        self.tabs.setTabText(1, f"Alertas ({unread})" if unread else "Alertas")
        self.metrics.clear()
        if record:
            spec = Monitor.from_json(record["definition"])
            endpoint = (
                Path(spec.file).name if spec.engine == "sqlite" else f"{spec.host}/{spec.database}"
            )
            next_at = record["next_at"]
            schedule = (
                f"Próxima ejecución {datetime.fromtimestamp(next_at):%d/%m %H:%M}"
                if next_at is not None
                else "Programación pausada"
            )
            self.description.setText(f"{endpoint} · {spec.schema}.{spec.table} · {schedule}")
        else:
            self.description.setText(
                "Creá un monitor para seguir una tabla o vista de SQLite o PostgreSQL."
            )
        statuses = {
            "success": "Completa",
            "error": "Falló",
            "running": "En curso",
            "interrupted": "Interrumpida",
        }
        for row in self.runs:
            self.history.addItem(
                f"{row['started'][:19].replace('T', ' ')} UTC · {row['trigger']} · {statuses[row['status']]}"
            )
        for alert in self.alerts:
            state = "Revisada" if alert["reviewed"] else "Nueva"
            self.inbox.addItem(
                f"{alert['created'][:19].replace('T', ' ')} UTC · {state} · {alert['severity']} · {alert['kind']}"
            )
        if self.runs:
            self.history.setCurrentRow(0)
        if self.alerts:
            self.inbox.setCurrentRow(0)
        self.sync(self.ready)

    def sync(self, ready):
        self.ready = ready
        key = self.monitors.currentData()
        run = self.item_at(self.history, self.runs)
        alert = self.item_at(self.inbox, self.alerts)
        self.monitors.setEnabled(ready and bool(key))
        self.new.setEnabled(ready and self.project is not None)
        self.edit.setEnabled(ready and bool(key))
        self.run.setEnabled(ready and bool(key))
        self.view.setEnabled(ready and bool(run and run["metrics"]))
        record = self.records.get(key)
        self.chart.setEnabled(
            ready
            and bool(record)
            and any(
                row["metrics"] and row["generation"] == record["generation"] for row in self.runs
            )
        )
        self.recover.setEnabled(
            ready and self.job is None and bool(run and run["status"] == "running")
        )
        self.ack.setEnabled(ready and bool(alert and not alert["reviewed"]))
        self.message.setText(
            alert["message"] if alert else "Las alertas nuevas van a aparecer aquí."
        )
        if run and run["metrics"]:
            result = json.loads(run["metrics"])
            self.metrics.setText(
                f"{result['rows']:,} filas · {result['missing']:,} faltantes · "
                f"Completitud {percent(result['completeness'])} · Unicidad {percent(result['uniqueness'])}"
            )
            self.detail.setText(
                f"Muestra de distribución: {result['sample']:,} filas · "
                f"Lectura: {result['seconds']:.2f} s"
            )
        else:
            self.metrics.clear()
            self.detail.setText((run["error"] or "") if run else "")

    def configure(self, editing):
        key = self.monitors.currentData() if editing else None
        existing = Monitor.from_json(self.records[key]["definition"]) if key else None
        dialog = MonitorDialog(existing, self.passwords.get(key), self)
        while dialog.exec():
            try:
                spec = dialog.definition()
                saved = self.store.save(self.project, spec, key)
            except (ValueError, OSError) as error:
                self.failed(str(error))
                continue
            if spec.engine == "postgres" and dialog.password.text():
                self.passwords[saved] = dialog.password.text()
            else:
                self.passwords.pop(saved, None)
            self.refresh(saved)
            return

    def execute(self):
        key = self.monitors.currentData()
        password = self.passwords.get(key)
        self.window.start_job(
            lambda: self.store.run_claim(self.store.claim(key, manual=True), password),
            lambda result: self.finished([result]),
            self.failed,
            "Leyendo origen de monitoreo…",
        )

    def tick(self):
        if self.job is not None:
            return
        passwords = self.passwords.copy()
        self.job = Job(lambda: self.store.tick(passwords))
        self.job.signals.succeeded.connect(self.scheduled_finished)
        self.job.signals.failed.connect(self.scheduled_failed)
        QThreadPool.globalInstance().start(self.job)

    def scheduled_finished(self, results):
        self.job = None
        self.finished(results)

    def scheduled_failed(self, _error):
        self.job = None
        self.window.statusBar().showMessage(
            "No se pudo consultar la programación de monitores.", 10000
        )

    def finished(self, results):
        if results:
            self.refresh()
            total = sum(result[2] for result in results)
            if total:
                self.window.statusBar().showMessage(f"Monitoreo · {total} alertas nuevas", 12000)

    def failed(self, error):
        self.window.show_error("Monitoreo", str(error))

    def acknowledge(self):
        alert = self.item_at(self.inbox, self.alerts)
        if alert:
            self.store.acknowledge(self.monitors.currentData(), alert["id"])
            self.render()

    def recover_run(self):
        run = self.item_at(self.history, self.runs)
        if run and confirm(
            self, "Ejecución interrumpida", "¿Confirmás que el proceso ya se detuvo?"
        ):
            self.store.recover(run["id"])
            self.render()

    def view_snapshot(self):
        run = self.item_at(self.history, self.runs)
        metrics, changes = json.loads(run["metrics"]), json.loads(run["changes"])
        dialog = QDialog(self)
        dialog.setWindowTitle("Detalle de la observación")
        dialog.resize(830, 440)
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        details = []
        labels = {"numeric": "KS aproximado", "categorical": "Jensen–Shannon", "none": "N/A"}
        for column in metrics["schema"]:
            name = column["name"]
            score = changes.get("distances", {}).get(name)
            delta = changes.get("missing_deltas", {}).get(name)
            details.append(
                (
                    name,
                    column["type"],
                    "Sí" if column["nullable"] else "No",
                    column["key"] or "",
                    metrics["missing_by_column"][name],
                    labels[metrics["distributions"][name]["kind"]],
                    f"{score:.3f}" if score is not None else "N/A",
                    f"{delta:+.1f}" if delta is not None else "N/A",
                )
            )
        tabs.addTab(
            table(
                (
                    "Columna",
                    "Tipo",
                    "Nulable",
                    "Clave",
                    "Faltantes",
                    "Método",
                    "Distancia",
                    "Δ faltantes (pp)",
                ),
                details,
            ),
            "Esquema y distribuciones",
        )
        modified = [
            (
                "Modificada",
                name,
                f"{old['type']} · nulo={old['nullable']} · clave={old['key']}",
                f"{new['type']} · nulo={new['nullable']} · clave={new['key']}",
            )
            for name, old, new in changes.get("modified", [])
        ]
        edits = (
            [("Agregada", name, "", "") for name in changes.get("added", [])]
            + [("Eliminada", name, "", "") for name in changes.get("removed", [])]
            + modified
        )
        if changes.get("reordered"):
            edits.append(("Orden modificado", "", "", ""))
        tabs.addTab(
            table(("Cambio", "Columna", "Antes", "Después"), edits), "Cambios vs. referencia"
        )
        layout.addWidget(tabs)
        close = QPushButton("Cerrar")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def show_chart(self):
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        dialog = QDialog(self)
        dialog.resize(750, 440)
        dialog.setWindowTitle("Evolución de la fuente")
        layout = QVBoxLayout(dialog)
        field = QComboBox()
        for label, name, hint in (
            ("Filas", "rows", "Detectá saltos o caídas en el volumen de registros."),
            ("Celdas faltantes", "missing", "Detectá aumentos en la cantidad de celdas vacías."),
            ("Completitud (%)", "completeness", "Revisá si cae la proporción de celdas presentes."),
            ("Unicidad (%)", "uniqueness", "Revisá si cae la proporción de filas únicas."),
            (
                "DQ score (%)",
                "score",
                "Seguí el promedio de completitud y unicidad cuando ambas están disponibles.",
            ),
            (
                "Duración (segundos)",
                "seconds",
                "Detectá ejecuciones que tardan más de lo habitual.",
            ),
        ):
            field.addItem(label, (name, hint))
        layout.addWidget(field)
        chart_help = plain("", "muted")
        chart_help.setWordWrap(True)
        layout.addWidget(chart_help)
        figure = Figure(facecolor=SURFACE, layout="constrained")
        canvas = FigureCanvasQTAgg(figure)
        canvas.setAccessibleName("Evolución histórica del monitor")
        layout.addWidget(canvas)
        record = self.records[self.monitors.currentData()]
        history = [
            (row["started"], json.loads(row["metrics"]))
            for row in reversed(self.runs)
            if row["metrics"] and row["generation"] == record["generation"]
        ]
        for _, metrics in history:
            completeness, uniqueness = metrics.get("completeness"), metrics.get("uniqueness")
            metrics["score"] = (
                (completeness + uniqueness) / 2
                if completeness is not None and uniqueness is not None
                else None
            )

        def draw():
            figure.clear()
            axes = figure.subplots()
            name, hint = field.currentData()
            chart_help.setText(f"{hint} Cada punto representa una ejecución con esa métrica.")
            data = [
                (datetime.fromisoformat(instant).astimezone(UTC), result.get(name))
                for instant, result in history
            ]
            if any(value is not None for _, value in data):
                dates, values = zip(*data, strict=True)
                axes.plot(
                    dates,
                    [float("nan") if value is None else value for value in values],
                    color=ACCENT,
                    marker="o",
                    markersize=4,
                )
                axes.tick_params(axis="x", labelrotation=25)
                axes.grid(axis="y", alpha=0.2)
            else:
                axes.text(
                    0.5,
                    0.5,
                    "Todavía no hay mediciones para esta métrica.",
                    transform=axes.transAxes,
                    ha="center",
                    va="center",
                )
                axes.set_xticks([])
                axes.set_yticks([])
            axes.set_ylabel(field.currentText())
            axes.set_xlabel("Fecha de ejecución (UTC)")
            canvas.draw_idle()

        field.currentIndexChanged.connect(draw)
        draw()
        close = QPushButton("Cerrar")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()
