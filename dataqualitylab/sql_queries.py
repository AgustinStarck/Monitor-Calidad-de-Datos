"""Read-only SQL sessions and portable snapshots of their results."""

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from shutil import copyfile
from threading import Event, Lock, Thread
from uuid import uuid4

import duckdb
import polars as pl
import psycopg
import pyarrow as pa
import pyarrow.parquet as pq
from sqlglot import exp, parse
from sqlglot.errors import SqlglotError

from .engine import check_headers, save_snapshot
from .quality import connection, identifier, literal
from .repository import Catalog

MAX_EXTERNAL_ROWS = 100_000
BATCH = 8192


@dataclass(frozen=True)
class Postgres:
    host: str
    port: int
    database: str
    user: str
    password: str | None = field(repr=False)
    sslmode: str = "prefer"


@dataclass(frozen=True)
class Source:
    engine: str
    sqlite_path: Path | None = None
    postgres: Postgres | None = None


@dataclass(frozen=True)
class QueryResult:
    path: Path
    columns: tuple[tuple[str, str], ...]
    rows: int
    source: Source
    query: str
    aliases: dict[str, str]
    explained: bool = False


class QueryCancelled(Exception):
    pass


class CancelQuery:
    def __init__(self):
        self.event = Event()
        self.lock = Lock()
        self.callback: Callable | None = None

    def check(self):
        if self.event.is_set():
            raise QueryCancelled("Consulta cancelada.")

    @contextmanager
    def listening(self, callback: Callable):
        with self.lock:
            self.check()
            self.callback = callback
        try:
            yield
        finally:
            with self.lock:
                self.callback = None

    def cancel(self):
        self.event.set()
        with self.lock:
            callback = self.callback
        if callback:

            def interrupt():
                with suppress(duckdb.Error, sqlite3.Error, psycopg.Error, OSError, RuntimeError):
                    callback()

            Thread(target=interrupt, daemon=True).start()


def default_table_names(datasets):
    names = {}
    used = {"datos"}
    for key, dataset in datasets.items():
        name = Path(dataset.get("name") or "tabla").stem
        normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
        base = re.sub(r"[^a-z0-9_]+", "_", normalized).strip("_") or "tabla"
        if base[0].isdigit() or re.fullmatch(r"d_[0-9a-f]{12,32}", base):
            base = f"tabla_{base}"
        base = base[:56]
        name, suffix = base, 2
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        used.add(name)
        names[key] = name
    return names


def validate_table_name(name, dataset, defaults, overrides):
    name = name.strip()
    folded = name.casefold()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,62}", name):
        raise ValueError(
            "Usá de 1 a 63 letras ASCII, números o guiones bajos. Empezá con una letra o _."
        )
    if folded == "datos" or re.fullmatch(r"d_[0-9a-f]{12,32}", folded):
        raise ValueError("Ese nombre está reservado para las consultas existentes.")
    if any(
        key != dataset and alias.casefold() == folded
        for mapping in (defaults, overrides)
        for key, alias in mapping.items()
    ):
        raise ValueError("Ese nombre ya está asignado o reservado para otro dataset del proyecto.")
    return name


def project_aliases(
    datasets: dict[str, dict], active: str | None, overrides: dict[str, str] | None = None
) -> dict[str, str]:
    aliases = {}
    for dataset_id in datasets:
        alias = f"d_{dataset_id[:12]}"
        if alias in aliases:
            alias = f"d_{dataset_id}"
        aliases[alias] = dataset_id
    aliases.update({name: key for key, name in default_table_names(datasets).items()})
    for key, name in (overrides or {}).items():
        if key in datasets:
            # DuckDB resolves relation names case-insensitively, even when quoted.
            aliases.pop(name.lower(), None)
            aliases[name] = key
    if active in datasets:
        aliases["datos"] = active
    return aliases


@contextmanager
def _duckdb(catalog: Catalog, aliases: dict[str, str]):
    paths = {alias: str(catalog.parquet(dataset)) for alias, dataset in aliases.items()}
    config = {
        "autoinstall_known_extensions": False,
        "autoload_known_extensions": False,
        "python_enable_replacements": False,
    }
    with connection(**config) as db:
        allow = ", ".join(map(literal, dict.fromkeys(paths.values())))
        if allow:
            db.execute(f"SET allowed_paths = [{allow}]")
        db.execute("SET enable_external_access = false")
        for alias, path in paths.items():
            db.execute(
                f"CREATE TEMP VIEW {identifier(alias)} AS SELECT * FROM read_parquet({literal(path)})"
            )
        db.execute("SET lock_configuration = true")
        yield db


def _sqlite_authorizer(action, name, arg, database, trigger):
    if action in {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_RECURSIVE}:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and (arg or "").lower() != "load_extension":
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


@contextmanager
def _sqlite(source: Source, *, authorize: bool = True):
    if source.sqlite_path is None:
        raise ValueError("Selecciona un archivo SQLite.")
    path = source.sqlite_path.resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if authorize:
            db.set_authorizer(_sqlite_authorizer)
        yield db


@contextmanager
def _postgres(source: Source):
    config = source.postgres
    if config is None:
        raise ValueError("Configura la conexión PostgreSQL.")
    with psycopg.connect(
        host=config.host,
        port=config.port,
        dbname=config.database,
        user=config.user,
        password=config.password,
        sslmode=config.sslmode,
        connect_timeout=8,
        application_name="Data Quality Lab",
    ) as db:
        db.read_only = True
        yield db


def _read_select(query: str, dialect: str) -> str:
    try:
        statements = [
            node
            for node in parse(query, read=dialect)
            if node is not None and not isinstance(node, exp.Semicolon)
        ]
    except SqlglotError as error:
        raise ValueError(f"SQL no válido para {dialect}: {error}") from error
    forbidden = (exp.DML, exp.DDL, exp.Command, exp.Into, exp.Lock, exp.Copy, exp.Transaction)
    if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
        raise ValueError("Ejecuta una sola consulta SELECT o WITH de solo lectura.")
    if any(isinstance(node, forbidden) for node in statements[0].walk()):
        raise ValueError("La consulta contiene una operación de escritura o bloqueo.")
    # Run the user's own SQL rather than re-transpiling native syntax.
    return query


def available_tables(source: Source) -> list[str]:
    if source.engine == "sqlite":
        with _sqlite(source) as db:
            return [
                identifier(name)
                for (name,) in db.execute(
                    "SELECT name FROM sqlite_schema WHERE type IN ('table', 'view') "
                    "AND name NOT GLOB 'sqlite_*' ORDER BY name"
                )
            ]
    if source.engine == "postgres":
        with _postgres(source) as db:
            return [
                f"{identifier(schema)}.{identifier(name)}"
                for schema, name in db.execute(
                    "SELECT table_schema, table_name FROM information_schema.tables "
                    "WHERE table_schema NOT IN ('information_schema','pg_catalog') "
                    "ORDER BY table_schema, table_name"
                ).fetchall()
            ]
    raise ValueError("Selecciona SQLite o PostgreSQL para consultar sus tablas.")


def _stringify(value):
    if isinstance(value, (tuple, list, dict)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return str(value)


def _arrow_column(values):
    present = [value for value in values if value is not None]
    kinds = set(map(type, present))
    numeric_mix = kinds == {int, float} and all(
        type(value) is not int or abs(value) <= 2**53 for value in present
    )
    if len(kinds) <= 1 or numeric_mix:
        try:
            return pa.array(values)
        except (pa.ArrowException, OverflowError, TypeError, ValueError):
            pass
    # SQLite permits heterogeneous storage classes in the same column.
    # Keep literal values rather than silently rounding or nulling them.
    return pa.array(
        [None if value is None else _stringify(value) for value in values], type=pa.string()
    )


def _external_to_parquet(cursor, destination: Path, cancel: CancelQuery) -> int:
    if cursor.description is None:
        raise ValueError("La consulta debe devolver una tabla.")
    names = [field[0] for field in cursor.description]
    check_headers(names)
    buffers = [[] for _ in names]
    count = 0
    while batch := cursor.fetchmany(BATCH):
        cancel.check()
        count += len(batch)
        if count > MAX_EXTERNAL_ROWS:
            raise ValueError(
                f"La consulta supera {MAX_EXTERNAL_ROWS:,} filas. Usa filtros o LIMIT."
            )
        for target, values in zip(buffers, zip(*batch, strict=True), strict=True):
            target.extend(values)
    arrays = [_arrow_column(values) for values in buffers]
    cancel.check()
    pq.write_table(pa.Table.from_arrays(arrays, names=names), destination)
    return count


def _run_duckdb(catalog, aliases, query, destination, cancel, explain):
    with _duckdb(catalog, aliases) as db, cancel.listening(db.interrupt):
        statements = db.extract_statements(query)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise ValueError("Ejecuta una sola consulta SELECT o WITH de solo lectura.")
        statement = f"EXPLAIN {query}" if explain else query
        reader = db.execute(statement).to_arrow_reader(batch_size=BATCH)
        check_headers(reader.schema.names)
        count = 0
        with reader, pq.ParquetWriter(destination, reader.schema) as writer:
            for batch in reader:
                cancel.check()
                count += batch.num_rows
                writer.write_batch(batch)
        return count


def _run_sqlite(source, query, destination, cancel, explain):
    with _sqlite(source) as db, cancel.listening(db.interrupt):
        db.set_progress_handler(lambda: int(cancel.event.is_set()), 1000)
        cursor = db.execute(f"EXPLAIN QUERY PLAN {query}" if explain else query)
        return _external_to_parquet(cursor, destination, cancel)


def _run_postgres(source, query, destination, cancel, explain):
    query = _read_select(query, "postgres")
    with (
        _postgres(source) as db,
        cancel.listening(db.cancel_safe),
        db.cursor(name=None if explain else "dql_result") as cursor,
    ):
        cursor.execute(f"EXPLAIN {query}" if explain else query)
        return _external_to_parquet(cursor, destination, cancel)


def run_query(
    catalog: Catalog,
    source: Source,
    query: str,
    directory: Path,
    *,
    aliases: dict[str, str] | None = None,
    cancel: CancelQuery | None = None,
    explain: bool = False,
) -> QueryResult:
    destination = directory / (uuid4().hex + ".parquet")
    token = cancel if cancel is not None else CancelQuery()
    mapping = aliases or {}
    token.check()
    if not query.strip():
        raise ValueError("Escribe una consulta SQL.")
    try:
        if source.engine == "duckdb":
            count = _run_duckdb(catalog, mapping, query, destination, token, explain)
        elif source.engine == "sqlite":
            count = _run_sqlite(source, query, destination, token, explain)
        elif source.engine == "postgres":
            count = _run_postgres(source, query, destination, token, explain)
        else:
            raise ValueError("Motor SQL no disponible.")
        token.check()
        schema = pl.read_parquet_schema(destination)
        columns = tuple((name, str(kind)) for name, kind in schema.items())
    except Exception as error:
        destination.unlink(missing_ok=True)
        if token.event.is_set():
            raise QueryCancelled("Consulta cancelada.") from error
        raise
    # Keep only provenance. Never retain connection passwords in query results.
    clean_source = Source(source.engine, source.sqlite_path)
    return QueryResult(
        destination,
        columns,
        count,
        clean_source,
        query,
        dict(mapping) if source.engine == "duckdb" else {},
        explain,
    )


def save_query_result(catalog: Catalog, project: str, result: QueryResult, name: str) -> str:
    if not name.strip():
        raise ValueError("Escribe un nombre para el dataset.")
    source = result.source.sqlite_path or Path(f"Consulta {result.source.engine}")
    options = {
        "operation": {
            "action": "sql",
            "engine": result.source.engine,
            "query": result.query,
            "aliases": result.aliases,
            "explain": result.explained,
        }
    }
    return save_snapshot(
        catalog,
        project,
        source,
        result.path.stat().st_size,
        options,
        lambda destination: copyfile(result.path, destination),
        name=name.strip(),
    )
