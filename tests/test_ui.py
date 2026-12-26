import json
import sqlite3
from contextlib import closing

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QPlainTextEdit,
)

from dataqualitylab import revision_ui, sql_ui, wrangling_ui
from dataqualitylab.analytics import dataset_comparison
from dataqualitylab.engine import ImportOptions
from dataqualitylab.filters import Condition, Filter
from dataqualitylab.monitoring_ui import MonitorDialog
from dataqualitylab.quality_ui import CodeDialog
from dataqualitylab.repository import Catalog
from dataqualitylab.session import Session
from dataqualitylab.ui import MainWindow


def test_workspace_autosave_reopens_filtered_page_and_sql_draft(qtbot, tmp_path):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Sesiones", "")
    source = tmp_path / "rows.json"
    source.write_text(json.dumps([{"id": i, "dato": "A"} for i in range(650)]), encoding="utf-8")
    first = MainWindow(catalog)
    qtbot.addWidget(first)
    first.queue_files([str(source)])
    qtbot.waitUntil(lambda: first.job is None and first.dataset is not None, timeout=15000)
    first.open_view(2)
    spec = Filter(("id",), (Condition("id", ">=", "10"),))
    first.apply_filter(spec)
    qtbot.waitUntil(lambda: first.job is None and first.active_filter == spec, timeout=15000)
    first.load_page(250)
    qtbot.waitUntil(lambda: first.job is None and first.offset == 250, timeout=15000)
    first.sql_page.editor.setPlainText("select count(*) from datos")
    qtbot.waitUntil(lambda: Session.parse(catalog.workspace(project)).offset == 250, timeout=4000)

    # Open a separate window without calling the first window's close handler.
    restored = MainWindow(Catalog(catalog.root))
    qtbot.addWidget(restored)
    qtbot.waitUntil(
        lambda: restored.job is None and restored.model.rowCount() == 250, timeout=15000
    )
    assert restored.tabs.tabText(restored.tabs.currentIndex()) == "Explorador"
    assert restored.active_filter == spec
    assert restored.visible_rows == 640 and restored.offset == 250
    assert restored.model.rows[0] == (260,)
    assert restored.sql_page.editor.toPlainText() == "select count(*) from datos"


def test_monitor_ui_creates_run_and_acknowledges_alert(qtbot, tmp_path):
    source = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("CREATE TABLE ventas (id INTEGER PRIMARY KEY, importe REAL)")
        db.execute("INSERT INTO ventas VALUES (1,10),(2,12)")
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Monitoreo", "")
    window = MainWindow(catalog)
    qtbot.addWidget(window)
    window.show()
    page = window.monitor_page
    window.open_view(window.tabs.indexOf(page))
    dialog = MonitorDialog(None, None, page)
    qtbot.addWidget(dialog)
    dialog.name.setText("Ventas")
    dialog.file.setText(str(source))
    dialog.table.setText("ventas")
    dialog.enabled.setChecked(False)
    key = page.store.save(project, dialog.definition())
    page.refresh(key)
    qtbot.mouseClick(page.run, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and len(page.runs) == 1, timeout=15000)
    assert "2 filas" in page.metrics.text()
    assert page.view.isEnabled() and page.chart.isEnabled()
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE ventas SET importe=importe+150")
    qtbot.mouseClick(page.run, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and len(page.runs) == 2, timeout=15000)
    assert page.tabs.tabText(1) == "Alertas (1)"
    page.tabs.setCurrentIndex(1)
    assert "importe" in page.message.text()
    qtbot.mouseClick(page.ack, Qt.MouseButton.LeftButton)
    assert page.store.unread(key) == 0
    assert "Revisada" in page.inbox.item(0).text()


def test_import_and_navigate_via_window(qtbot, tmp_path):
    catalog = Catalog(tmp_path / "library")
    catalog.save_project("Proyecto de prueba", "")
    source = tmp_path / "data.json"
    source.write_text(json.dumps([{"id": i} for i in range(251)]), encoding="utf-8")
    window = MainWindow(catalog)
    qtbot.addWidget(window)
    window.show()
    window.tabs.setCurrentIndex(2)
    window.queue_files([str(source)])
    qtbot.waitUntil(lambda: window.job is None and window.model.rowCount() == 250, timeout=10000)
    assert window.tabs.currentWidget() is window.dashboard_page
    window.tabs.setCurrentIndex(2)
    assert window.next.isEnabled()
    qtbot.mouseClick(window.next, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and window.model.rowCount() == 1, timeout=10000)
    assert window.model.data(window.model.index(0, 0)) == "250"
    assert not window.next.isEnabled()
    qtbot.mouseClick(window.previous, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and window.model.rowCount() == 250, timeout=10000)


def test_dashboard_profile_filter_and_cleaning_workflow(qtbot, tmp_path, monkeypatch):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Ventas", "")
    source = tmp_path / "ventas.json"
    source.write_text(
        json.dumps([{"id": 1, "total": 2}, {"id": 2, "total": None}, {"id": 3, "total": 4}]),
        encoding="utf-8",
    )
    window = MainWindow(catalog)
    qtbot.addWidget(window)
    window.show()
    window.queue_files([str(source)])
    qtbot.waitUntil(
        lambda: window.job is None and window.dashboard_report is not None, timeout=10000
    )
    assert window.dashboard_page.cards["Celdas faltantes"].text().startswith("1 ")
    window.tabs.setCurrentWidget(window.profile_page)
    qtbot.waitUntil(lambda: window.job is None, timeout=10000)
    window.profile_page.columns.setCurrentText("total")
    qtbot.waitUntil(lambda: window.job is None, timeout=10000)
    assert window.profile_page.histogram.isVisible()
    qtbot.mouseClick(window.profile_page.calculate, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None, timeout=10000)
    assert window.profile_page.result.text() == "SUM(total) = 6"

    window.tabs.setCurrentIndex(2)

    def select_filter():
        dialog = QApplication.activeModalWidget()
        dialog.projection.item(0).setCheckState(Qt.CheckState.Unchecked)
        dialog.add_rule(Condition("total", "Es faltante"))
        dialog.accept()

    QTimer.singleShot(0, select_filter)
    qtbot.mouseClick(window.filter_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None, timeout=10000)
    assert window.model.schema == [("total", "Int64")]
    assert window.model.rows == [(None,)]

    def copy_script(dialog):
        dialog.tabs.setCurrentIndex(1)
        dialog.copy()
        return 1

    monkeypatch.setattr(CodeDialog, "exec", copy_script)
    qtbot.mouseClick(window.code_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "resultado = df.loc" in QApplication.clipboard().text(), timeout=10000)

    window.tabs.setCurrentWidget(window.dashboard_page)

    def choose_fill():
        dialog = QApplication.activeModalWidget()
        dialog.column.setCurrentText("total")
        dialog.value.setText("0")
        dialog.actions.button(QDialogButtonBox.StandardButton.Ok).click()

    def confirm_fill(parent, title, message, *_):
        assert "actualizará 1 fila" in message
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm_fill)
    QTimer.singleShot(0, choose_fill)
    qtbot.mouseClick(window.dashboard_page.clean, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: (
            window.job is None
            and len(catalog.datasets(project)) == 2
            and window.dashboard_report is not None
        ),
        timeout=10000,
    )
    assert window.dashboard_report.missing_cells == 0


def test_edit_undo_redo_compare_and_export_from_window(qtbot, tmp_path, monkeypatch):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Ventas", "")
    source = tmp_path / "ventas.json"
    source.write_text('[{"id":"001","total":3},{"id":"002","total":4}]', encoding="utf-8")
    window = MainWindow(catalog)
    qtbot.addWidget(window)
    window.show()
    window.queue_files([str(source)])
    qtbot.waitUntil(
        lambda: window.job is None and window.dashboard_report is not None, timeout=10000
    )
    original = window.dataset["id"]
    window.tabs.setCurrentIndex(2)
    index = window.model.index(1, 1)
    window.table.setCurrentIndex(index)

    def fill_dialog():
        dialog = QApplication.activeModalWidget()
        dialog.findChild(QPlainTextEdit).setPlainText("8")
        dialog.accept()

    QTimer.singleShot(0, fill_dialog)
    window.table.doubleClicked.emit(index)
    qtbot.waitUntil(lambda: window.job is None and window.dataset["id"] != original, timeout=10000)
    revised = window.dataset["id"]
    assert window.model.rows == [("001", 3), ("002", 8)]

    window.revisions.undo_action.trigger()
    qtbot.waitUntil(lambda: window.job is None and window.dataset["id"] == original, timeout=10000)
    assert window.model.rows[-1] == ("002", 4)
    window.revisions.redo_action.trigger()
    qtbot.waitUntil(lambda: window.job is None and window.dataset["id"] == revised, timeout=10000)
    assert catalog.active_dataset(project) == revised

    comparisons = []
    monkeypatch.setattr(window.revisions, "pick_version", lambda _, options, *__: options[0])
    monkeypatch.setattr(revision_ui, "notice", lambda *args, **kwargs: comparisons.append(args))
    window.revisions.compare_action.trigger()
    qtbot.waitUntil(lambda: window.job is None and bool(comparisons), timeout=10000)
    assert comparisons[0][3][-1][2] == [("002", 8)]

    exported = tmp_path / "desde_interfaz.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(exported), "CSV (*.csv)"))
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    qtbot.mouseClick(window.revisions.export_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and exported.is_file(), timeout=10000)
    assert exported.read_text(encoding="utf-8-sig").splitlines() == ["id,total", "001,3", "002,8"]


def test_join_then_sql_and_export_from_window(qtbot, tmp_path, monkeypatch):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Ventas", "")
    sales = tmp_path / "ventas.json"
    clients = tmp_path / "clientes.json"
    sales.write_text('[{"id":1,"total":8},{"id":2,"total":4}]', encoding="utf-8")
    clients.write_text('[{"id":1,"nombre":"Ana"},{"id":2,"nombre":"Pablo"}]', encoding="utf-8")
    window = MainWindow(catalog)
    qtbot.addWidget(window)
    window.show()
    window.queue_files([str(sales), str(clients)])
    qtbot.waitUntil(
        lambda: window.job is None and window.dashboard_report is not None, timeout=15000
    )

    selected = next(
        item["id"] for item in catalog.datasets(project) if item["name"] == "ventas.json"
    )
    window.select_version(selected)
    qtbot.waitUntil(lambda: window.job is None, timeout=15000)
    dialogs = []
    monkeypatch.setattr(
        wrangling_ui, "notice", lambda *args, **kwargs: dialogs.append(args) or True
    )

    def accept_join():
        dialog = QApplication.activeModalWidget()
        dialog.title.setText("Ventas y clientes")
        dialog.accept()

    QTimer.singleShot(0, accept_join)
    window.wrangling.button.menu().actions()[0].trigger()
    qtbot.waitUntil(
        lambda: window.job is None and window.dataset["name"] == "Ventas y clientes",
        timeout=15000,
    )
    assert "Cardinalidad 1:1" in dialogs[0][2]
    assert window.model.rows == [(1, 8, "Ana"), (2, 4, "Pablo")]

    sql = window.sql_page
    window.tabs.setCurrentWidget(sql)
    sql.editor.setPlainText("SELECT nombre, total FROM datos WHERE total > 5")
    qtbot.mouseClick(sql.run, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and sql.result is not None, timeout=15000)
    assert sql.model.rows == [("Ana", 8)]

    output = tmp_path / "resultado.csv"
    monkeypatch.setattr(sql_ui, "export_destination", lambda *_: output)
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    qtbot.mouseClick(sql.export_result, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and output.is_file(), timeout=10000)
    assert output.read_text(encoding="utf-8-sig").splitlines() == ["nombre,total", "Ana,8"]
    monkeypatch.setattr(
        QInputDialog, "getText", lambda *args, **kwargs: ("Resultado del editor", True)
    )
    qtbot.mouseClick(sql.save_result, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: window.job is None and window.dataset["name"] == "Resultado del editor",
        timeout=10000,
    )
    assert window.model.rows == [("Ana", 8)]


def test_advanced_analysis_draws_and_exports_chart(qtbot, tmp_path, monkeypatch):
    catalog = Catalog(tmp_path / "library")
    catalog.save_project("Análisis avanzado", "")
    source = tmp_path / "numeros.json"
    source.write_text(
        '[{"id":11,"x":1,"y":2},{"id":12,"x":2,"y":4},{"id":13,"x":3,"y":6}]',
        encoding="utf-8",
    )
    window = MainWindow(catalog)
    qtbot.addWidget(window)
    window.show()
    window.queue_files([str(source)])
    qtbot.waitUntil(lambda: window.job is None and window.dataset is not None, timeout=15000)
    page = window.analysis_page
    window.tabs.setCurrentWidget(page)
    qtbot.mouseClick(window.analyze, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and page.result is not None, timeout=20000)
    assert page.output.isVisible()
    assert page.result.columns == ("x", "y")
    assert page.result.values[0][1] == 1
    assert page.model.rows[0][-1] == 3
    assert page.figure.axes
    assert "suelen subir" in page.guidance.text()
    assert "tienden a subir juntas" in page.status.text()
    assert "cuántos pares" in page.chart_help.text()
    output = tmp_path / "correlacion.png"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(output), "PNG (*.png)"))
    qtbot.mouseClick(page.save, Qt.MouseButton.LeftButton)
    assert output.read_bytes().startswith(b"\x89PNG\r\n")

    page.mode.setCurrentIndex(1)
    assert "50 % central" in page.method_help.text()
    qtbot.mouseClick(window.analyze, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and page.result is not None, timeout=20000)
    assert page.result.columns == ("x",)
    assert "fuera de las líneas punteadas" in page.chart_help.text()
    assert "0 de 3" in page.status.text()
    page.model_method.setCurrentText("Isolation Forest")
    assert page.factor.maximum() == 50
    assert "combinaciones poco habituales" in page.method_help.text()

    page.mode.setCurrentIndex(3)
    path = window.dataset_path()
    schema = dict(json.loads(window.dataset["schema"]))
    comparison = dataset_comparison(path, path, (schema, schema))
    page.draw(page.draw_comparison, comparison)
    assert "Compará cada par" in page.chart_help.text()
    page.canvas.draw()
    axes = page.figure.axes[0]
    assert axes.get_legend() is None
    legend = page.figure.legends[0]
    assert legend.get_window_extent().ymin >= axes.get_tightbbox().ymax
    assert page.detail_choice.findText("Data drift") >= 0
    assert page.detail_choice.findText("Schema drift") >= 0

    dialogs = {}

    def capture_dialog(title, explanation, draw):
        figure = type(page.figure)()
        axes = figure.subplots()
        draw(axes)
        dialogs[title] = axes

    monkeypatch.setattr(window, "analysis_dialog", capture_dialog)
    page.result = comparison
    page.show_drift_chart()
    assert len(dialogs["Cambios de distribución"].patches) == 3

    window.show_score_history()
    qtbot.waitUntil(lambda: "Historial del DQ score" in dialogs, timeout=15000)
    assert dialogs["Historial del DQ score"].lines[0].get_ydata().tolist() == [100]
    window.show_provenance()
    qtbot.waitUntil(lambda: "Grafo de origen" in dialogs, timeout=15000)
    assert "DQ 100" in dialogs["Grafo de origen"].texts[0].get_text()


def test_sql_names_are_readable_renamable_and_restored(qtbot, tmp_path, monkeypatch):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("SQL legible", "")
    first = tmp_path / "Ventas 2026.csv"
    second = tmp_path / "Comercios.csv"
    first.write_text("id,importe\n1,500\n", encoding="utf-8")
    second.write_text("id,nombre\n1,Ana\n", encoding="utf-8")
    window = MainWindow(catalog)
    monkeypatch.setattr(window, "import_options", lambda *_: ImportOptions())
    monkeypatch.setattr(window, "show_error", lambda title, error: pytest.fail(f"{title}: {error}"))
    qtbot.addWidget(window)
    window.show()
    window.queue_files([str(first), str(second)])
    qtbot.waitUntil(
        lambda: window.job is None and len(catalog.datasets(project)) == 2, timeout=20000
    )
    sql = window.sql_page
    sales = next(row["id"] for row in catalog.datasets(project) if row["name"] == first.name)
    window.select_version(sales)
    qtbot.waitUntil(lambda: window.job is None, timeout=15000)
    window.tabs.setCurrentWidget(sql)
    assert sql.tables.count() == 2
    assert 'FROM "ventas_2026"' in sql.editor.toPlainText()
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("mis_ventas", True))
    qtbot.mouseClick(sql.rename, Qt.MouseButton.LeftButton)
    assert catalog.sql_table_names(project) == {sales: "mis_ventas"}
    assert 'FROM "mis_ventas"' in sql.editor.toPlainText()
    sql.editor.setPlainText("SELECT nombre, importe FROM comercios JOIN mis_ventas USING (id)")
    qtbot.mouseClick(sql.run, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and sql.result is not None, timeout=20000)
    assert sql.model.rows == [("Ana", "500")]
    window.persist_session()
    restored = MainWindow(Catalog(catalog.root))
    qtbot.addWidget(restored)
    assert restored.sql_page.table_names[sales] == "mis_ventas"
    assert restored.sql_page.editor.toPlainText() == sql.editor.toPlainText()

    window.tabs.setCurrentWidget(window.help_page)
    assert "Cambiar nombre SQL" in window.help_page.reader.toPlainText()
    window.help_page.topics.setCurrentText("Manual técnico")
    assert "Nombres SQL y documentación integrada" in window.help_page.reader.toPlainText()
    window.help_page.back.click()
    assert window.help_page.topics.currentText() == "Guía de uso"


def test_pipeline_configure_run_and_import_result(qtbot, tmp_path):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Pipelines", "")
    source = tmp_path / "entrada.csv"
    source.write_text("id,total\n001,10\n002,20\n", encoding="utf-8")
    window = MainWindow(catalog)
    qtbot.addWidget(window)
    window.show()
    page = window.pipeline_page
    window.tabs.setCurrentWidget(page)

    def configure():
        dialog = QApplication.activeModalWidget()
        dialog.name.setText("Ventas")
        dialog.set_source(str(source))
        dialog.accept()

    QTimer.singleShot(0, configure)
    qtbot.mouseClick(page.create, Qt.MouseButton.LeftButton)
    assert page.pipelines.currentText() == "Ventas"
    qtbot.mouseClick(page.run, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and page.result.isEnabled(), timeout=15000)
    assert page.report.isEnabled()
    assert page.store.runs(page.pipelines.currentData())[0]["status"] == "success"
    qtbot.mouseClick(page.result, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.job is None and bool(catalog.datasets(project)), timeout=15000)
    assert window.model.rows == [("001", "10"), ("002", "20")]
