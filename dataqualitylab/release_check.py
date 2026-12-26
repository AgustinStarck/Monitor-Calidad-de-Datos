"""Checks that run inside the distributed executable on synthetic fixtures."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dataqualitylab import __version__


def smoke(root: Path):
    import psycopg
    from PySide6.QtCore import qVersion

    from dataqualitylab.analytics import anomalies
    from dataqualitylab.engine import ImportOptions, import_dataset, query_page
    from dataqualitylab.filters import Condition, Filter, export_code, filter_page
    from dataqualitylab.monitoring import Monitoring
    from dataqualitylab.observability import Monitor
    from dataqualitylab.quality import dashboard
    from dataqualitylab.repository import Catalog
    from dataqualitylab.sql_queries import Source, _read_select, run_query

    demos = root / "examples" / "datasets"
    with TemporaryDirectory(prefix="dql-release-") as work:
        directory = Path(work)
        catalog = Catalog(directory / "catalog")
        project = catalog.save_project("Validación del paquete", "")
        options = ImportOptions(sheet="Ventas")
        excel = import_dataset(catalog, project, demos / "operaciones.xlsx", options)
        parquet = catalog.parquet(excel)
        result = dashboard(parquet)
        if result.rows != 65 or result.duplicate_excess != 1:
            raise RuntimeError("Falló la lectura o el perfil del XLSX de demostración.")
        spec = Filter(("venta_id",), (Condition("venta_id", "=", "12"),))
        code = export_code(parquet, spec, {"sheet": "Ventas"}, original_suffix=".xlsx")
        compile(code.duckdb, "filtro.py", "exec")
        if "excel_frame" not in code.duckdb or filter_page(parquet, spec, 0, 10)[0] != [(12,)]:
            raise RuntimeError("La exportación del filtro no reprodujo el resultado.")
        _read_select("SELECT 1 AS total", "postgres")
        if psycopg.pq.version() < 1:
            raise RuntimeError("libpq no está disponible.")
        sqlite = demos / "monitoreo_base.sqlite"
        sql = run_query(
            catalog,
            Source("sqlite", sqlite),
            "SELECT count(*) AS total FROM ventas_monitor",
            directory,
        )
        if query_page(sql.path, 0, 10) != [(10,)]:
            raise RuntimeError("La consulta SQLite empaquetada devolvió un resultado inesperado.")
        store = Monitoring(catalog)
        key = store.save(project, Monitor("Demo", "sqlite", "ventas_monitor", file=str(sqlite)))
        if store.run_claim(store.claim(key, manual=True))[1] != "success":
            raise RuntimeError("Falló la observación SQLite.")
        model = anomalies(parquet, ("importe",), "Isolation Forest", 5)
        if 12 not in {row[0] for row in model.examples}:
            raise RuntimeError("Isolation Forest no detectó el caso sintético.")
    print(
        json.dumps(
            {
                "version": __version__,
                "qt": qVersion(),
                "libpq": psycopg.pq.version(),
                "xlsx_rows": result.rows,
                "sqlite_rows": 10,
                "status": "ok",
            }
        )
    )
    return 0


def verify_launch(report: Path, root: Path):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from dataqualitylab.repository import Catalog
    from dataqualitylab.ui import MainWindow

    app = QApplication([])
    app.setApplicationName("Data Quality Lab")
    app.setStyle("Fusion")
    payload = {"version": __version__, "platform": app.platformName(), "status": "error"}
    with TemporaryDirectory(prefix="dql-gui-") as work:
        catalog = Catalog(Path(work))
        catalog.save_project("Demostración", "")
        window = MainWindow(catalog)
        window.show()
        window.queue_files([str(root / "examples" / "datasets" / "clientes.json")])
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(lambda: app.exit(1))
        timeout.start(30000)
        poll = QTimer()
        poll.setInterval(40)

        def verify():
            if window.job is not None or window.dashboard_report is None:
                return
            poll.stop()
            from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
            from matplotlib.figure import Figure

            figure = Figure()
            canvas = FigureCanvasQTAgg(figure)
            figure.subplots().plot([0, 1], [0, 1])
            canvas.draw()
            rows = window.dashboard_report.rows
            window.tabs.setCurrentWidget(window.help_page)
            help_loaded = (
                "Cambiar nombre SQL" in window.help_page.reader.toPlainText()
                and window.help_page.isVisible()
            )
            sql_default = 'FROM "clientes"' in window.sql_page.default_query()
            payload.update(
                rows=rows,
                help_loaded=help_loaded,
                sql_default=sql_default,
                status="ok" if rows == 12 and help_loaded and sql_default else "error",
            )
            window.close()
            app.exit(0 if payload["status"] == "ok" else 1)

        poll.timeout.connect(verify)
        poll.start()
        status = app.exec()
    report.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    return status
