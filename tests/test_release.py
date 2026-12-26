import json
from pathlib import Path

from dataqualitylab.analytics import dataset_comparison
from dataqualitylab.monitoring import Monitoring
from dataqualitylab.observability import Monitor
from dataqualitylab.release_check import smoke
from dataqualitylab.repository import Catalog

ROOT = Path(__file__).resolve().parent.parent
DEMOS = ROOT / "examples" / "datasets"


def test_release_smoke_runs_against_shipped_examples(capsys):
    assert smoke(ROOT) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["version"], result["status"], result["xlsx_rows"]) == ("1.0.0", "ok", 65)


def test_comparison_example_matches_documented_counts():
    schema = {
        "venta_id": "Int64",
        "cliente_id": "Int64",
        "fecha": "String",
        "region": "String",
        "unidades": "Int64",
        "importe": "Float64",
        "correo": "String",
    }
    result = dataset_comparison(
        DEMOS / "ventas_referencia.parquet",
        DEMOS / "ventas_actual.parquet",
        (schema, schema),
        ("venta_id",),
    )
    assert (result.quality.added, result.quality.removed, result.changed) == (1, 1, 1)


def test_monitoring_example_produces_documented_alerts(tmp_path):
    watched = tmp_path / "monitor.sqlite"
    watched.write_bytes((DEMOS / "monitoreo_base.sqlite").read_bytes())
    catalog = Catalog(tmp_path / "catalog")
    project = catalog.save_project("Datos ficticios", "")
    store = Monitoring(catalog)
    key = store.save(project, Monitor("Demo", "sqlite", "ventas_monitor", file=str(watched)))
    first = store.run_claim(store.claim(key, manual=True))
    assert first[1:] == ("success", 0)
    watched.write_bytes((DEMOS / "monitoreo_cambio.sqlite").read_bytes())
    store.run_claim(store.claim(key, manual=True))
    result = store.runs(key)[0]
    assert json.loads(result["metrics"])["rows"] == 16
    assert json.loads(result["changes"])["added"] == ["canal"]
    assert {row["kind"] for row in store.alerts(key)} == {"esquema", "volumen", "distribución"}
