import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from time import time

import pytest

from dataqualitylab.monitoring import Monitoring
from dataqualitylab.observability import Monitor, _distance, _distribution, snapshot
from dataqualitylab.repository import Catalog


@pytest.fixture
def source(tmp_path):
    file = tmp_path / "Origen #1.sqlite"
    with closing(sqlite3.connect(file)) as db, db:
        db.execute(
            'CREATE TABLE "hechos de ventas" (id INTEGER PRIMARY KEY, importe REAL, categoria TEXT)'
        )
        db.executemany(
            'INSERT INTO "hechos de ventas" VALUES (?, ?, ?)',
            [(i, float(i), "contrato") for i in range(1, 11)],
        )
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Observabilidad", "")
    config = Monitor("Ventas", "sqlite", "hechos de ventas", file=str(file), interval_minutes=5)
    return file, catalog, project, config


def test_sqlite_monitor_persists_metrics_and_detects_both_kinds_of_drift(source):
    path, catalog, project, config = source
    engine = Monitoring(catalog)
    key = engine.save(project, config)
    first, status, alerts = engine.run_claim(engine.claim(key, manual=True))
    assert (status, alerts) == ("success", 0)
    baseline = json.loads(engine.runs(key)[0]["metrics"])
    assert baseline["rows"] == baseline["sample"] == 10
    assert baseline["uniqueness"] == baseline["completeness"] == 100
    assert baseline["schema"][0]["key"] == 1
    assert "contrato" not in engine.runs(key)[0]["metrics"]

    with closing(sqlite3.connect(path)) as db, db:
        db.execute('ALTER TABLE "hechos de ventas" ADD COLUMN referencia TEXT')
        db.execute('UPDATE "hechos de ventas" SET importe=importe+200, categoria=?', ("venta",))
        db.executemany(
            'INSERT INTO "hechos de ventas" VALUES (?,?,?,NULL)',
            [(i, float(i + 200), "venta") for i in range(11, 21)],
        )
    changed, status, amount = engine.run_claim(engine.claim(key, manual=True))
    assert status == "success" and amount == 5
    assert changed != first
    reopened = Monitoring(Catalog(catalog.root))
    run = reopened.runs(key)[0]
    diff, metrics = json.loads(run["changes"]), json.loads(run["metrics"])
    assert diff["added"] == ["referencia"]
    assert diff["distances"]["importe"] > 0.9
    assert diff["distances"]["categoria"] == pytest.approx(1.0)
    assert (metrics["rows"], metrics["missing"]) == (20, 20)
    assert {row["kind"] for row in reopened.alerts(key)} == {
        "esquema",
        "distribución",
        "volumen",
        "faltantes",
    }
    alert = reopened.alerts(key)[0]
    reopened.acknowledge(key, alert["id"])
    assert reopened.unread(key) == amount - 1

    later = reopened.run_claim(reopened.claim(key, manual=True))
    assert later[2] == 0


def test_schedule_serializes_claims_and_tracks_new_baselines(source):
    _, catalog, project, config = source
    store = Monitoring(catalog)
    key = store.save(project, config, now=100)
    assert store.claim(key, now=399) is None
    claim = store.claim(key, now=400)
    assert claim
    assert Monitoring(catalog).claim(key, now=999) is None
    with pytest.raises(ValueError, match="en curso"):
        store.claim(key, manual=True)
    assert store.run_claim(claim)[1] == "success"
    assert store.runs(key)[0]["trigger"] == "programado"
    assert store.claim(key, now=699) is None
    store.save(project, replace(config, sample_size=4, enabled=False), key, now=701)
    assert store.claim(key, now=2000) is None
    assert store.run_claim(store.claim(key, manual=True))[2] == 0
    latest = store.runs(key)[0]
    assert latest["generation"] == 2
    assert json.loads(latest["metrics"])["uniqueness"] is None


def test_failed_reads_alert_once_and_recovery_is_registered(source):
    file, catalog, project, config = source
    store = Monitoring(catalog)
    key = store.save(project, config)
    assert store.run_claim(store.claim(key, manual=True))[1] == "success"
    held = file.with_suffix(".held")
    file.rename(held)
    assert store.run_claim(store.claim(key, manual=True))[1:] == ("error", 1)
    assert store.run_claim(store.claim(key, manual=True))[1:] == ("error", 0)
    held.rename(file)
    assert store.run_claim(store.claim(key, manual=True))[1:] == ("success", 1)
    assert {row["kind"] for row in store.alerts(key)} == {"origen", "recuperación"}


def test_empty_schema_and_removed_column_are_detected(source):
    path, catalog, project, config = source
    store = Monitoring(catalog)
    key = store.save(project, config)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('DELETE FROM "hechos de ventas"')
    assert store.run_claim(store.claim(key, manual=True))[1] == "success"
    first = json.loads(store.runs(key)[0]["metrics"])
    assert first["rows"] == 0 and first["completeness"] is None
    assert first["schema"][1]["type"] == "REAL"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('ALTER TABLE "hechos de ventas" DROP COLUMN categoria')
    assert store.run_claim(store.claim(key, manual=True))[1:] == ("success", 1)
    assert json.loads(store.runs(key)[0]["changes"])["removed"] == ["categoria"]


def test_sample_is_reproducible_and_keeps_exact_counts(source):
    _, _, _, config = source
    spec = replace(config, sample_size=4)
    before, after = snapshot(spec), snapshot(spec)
    assert before["distributions"] == after["distributions"]
    assert before["rows"] == 10 and before["sample"] == 4
    assert before["completeness"] == 100 and before["uniqueness"] is None


def test_numeric_distance_preserves_discrete_values():
    assert _distance(_distribution([0, 1]), _distribution([0, 0])) == pytest.approx(0.5, abs=0.01)


def test_headless_tick_persists_scheduled_result(source):
    _, catalog, project, config = source
    store = Monitoring(catalog)
    key = store.save(project, config, now=time() - 600)
    subprocess.run(
        [sys.executable, "-m", "dataqualitylab.monitoring", "--root", str(catalog.root), "tick"],
        check=True,
        timeout=30,
        capture_output=True,
    )
    assert store.runs(key)[0]["status"] == "success"
    assert store.runs(key)[0]["trigger"] == "programado"
