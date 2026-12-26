import json
import subprocess
import sys
from dataclasses import asdict
from time import time

import duckdb
import pytest

from dataqualitylab.automation import Automation
from dataqualitylab.engine import ImportOptions, query_page, write_parquet
from dataqualitylab.pipelines import Pipeline, export_pipeline
from dataqualitylab.repository import Catalog


@pytest.fixture
def setup_pipeline(tmp_path):
    file = tmp_path / "ventas.csv"
    file.write_text("id,zona,total\n1,N,5\n1,N,5\n2,N,\n3,S,7\n4,S,1\n", encoding="utf-8")
    config = asdict(ImportOptions(preserve_text=False))
    steps = (
        {"kind": "fill", "columns": ["total"], "value": "6"},
        {"kind": "distinct", "columns": ["id"]},
        {
            "kind": "filter",
            "columns": ["id", "zona", "total"],
            "conditions": [{"column": "total", "operator": ">", "value": "2"}],
        },
        {
            "kind": "group",
            "columns": ["zona"],
            "function": "SUM",
            "column": "total",
            "name": "resultado",
        },
    )
    return file, Pipeline("<Ventas>", str(file), config, steps, 10, True)


def test_pipeline_runs_and_exports_same_result(tmp_path, setup_pipeline):
    file, pipeline = setup_pipeline
    assert Pipeline.from_json(pipeline.to_json()) == pipeline
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Proyecto", "")
    automation = Automation(catalog)
    key = automation.save(project, pipeline)
    assert Automation(Catalog(catalog.root)).list(project)[0]["id"] == key
    run, status = automation.run_claim(automation.claim(key, manual=True))
    assert status == "success", automation.runs(key)[0]["detail"]
    folder = automation.directory(run)
    expected = [("N", 11), ("S", 7)]
    assert query_page(folder / "resultado.parquet", 0, 10) == expected
    report = json.loads((folder / "informe.json").read_text(encoding="utf-8"))
    assert [step["rows"] for step in report["steps"]] == [5, 4, 3, 2]
    assert report["missing"] == 0
    assert "&lt;Ventas&gt;" in (folder / "informe.html").read_text(encoding="utf-8")
    python, sql = export_pipeline(pipeline)
    script = tmp_path / "pipeline.py"
    script.write_text(python, encoding="utf-8")
    external = tmp_path / "external.parquet"
    subprocess.run(
        [sys.executable, "-I", str(script), "-o", str(external)],
        cwd=tmp_path.parent,
        capture_output=True,
        check=True,
        timeout=40,
    )
    assert query_page(external, 0, 10) == expected
    parquet = tmp_path / "entrada.parquet"
    write_parquet(file, parquet, ImportOptions(**pipeline.options))
    sql = sql.replace("'entrada.parquet'", "'" + parquet.as_posix() + "'")
    with duckdb.connect() as db:
        assert db.execute(sql).fetchall() == expected


def test_watches_new_file(tmp_path, setup_pipeline):
    _, previous = setup_pipeline
    source = tmp_path / "new.csv"
    pipeline = Pipeline("Recepción", str(source), previous.options, (), watch_file=True)
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Proyecto", "")
    config = Automation(catalog)
    key = config.save(project, pipeline)
    assert config.claim(key) is None
    source.write_text("id\n101\n", encoding="utf-8")
    assert config.claim(key) is None
    assert config.run_claim(config.claim(key))[1] == "success"
    assert config.claim(key) is None


def test_schedule_and_file_change_only_execute_once(tmp_path, setup_pipeline):
    file, pipeline = setup_pipeline
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Proyecto", "")
    config = Automation(catalog)
    key = config.save(project, pipeline)
    now = time()
    assert config.claim(key, now=now) is None
    file.write_text("id,zona,total\n1,O,15\n2,O,11\n", encoding="utf-8")
    assert config.claim(key, now=now + 1) is None
    claim = config.claim(key, now=now + 2)
    assert claim is not None
    with pytest.raises(ValueError, match="en curso"):
        Automation(catalog).claim(key, manual=True)
    assert config.run_claim(claim)[1] == "success"
    assert config.claim(key, now=now + 3) is None
    due = config.claim(key, now=now + 601)
    assert config.run_claim(due)[1] == "success"
    assert config.claim(key, now=now + 602) is None
    assert {row["trigger"] for row in config.runs(key)} == {"archivo", "programado"}


def test_failed_pipeline_records_error_without_partial_outputs(tmp_path, setup_pipeline):
    _, pipeline = setup_pipeline
    broken = Pipeline(
        "Roto",
        pipeline.source,
        pipeline.options,
        ({"kind": "drop_missing", "columns": ["no_existe"]},),
    )
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Proyecto", "")
    config = Automation(catalog)
    key = config.save(project, broken)
    run, status = config.run_claim(config.claim(key, manual=True))
    assert status == "error"
    assert "Paso 1" in config.runs(key)[0]["detail"]
    assert not (config.directory(run) / "resultado.parquet").exists()


def test_headless_cli_runs_without_qt(tmp_path, setup_pipeline):
    _, pipeline = setup_pipeline
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Proyecto", "")
    config = Automation(catalog)
    key = config.save(project, pipeline)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "dataqualitylab.automation",
            "--root",
            str(catalog.root),
            "run",
            key,
        ],
        capture_output=True,
        check=True,
        timeout=45,
    )
    assert config.runs(key)[0]["status"] == "success"
