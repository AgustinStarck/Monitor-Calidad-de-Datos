import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from time import monotonic, sleep

import duckdb
import polars as pl
import psycopg
import pytest

from dataqualitylab.engine import ImportOptions, import_dataset, query_page
from dataqualitylab.filters import Condition, Filter, export_code, filter_page
from dataqualitylab.monitoring import Monitoring
from dataqualitylab.observability import Monitor
from dataqualitylab.repository import Catalog
from dataqualitylab.sql_queries import (
    CancelQuery,
    Postgres,
    QueryCancelled,
    Source,
    _read_select,
    available_tables,
    project_aliases,
    run_query,
    save_query_result,
)


@pytest.fixture
def library(tmp_path):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("SQL", "")
    path = tmp_path / "sales.json"
    path.write_text('[{"id":1,"amount":18},{"id":2,"amount":5}]', encoding="utf-8")
    dataset = import_dataset(catalog, project, path, ImportOptions())
    return catalog, project, dataset


def test_duckdb_queries_and_saves_project_dataset(tmp_path, library):
    catalog, project, dataset = library
    aliases = project_aliases({dataset: {}}, dataset)
    query = "WITH t AS (SELECT * FROM datos) SELECT sum(amount) AS total FROM t"
    result = run_query(catalog, Source("duckdb"), query, tmp_path, aliases=aliases)
    assert result.rows == 1 and query_page(result.path, 0, 10) == [(23,)]
    saved = save_query_result(catalog, project, result, "Total")
    result.path.unlink()
    assert query_page(catalog.parquet(saved), 0, 10) == [(23,)]
    info = next(row for row in catalog.datasets(project) if row["id"] == saved)
    assert json.loads(info["options"])["operation"]["query"] == query
    plan = run_query(catalog, Source("duckdb"), query, tmp_path, aliases=aliases, explain=True)
    assert plan.explained and plan.rows > 0


def test_duckdb_only_exposes_selected_parquet(tmp_path, library):
    catalog, _, dataset = library
    unregistered = tmp_path / "unregistered.csv"
    unregistered.write_text("id\n1\n", encoding="utf-8")
    with pytest.raises(duckdb.Error):
        run_query(
            catalog,
            Source("duckdb"),
            f"SELECT * FROM read_csv('{unregistered.as_posix()}')",
            tmp_path,
        )
    with pytest.raises(ValueError, match="solo lectura"):
        run_query(catalog, Source("duckdb"), "SELECT 1; SELECT 2", tmp_path)
    with pytest.raises(ValueError, match="solo lectura"):
        run_query(catalog, Source("duckdb"), "CREATE TABLE x AS SELECT 1", tmp_path)
    token = CancelQuery()
    token.cancel()
    with pytest.raises(QueryCancelled):
        run_query(
            catalog,
            Source("duckdb"),
            "SELECT 1",
            tmp_path,
            aliases={"datos": dataset},
            cancel=token,
        )


def test_sqlite_readonly_database_and_compatible_values(tmp_path, library):
    catalog, project, _ = library
    path = tmp_path / "datos # prueba.sqlite"
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE "ventas locales" (item INTEGER, importe NUMERIC)')
        db.executemany('INSERT INTO "ventas locales" VALUES (?, ?)', [(1, 7), (2, "no aplica")])
    source = Source("sqlite", path)
    assert available_tables(source) == ['"ventas locales"']
    result = run_query(catalog, source, 'SELECT * FROM "ventas locales" ORDER BY item', tmp_path)
    assert query_page(result.path, 0, 10) == [(1, "7"), (2, "no aplica")]
    saved = save_query_result(catalog, project, result, "Ventas SQLite")
    assert query_page(catalog.parquet(saved), 0, 10) == [(1, "7"), (2, "no aplica")]
    with pytest.raises(sqlite3.DatabaseError):
        run_query(catalog, source, 'DELETE FROM "ventas locales"', tmp_path)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT count(*) FROM "ventas locales"').fetchone() == (2,)


def test_cancel_running_sqlite_query(tmp_path, library):
    catalog, _, _ = library
    path = tmp_path / "cancel.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE control (id INTEGER)")
    token = CancelQuery()
    source = Source("sqlite", path)
    query = (
        "WITH RECURSIVE ticks(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM ticks "
        "WHERE n < 1000000000) SELECT sum(n) AS total FROM ticks"
    )
    with ThreadPoolExecutor(max_workers=1) as executor:
        job = executor.submit(run_query, catalog, source, query, tmp_path, cancel=token)
        deadline = monotonic() + 3
        while not token.callback and not job.done() and monotonic() < deadline:
            sleep(0.01)
        began = token.callback is not None
        token.cancel()
        assert began
        with pytest.raises(QueryCancelled):
            job.result(timeout=8)
    assert not list(tmp_path.glob("*.parquet"))


@pytest.mark.parametrize(
    "query",
    [
        "WITH deleted AS (DELETE FROM orders RETURNING id) SELECT id FROM deleted",
        "SELECT * INTO new_table FROM orders",
        "SELECT * FROM orders FOR UPDATE",
        "SELECT 1; SELECT 2",
    ],
)
def test_postgres_accepts_a_single_readonly_select(query):
    with pytest.raises(ValueError):
        _read_select(query, "postgres")
    assert _read_select("WITH t AS (SELECT 1 AS id) SELECT * FROM t;", "postgres")


@pytest.fixture
def live_postgres(tmp_path):
    folder = os.environ.get("DQL_TEST_PG_BIN")
    if not folder:
        pytest.skip("DQL_TEST_PG_BIN no apunta a binarios PostgreSQL de prueba.")
    bin_dir = Path(folder).resolve(strict=True)
    cluster = tmp_path / "cluster"
    log = tmp_path / "postgres.log"
    password = secrets.token_urlsafe(20)
    password_file = tmp_path / "pw.txt"
    password_file.write_text(password + "\n", encoding="utf-8")
    options = {"timeout": 45}
    extension = ".exe" if os.name == "nt" else ""
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    subprocess.run(
        [
            str(bin_dir / ("initdb" + extension)),
            "-D",
            str(cluster),
            "-U",
            "dqladmin",
            "-A",
            "scram-sha-256",
            "--pwfile",
            str(password_file),
            "--encoding=UTF8",
            "--no-locale",
        ],
        check=True,
        capture_output=True,
        text=True,
        **options,
    )
    password_file.unlink()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    ctl = str(bin_dir / ("pg_ctl" + extension))
    try:
        with (tmp_path / "pg_ctl.log").open("w", encoding="utf-8") as output:
            subprocess.run(
                [
                    ctl,
                    "-D",
                    str(cluster),
                    "-l",
                    str(log),
                    "-w",
                    "-o",
                    f"-h 127.0.0.1 -p {port}",
                    "start",
                ],
                stdout=output,
                stderr=subprocess.STDOUT,
                check=True,
                **options,
            )
        yield Postgres("127.0.0.1", port, "postgres", "dqladmin", password, "disable")
    finally:
        if (cluster / "postmaster.pid").exists():
            subprocess.run(
                [ctl, "-D", str(cluster), "-w", "-m", "fast", "stop"],
                capture_output=True,
                check=True,
                **options,
            )


def test_postgres_real_server(tmp_path, library, live_postgres, monkeypatch):
    catalog, project, _ = library
    config = live_postgres
    with psycopg.connect(
        host=config.host,
        port=config.port,
        dbname=config.database,
        user=config.user,
        password=config.password,
        sslmode=config.sslmode,
    ) as db:
        db.execute("CREATE TABLE public.ventas (id bigint PRIMARY KEY, monto numeric(12, 2))")
        db.execute("INSERT INTO public.ventas VALUES (1, 5.50), (2, 7.25)")
    source = Source("postgres", postgres=config)
    assert '"public"."ventas"' in available_tables(source)
    readonly = run_query(
        catalog, source, "SELECT current_setting('transaction_read_only') AS estado", tmp_path
    )
    assert query_page(readonly.path, 0, 10) == [("on",)]
    result = run_query(catalog, source, "SELECT id, monto FROM public.ventas ORDER BY id", tmp_path)
    assert result.source.postgres is None
    assert [(row[0], str(row[1])) for row in query_page(result.path, 0, 10)] == [
        (1, "5.50"),
        (2, "7.25"),
    ]
    plan = run_query(catalog, source, "SELECT * FROM public.ventas", tmp_path, explain=True)
    assert plan.rows > 0

    passfile = tmp_path / "pgpass.conf"
    passfile.write_text(
        f"{config.host}:{config.port}:{config.database}:{config.user}:{config.password}\n",
        encoding="utf-8",
    )
    passfile.chmod(0o600)
    monkeypatch.setenv("PGPASSFILE", str(passfile))
    store = Monitoring(catalog)
    key = store.save(
        project,
        Monitor(
            "Ventas Postgres",
            "postgres",
            "ventas",
            schema="public",
            host=config.host,
            port=config.port,
            database=config.database,
            user=config.user,
            sslmode=config.sslmode,
        ),
    )
    baseline = store.run_claim(store.claim(key, manual=True))
    assert baseline[1:] == ("success", 0), store.runs(key)[0]["error"]
    first = json.loads(store.runs(key)[0]["metrics"])
    assert first["schema"][0]["key"] == 1
    assert first["schema"][1]["type"] == "numeric(12,2)"
    assert config.password not in store.monitors(project)[0]["definition"]
    with psycopg.connect(
        host=config.host,
        port=config.port,
        dbname=config.database,
        user=config.user,
        sslmode=config.sslmode,
    ) as db:
        db.execute("ALTER TABLE public.ventas ALTER COLUMN monto TYPE numeric(18,2)")
        db.execute("UPDATE public.ventas SET monto=monto+100")
    assert store.run_claim(store.claim(key, manual=True))[1:] == ("success", 2)
    updated = json.loads(store.runs(key)[0]["changes"])
    assert updated["modified"][0][2]["type"] == "numeric(18,2)"
    assert updated["distances"]["monto"] > 0.9
    assert {alert["kind"] for alert in store.alerts(key)} == {"esquema", "distribución"}
    passfile.unlink()


def test_exported_postgres_script_runs_on_original_csv(tmp_path, library, live_postgres):
    catalog, project, _ = library
    original = tmp_path / "original.csv"
    original.write_text(
        'id;num;texto\n9007199254740993;2.5;Córdoba\n1;1.2;"\u2003"\n2;7.1;O\'Higgins\n3;2.0;Sur\n',
        encoding="utf-8",
    )
    options = ImportOptions(";", preserve_text=False)
    snapshot = catalog.parquet(import_dataset(catalog, project, original, options))
    spec = Filter(
        ("id", "texto"),
        (
            Condition("id", ">=", "9007199254740993"),
            Condition("texto", "Es faltante"),
            Condition("texto", "Contiene", "O'H"),
            Condition("num", ">", "7"),
        ),
        match_all=False,
    )
    expected = filter_page(snapshot, spec, 0, 100)[0]
    script = tmp_path / "filtro_pg.py"
    generated = export_code(snapshot, spec, asdict(options)).postgres
    script.write_text(generated, encoding="utf-8")
    snapshot.unlink()
    result = tmp_path / "salida.parquet"
    config = live_postgres
    dsn = psycopg.conninfo.make_conninfo(
        host=config.host,
        port=config.port,
        dbname=config.database,
        user=config.user,
        password=config.password,
        sslmode=config.sslmode,
    )
    assert config.password not in generated
    subprocess.run(
        [sys.executable, "-I", str(script), str(original), "-o", str(result)],
        cwd=tmp_path,
        env={**os.environ, "DQL_POSTGRES_DSN": dsn},
        check=True,
        capture_output=True,
        timeout=45,
    )
    assert pl.read_parquet(result).rows() == expected
