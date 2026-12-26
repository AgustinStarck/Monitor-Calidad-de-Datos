"""Interactive analysis view and desktop figures."""

import json
from math import isfinite
from pathlib import Path

import numpy as np
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .analytics import METHODS, anomalies, correlations, dataset_comparison, similar_rows
from .quality_ui import checked_list, checked_values, plain
from .theme import ACCENT, ERROR, MUTED, SURFACE, TEXT, VALID


class AnalysisPage(QWidget):
    def __init__(self, window, model_type):
        super().__init__()
        self.window = window
        self.dataset = None
        self.versions = {}
        self.figure = None
        self.canvas = None
        self.result = None
        self.setAccessibleName("Análisis avanzado")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.setAccessibleName("Tipo de análisis")
        self.mode.addItems(
            [
                "¿Qué columnas cambian juntas?",
                "¿Qué valores salen de lo habitual?",
                "¿Qué textos parecen duplicados?",
                "¿Qué cambió entre dos datasets?",
            ]
        )
        self.run = QPushButton("Ejecutar")
        self.run.setProperty("primary", True)
        self.run.clicked.connect(self.execute)
        self.save = QPushButton("Guardar gráfico…")
        self.save.clicked.connect(self.save_chart)
        actions.addWidget(self.mode)
        actions.addWidget(self.run)
        actions.addStretch()
        actions.addWidget(self.save)
        root.addLayout(actions)
        self.guidance = plain("", "muted")
        self.guidance.setWordWrap(True)
        root.addWidget(self.guidance)
        self.options = QStackedWidget()
        root.addWidget(self.options)

        self.correlation_fields = self.fields()
        self.method = QComboBox()
        self.method.addItem("Lineal (Pearson)", "Pearson")
        self.method.addItem("Por orden (Spearman)", "Spearman")
        self.method.setToolTip(
            "Pearson mide si dos valores cambian de forma proporcional. "
            "Spearman compara sus posiciones en el orden de menor a mayor."
        )
        self.correlation_fields.addRow("Método", self.method)

        self.anomaly_fields = self.fields()
        self.model_method = QComboBox()
        self.model_method.addItems(METHODS)
        self.factor = QDoubleSpinBox()
        self.factor.setDecimals(2)
        self.factor.setRange(0.01, 1000)
        self.factor.setValue(1.5)
        self.anomaly_fields.addRow("Método", self.model_method)
        self.factor_label = plain("Multiplicador")
        self.anomaly_fields.addRow(self.factor_label, self.factor)
        self.model_method.currentTextChanged.connect(self.anomaly_mode)

        self.fuzzy_fields = self.fields()
        self.fuzzy_column = QComboBox()
        self.block = QComboBox()
        self.threshold = QSpinBox()
        self.threshold.setRange(1, 100)
        self.threshold.setValue(85)
        self.threshold.setSuffix(" %")
        self.fuzzy_fields.addRow("Columna de texto", self.fuzzy_column)
        self.fuzzy_fields.addRow("Bloque exacto (opcional)", self.block)
        self.fuzzy_fields.addRow("Similitud mínima", self.threshold)

        self.compare_fields = self.fields()
        self.other = QComboBox()
        self.other.currentIndexChanged.connect(self.comparison_keys)
        self.compare_fields.addRow("Dataset de referencia", self.other)
        self.key_list = None
        self.correlation_list = self.anomaly_list = None
        self.status = plain("", "muted")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.output = QTabWidget()
        self.chart = QWidget()
        self.chart_layout = QVBoxLayout(self.chart)
        self.chart_layout.setContentsMargins(3, 3, 3, 3)
        self.output.addTab(self.chart, "Gráfico")
        details = QWidget()
        detail = QVBoxLayout(details)
        self.detail_choice = QComboBox()
        self.detail_choice.currentIndexChanged.connect(self.show_detail)
        detail.addWidget(self.detail_choice)
        self.table = QTableView()
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setDefaultSectionSize(120)
        self.model = model_type(self.table)
        self.table.setModel(self.model)
        detail.addWidget(self.table, 1)
        self.output.addTab(details, "Detalle")
        root.addWidget(self.output, 1)
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.context(None, {})
        self.change_mode(0)

    def fields(self):
        area = QWidget()
        box = QFormLayout(area)
        box.setContentsMargins(4, 2, 4, 4)
        self.options.addWidget(area)
        return box

    @staticmethod
    def list_field(form, previous, name, choices, selected=()):
        if previous is not None:
            form.removeRow(previous)
        widget = checked_list(choices, set(selected))
        widget.setAccessibleName(name)
        widget.setMaximumHeight(102)
        form.addRow(name, widget)
        return widget

    def context(self, dataset, versions):
        self.dataset = dataset
        self.versions = versions
        schema = dict(json.loads(dataset["schema"])) if dataset else {}
        numeric = [
            name
            for name, kind in schema.items()
            if kind.startswith(("Int", "UInt", "Float", "Decimal"))
        ]
        measures = [
            name
            for name in numeric
            if name.casefold() != "id" and not name.casefold().endswith("_id")
        ]
        self.correlation_list = self.list_field(
            self.correlation_fields,
            self.correlation_list,
            "Columnas numéricas",
            numeric,
            (measures if len(measures) >= 2 else numeric)[:2],
        )
        self.anomaly_list = self.list_field(
            self.anomaly_fields,
            self.anomaly_list,
            "Columnas numéricas",
            numeric,
            numeric[:1],
        )
        self.fuzzy_column.clear()
        self.fuzzy_column.addItems([name for name, kind in schema.items() if kind == "String"])
        self.block.clear()
        self.block.addItem("Sin bloqueo", None)
        for name in schema:
            self.block.addItem(name, name)
        self.other.blockSignals(True)
        self.other.clear()
        for version in versions.values():
            if dataset and version["id"] != dataset["id"]:
                self.other.addItem(f"{version['name']} · {version['id'][:8]}", version["id"])
        self.other.blockSignals(False)
        self.comparison_keys()
        self.clear_result()
        self.update_guidance(self.mode.currentIndex())
        self.sync(True)

    def comparison_keys(self):
        version = self.versions.get(self.other.currentData())
        left = dict(json.loads(version["schema"])) if version else {}
        right = dict(json.loads(self.dataset["schema"])) if self.dataset else {}
        keys = [name for name, kind in left.items() if right.get(name) == kind]
        self.key_list = self.list_field(
            self.compare_fields, self.key_list, "Claves (opcional)", keys
        )

    def anomaly_mode(self, method):
        defaults = {"IQR": 1.5, "Z-score": 3.0, "MAD": 3.5, "Isolation Forest": 5.0}
        self.factor.setValue(defaults[method])
        self.factor_label.setText(
            "Contaminación (%)" if method == "Isolation Forest" else "Multiplicador"
        )

    def sync(self, ready):
        self.mode.setEnabled(ready)
        self.options.setEnabled(ready and self.dataset is not None)
        self.run.setEnabled(
            ready
            and self.dataset is not None
            and (self.mode.currentIndex() != 3 or self.other.count() > 0)
        )
        self.save.setEnabled(ready and self.result is not None)

    def change_mode(self, index):
        self.options.setCurrentIndex(index)
        self.update_guidance(index)
        self.clear_result()
        self.sync(self.window.job is None)

    def update_guidance(self, index):
        if self.dataset and (
            (index == 0 and self.correlation_list.count() < 2)
            or (index == 1 and self.anomaly_list.count() == 0)
        ):
            self.guidance.setText(
                "Este análisis necesita columnas numéricas. En Explorador, usá Editar datos → "
                "Convertir tipo para preparar las columnas."
            )
            return
        self.guidance.setText(
            (
                (
                    "Elegí al menos dos columnas numéricas, como importe y cantidad. "
                    "El gráfico muestra si suelen subir juntas o en sentidos opuestos."
                ),
                (
                    "Elegí una columna numérica para encontrar valores inusuales. "
                    "IQR es un buen punto de partida. Isolation Forest admite varias columnas."
                ),
                (
                    "Elegí una columna con nombres o descripciones. "
                    "El umbral decide qué tan parecidos deben ser dos textos para que los revises."
                ),
                (
                    "Elegí el dataset de referencia. Marcá una clave única, como ID, "
                    "si querés identificar qué registros se agregaron, eliminaron o cambiaron."
                ),
            )[index]
        )

    def clear_result(self):
        self.result = None
        self.output.hide()
        self.status.setText(
            "Seleccioná los parámetros y ejecutá el análisis."
            if self.dataset
            else "Importá o seleccioná un dataset."
        )
        self.detail_choice.clear()
        self.model.replace([], [], 0)

    def execute(self):
        if self.dataset is None or self.window.job is not None:
            return
        path = self.window.dataset_path()
        mode = self.mode.currentIndex()
        if mode == 0:
            columns, method = checked_values(self.correlation_list), self.method.currentData()
            operation = lambda: correlations(path, columns, method)
            render = self.draw_correlations
        elif mode == 1:
            columns = checked_values(self.anomaly_list)
            method, factor = self.model_method.currentText(), self.factor.value()
            operation = lambda: anomalies(path, columns, method, factor)
            render = self.draw_anomalies
        elif mode == 2:
            column, threshold, block = (
                self.fuzzy_column.currentText(),
                self.threshold.value(),
                self.block.currentData(),
            )
            operation = lambda: similar_rows(path, column, threshold, block)
            render = self.draw_similarities
        else:
            version = self.versions[self.other.currentData()]
            reference = self.window.catalog.parquet(version["id"])
            schemas = dict(json.loads(version["schema"])), dict(json.loads(self.dataset["schema"]))
            keys = checked_values(self.key_list)
            operation = lambda: dataset_comparison(reference, path, schemas, keys)
            render = self.draw_comparison
        self.clear_result()
        self.status.setText("Calculando…")

        def present(result):
            self.result = result
            self.draw(render, result)

        self.window.start_job(operation, present, self.status.setText, "Calculando análisis…")

    def draw(self, render, result):
        if self.canvas is None:
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            self.figure = Figure(facecolor=SURFACE, layout="constrained")
            self.canvas = FigureCanvasQTAgg(self.figure)
            self.canvas.setAccessibleName("Gráfico del análisis")
            self.chart_layout.addWidget(self.canvas)
        self.figure.clear()
        ax = self.figure.subplots()
        ax.set_facecolor(SURFACE)
        render(ax, result)
        for axes in self.figure.axes:
            axes.tick_params(colors=MUTED, labelsize=9)
            for spine in axes.spines.values():
                spine.set_color("#cbd3df")
        self.output.setCurrentIndex(0)
        self.output.show()
        self.canvas.draw_idle()
        self.sync(True)

    def details(self, *tables):
        self.detail_choice.blockSignals(True)
        self.detail_choice.clear()
        for name, headers, rows in tables:
            self.detail_choice.addItem(name, (headers, rows))
        self.detail_choice.setCurrentIndex(0)
        self.detail_choice.blockSignals(False)
        self.detail_choice.setVisible(len(tables) > 1)
        self.show_detail()

    def show_detail(self):
        data = self.detail_choice.currentData()
        if data:
            headers, rows = data
            self.model.replace(rows, [(name, "") for name in headers], 0)

    def draw_correlations(self, ax, report):
        import seaborn as sns

        matrix = np.asarray(report.values, dtype=float)
        sns.heatmap(
            matrix,
            ax=ax,
            vmin=-1,
            vmax=1,
            center=0,
            cmap="vlag",
            mask=np.isnan(matrix),
            xticklabels=report.columns,
            yticklabels=report.columns,
            annot=len(report.columns) <= 10,
            fmt=".2f",
            linewidths=0.3,
        )
        ax.tick_params(axis="x", labelrotation=35)
        ax.tick_params(axis="y", labelrotation=0)
        rows = [
            (report.columns[i], report.columns[j], report.values[i][j], report.counts[i][j])
            for i in range(len(report.columns))
            for j in range(i + 1, len(report.columns))
        ]
        strongest = max(
            (row for row in rows if row[2] is not None), key=lambda row: abs(row[2]), default=None
        )
        if strongest is None:
            interpretation = (
                "Hacen falta pares válidos y valores que varíen para calcular la correlación."
            )
        else:
            first, second, value, count = strongest
            if abs(value) < 0.1:
                relationship = "muestran poca asociación con este método"
            else:
                relationship = (
                    "tienden a subir juntas"
                    if value > 0
                    else "tienden a moverse en sentidos opuestos"
                )
            interpretation = (
                f"«{first}» y «{second}» {relationship} ({value:+.2f} en {count:,} pares)."
            )
        self.status.setText(
            f"{interpretation} Cerca de ±1, mayor asociación. Cerca de 0, menor. "
            "Las celdas vacías indican datos insuficientes o constantes."
        )
        self.details(
            ("Pares de columnas", ("Primera", "Segunda", "Correlación", "Pares válidos"), rows)
        )

    def draw_anomalies(self, ax, report):
        for flag, color, title in (
            (False, ACCENT, "Dentro del umbral"),
            (True, ERROR, "Para revisar"),
        ):
            points = [(row, value) for row, value, marked in report.sample if marked == flag]
            if points:
                axes = list(zip(*points, strict=True))
                ax.scatter(*axes, color=color, s=20 if flag else 9, alpha=0.8, label=title)
        for value in set(report.limits):
            if isfinite(value):
                ax.axhline(value, color=MUTED, linestyle="--", linewidth=1)
        ax.set_xlabel("Fila del dataset", color=TEXT)
        score = report.method == "Isolation Forest"
        ax.set_ylabel("Puntaje de anomalía" if score else report.columns[0], color=TEXT)
        ax.legend(loc="best", frameon=False)
        self.status.setText(
            f"{report.method} · {report.flagged:,} marcadas · {report.evaluated:,} evaluadas "
            f"· {report.excluded:,} excluidas. El gráfico puede mostrar una muestra."
        )
        headers = ("Fila", *report.columns, *(("Puntaje",) if score else ()))
        self.details(("Hasta 200 filas marcadas", headers, report.examples))

    def draw_similarities(self, ax, report):
        labels, counts = zip(*report.histogram, strict=True)
        ax.bar(labels, counts, color=ACCENT)
        ax.set_xlabel("Puntaje de similitud", color=TEXT)
        ax.set_ylabel("Pares candidatos", color=TEXT)
        self.status.setText(
            f"{report.matches:,} pares para revisar de {report.tested:,} comparados."
        )
        self.details(
            (
                "Hasta 200 pares",
                ("Fila A", "Valor A", "Fila B", "Valor B", "Similitud"),
                report.examples,
            )
        )

    def draw_comparison(self, ax, result):
        report = result.quality
        before, after = report.before, report.after
        metrics = ("Completitud", "Unicidad", "Calidad")
        left = (before.completeness, before.uniqueness, before.score)
        right = (after.completeness, after.uniqueness, after.score)
        positions = np.arange(3)
        for values, delta, color, label in (
            (left, -0.18, MUTED, "Referencia"),
            (right, 0.18, VALID, "Activo"),
        ):
            bars = ax.bar(
                positions + delta,
                [v if v is not None else 0 for v in values],
                width=0.34,
                color=color,
                label=label,
            )
            ax.bar_label(
                bars,
                labels=[f"{value:.1f} %" if value is not None else "N/A" for value in values],
                padding=3,
                fontsize=8,
            )
        ax.set_xticks(positions, metrics)
        ax.set_ylim(0, 112)
        ax.set_ylabel("Porcentaje", color=TEXT)
        ax.legend(loc="lower center", frameon=False)
        if result.keys:
            detail = f"{result.changed:,} modificadas en columnas comparables"
        elif report.added is not None:
            detail = "Coincidencia de fila completa"
        else:
            detail = "Esquemas distintos · seleccioná claves para comparar filas"
        change = (
            f"{report.added:,} agregadas · {report.removed:,} eliminadas · "
            if report.added is not None
            else ""
        )
        self.status.setText(change + detail)
        stats = [
            ("Filas", before.rows, after.rows),
            ("Faltantes", before.missing_cells, after.missing_cells),
            ("Duplicados excedentes", before.duplicate_excess, after.duplicate_excess),
            *zip(metrics, left, right, strict=True),
        ]
        schema = [
            (
                col,
                report.schema_before.get(col),
                report.schema_after.get(col),
                before.column_missing.get(col),
                after.column_missing.get(col),
            )
            for col in dict.fromkeys([*report.schema_before, *report.schema_after])
        ]
        tables = [
            ("Indicadores", ("Métrica", "Referencia", "Activo"), stats),
            (
                "Esquema y faltantes",
                ("Columna", "Tipo anterior", "Tipo actual", "Faltantes antes", "Faltantes ahora"),
                schema,
            ),
        ]
        if result.keys:
            tables.append(("Claves con cambios", ("Estado", *result.keys), result.key_examples))
        elif report.added is not None:
            tables.extend(
                [
                    ("Filas eliminadas", tuple(report.schema_before), report.before_examples),
                    ("Filas agregadas", tuple(report.schema_after), report.after_examples),
                ]
            )
        self.details(*tables)

    def save_chart(self):
        if self.result is None:
            return
        file, _ = QFileDialog.getSaveFileName(
            self, "Guardar gráfico", "analisis.png", "PNG (*.png)"
        )
        if not file:
            return
        try:
            path = Path(file)
            if path.suffix.lower() != ".png":
                raise ValueError("Elegí un destino con extensión .png.")
            target = path.resolve()
            if target.is_relative_to(self.window.catalog.root.resolve()) or any(
                original.resolve() == target for original in self.window.catalog.protected_sources()
            ):
                raise ValueError("Elegí un destino fuera de la carpeta del catálogo.")
            self.figure.savefig(path, dpi=160)
        except (OSError, ValueError) as error:
            self.window.show_error("No se pudo guardar el gráfico", str(error))
