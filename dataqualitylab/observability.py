"""Read-only snapshots and statistical drift detection for monitored tables."""

import json
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import blake2b
from math import isfinite, isnan
from pathlib import Path
from random import Random
from time import monotonic

import numpy as np
from psycopg import IsolationLevel

from .filters import PG_WHITESPACE
from .quality import identifier, percentage
from .sql_queries import Postgres, Source, _postgres, _sqlite, _sqlite_authorizer

CATEGORIES = 256
MAX_SCAN_SECONDS = 120


@dataclass(frozen=True)
class Monitor:
    name: str
    engine: str
    table: str
    schema: str = "main"
    file: str = ""
    host: str = ""
    port: int = 5432
    database: str = ""
    user: str = ""
    sslmode: str = "verify-full"
    interval_minutes: int = 5
    enabled: bool = True
    sample_size: int = 5000
    drift_threshold: float = 0.25
    volume_threshold: float = 25
    missing_threshold: float = 5

    def validate(self):
        if not self.name.strip() or not self.table.strip() or not self.schema.strip():
            raise ValueError("Indicá un nombre, un esquema y una tabla.")
        if self.engine == "sqlite":
            if not self.file.strip() or self.schema != "main":
                raise ValueError("SQLite requiere un archivo y una tabla del esquema main.")
        elif self.engine == "postgres":
            if not all(v.strip() for v in (self.host, self.database, self.user)):
                raise ValueError("Indicá servidor, base y usuario de PostgreSQL.")
            if not 1 <= self.port <= 65535 or self.sslmode not in {
                "verify-full",
                "verify-ca",
                "require",
                "prefer",
                "disable",
            }:
                raise ValueError("Puerto o modo SSL inválido.")
        else:
            raise ValueError("El origen debe ser SQLite o PostgreSQL.")
        if not 1 <= self.interval_minutes <= 525600 or not 2 <= self.sample_size <= 50000:
            raise ValueError("Intervalo o tamaño de muestra inválido.")
        if not (
            0 < self.drift_threshold <= 1
            and 0 < self.volume_threshold
            and 0 < self.missing_threshold <= 100
            and isfinite(self.volume_threshold)
        ):
            raise ValueError("Revisá los umbrales del monitor.")

    def identity(self):
        if self.engine == "sqlite":
            return self.engine, self.file, self.schema, self.table, self.sample_size
        return (
            self.engine,
            self.host,
            self.port,
            self.database,
            self.user,
            self.schema,
            self.table,
            self.sample_size,
        )

    def to_json(self):
        self.validate()
        return json.dumps(asdict(self), ensure_ascii=False, allow_nan=False)

    @classmethod
    def from_json(cls, definition):
        return cls(**json.loads(definition))

    def source(self, password=None):
        if self.engine == "sqlite":
            return Source("sqlite", Path(self.file))
        return Source(
            "postgres",
            postgres=Postgres(
                self.host,
                self.port,
                self.database,
                self.user,
                password,
                self.sslmode,
            ),
        )


def _structure(rows):
    return [
        {"name": name, "type": kind, "nullable": bool(nullable), "key": int(key)}
        for name, kind, nullable, key in rows
    ]


def _select(spec, schema):
    columns = ", ".join(identifier(item["name"]) for item in schema)
    table = f"{identifier(spec.schema)}.{identifier(spec.table)}"
    keys = sorted((item for item in schema if item["key"]), key=lambda item: item["key"])
    order = " ORDER BY " + ", ".join(identifier(item["name"]) for item in keys) if keys else ""
    return f"SELECT {columns} FROM {table}{order}"


@contextmanager
def _table_rows(spec, password, deadline):
    source = spec.source(password)
    if spec.engine == "sqlite":
        with _sqlite(source, authorize=False) as db:
            db.set_progress_handler(lambda: int(monotonic() >= deadline), 5000)
            db.execute("BEGIN")
            records = db.execute(
                'SELECT name, type, NOT "notnull", pk FROM pragma_table_xinfo(?, ?) '
                "WHERE hidden <> 1 ORDER BY cid",
                (spec.table, spec.schema),
            ).fetchall()
            schema = _structure(records)
            if not schema:
                raise ValueError("No se encontró la tabla o vista de SQLite.")
            db.set_authorizer(_sqlite_authorizer)
            yield schema, db.execute(_select(spec, schema))
    else:
        with _postgres(source) as db:
            db.isolation_level = IsolationLevel.REPEATABLE_READ
            db.execute("SET LOCAL statement_timeout = '30s'")
            records = db.execute(
                """SELECT a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod),
                          NOT (a.attnotnull OR t.typnotnull),
                          COALESCE(array_position(i.indkey::int2[], a.attnum) -
                                   array_lower(i.indkey::int2[], 1) + 1, 0)
                   FROM pg_catalog.pg_attribute a
                   JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                   JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                   JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
                   LEFT JOIN pg_catalog.pg_index i ON i.indrelid = c.oid AND i.indisprimary
                   WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
                         AND c.relkind IN ('r','p','v','m','f')
                   ORDER BY a.attnum""",
                (spec.schema, spec.table),
            ).fetchall()
            schema = _structure(records)
            if not schema:
                raise ValueError("No se encontró la tabla o vista de PostgreSQL.")
            with db.cursor(name="dql_monitor") as cursor:
                cursor.execute(_select(spec, schema))
                yield schema, cursor


def _is_missing(value):
    return (
        value is None
        or isinstance(value, str)
        and not value.strip(PG_WHITESPACE)
        or isinstance(value, float)
        and isnan(value)
        or isinstance(value, Decimal)
        and value.is_nan()
    )


def _hash_bucket(value):
    text = repr(value).encode("utf-8", errors="backslashreplace")
    return blake2b(text, digest_size=1).digest()[0]


def _distribution(values):
    present = [value for value in values if not _is_missing(value)]
    if not present:
        return {"kind": "none", "count": 0}
    if all(
        isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
        for value in present
    ):
        numbers = np.array([float(value) for value in present], dtype=float)
        numbers = numbers[np.isfinite(numbers)]
        if len(numbers):
            quantiles = np.quantile(numbers, np.linspace(0, 1, 101), method="inverted_cdf")
            return {"kind": "numeric", "count": len(numbers), "quantiles": quantiles.tolist()}
        return {"kind": "none", "count": 0}
    bins = [0] * CATEGORIES
    for value in present:
        bins[_hash_bucket(value)] += 1
    return {"kind": "categorical", "count": len(present), "bins": bins}


def snapshot(spec: Monitor, password=None):
    spec.validate()
    start = monotonic()
    deadline = start + MAX_SCAN_SECONDS
    reservoir = []
    random = Random(42)
    rows = rows_missing = 0
    with _table_rows(spec, password, deadline) as (schema, cursor):
        missing_by_column = [0] * len(schema)
        while batch := cursor.fetchmany(512):
            if monotonic() >= deadline:
                raise TimeoutError("El monitoreo superó el tiempo de lectura permitido.")
            for row in batch:
                rows += 1
                absent = [_is_missing(value) for value in row]
                rows_missing += int(any(absent))
                for index, value in enumerate(absent):
                    missing_by_column[index] += value
                if len(reservoir) < spec.sample_size:
                    reservoir.append(row)
                else:
                    index = random.randrange(rows)
                    if index < spec.sample_size:
                        reservoir[index] = row
    distributions = {
        item["name"]: (
            {"kind": "none", "count": 0}
            if item["key"]
            else _distribution([row[index] for row in reservoir])
        )
        for index, item in enumerate(schema)
    }
    missing = sum(missing_by_column)
    cells = rows * len(schema)
    distinct = len({repr(row) for row in reservoir}) if rows == len(reservoir) else None
    return {
        "schema": schema,
        "rows": rows,
        "sample": len(reservoir),
        "cells": cells,
        "missing": missing,
        "rows_missing": rows_missing,
        "missing_by_column": {
            item["name"]: count for item, count in zip(schema, missing_by_column, strict=True)
        },
        "completeness": percentage(cells - missing, cells),
        "uniqueness": percentage(distinct, rows) if distinct is not None else None,
        "distributions": distributions,
        "seconds": round(monotonic() - start, 4),
    }


def _distance(before, after):
    if min(before["count"], after["count"]) < 2 or before["kind"] != after["kind"]:
        return None
    if before["kind"] == "numeric":
        a, b = np.asarray(before["quantiles"]), np.asarray(after["quantiles"])
        grid = np.union1d(a, b)
        return float(
            np.max(
                np.abs(
                    np.searchsorted(a, grid, side="right") / len(a)
                    - np.searchsorted(b, grid, side="right") / len(b)
                )
            )
        )
    if before["kind"] == "categorical":
        p = np.asarray(before["bins"]) / before["count"]
        q = np.asarray(after["bins"]) / after["count"]
        center = (p + q) / 2

        def entropy(values):
            present = values > 0
            return np.sum(values[present] * np.log2(values[present] / center[present]))

        return float(np.sqrt(np.clip((entropy(p) + entropy(q)) / 2, 0, 1)))
    return None


def detect_changes(baseline, current, spec):
    old = {col["name"]: col for col in baseline["schema"]}
    new = {col["name"]: col for col in current["schema"]}
    added = list(new.keys() - old.keys())
    removed = list(old.keys() - new.keys())
    common = [name for name in old if name in new]
    schema = [(name, old[name], new[name]) for name in common if old[name] != new[name]]
    reordered = common != [name for name in new if name in old]
    alerts = []
    if added or removed or schema or reordered:
        changes = []
        if added:
            changes.append("Agregadas: " + ", ".join(sorted(added)))
        if removed:
            changes.append("Eliminadas: " + ", ".join(sorted(removed)))
        if schema:
            changes.append(
                "Tipo, nulabilidad o clave modificados: " + ", ".join(name for name, _, _ in schema)
            )
        if reordered:
            changes.append("Cambió el orden de las columnas comunes")
        alerts.append(("esquema", "Alta", ". ".join(changes)))
    before_rows, after_rows = baseline["rows"], current["rows"]
    if before_rows != after_rows:
        change = 100 * (after_rows - before_rows) / before_rows if before_rows else None
        if change is None or abs(change) >= spec.volume_threshold:
            suffix = f" ({change:+.1f} %)" if change is not None else ""
            alerts.append(
                (
                    "volumen",
                    "Media",
                    f"Las filas pasaron de {before_rows:,} a {after_rows:,}{suffix}",
                )
            )
    if baseline["completeness"] is not None and current["completeness"] is not None:
        missing = baseline["completeness"] - current["completeness"]
        if missing >= spec.missing_threshold:
            alerts.append(
                (
                    "faltantes",
                    "Media",
                    f"Los faltantes aumentaron {missing:.1f} puntos porcentuales",
                )
            )
    distances = {}
    missing_deltas = {}
    for name in common:
        old_missing = baseline.get("missing_by_column", {}).get(name)
        new_missing = current.get("missing_by_column", {}).get(name)
        if old_missing is not None and new_missing is not None and before_rows and after_rows:
            delta = 100 * (new_missing / after_rows - old_missing / before_rows)
            missing_deltas[name] = delta
            if delta >= spec.missing_threshold:
                alerts.append(
                    ("faltantes", "Media", f"«{name}» aumentó sus faltantes {delta:.1f} pp")
                )
        before, after = baseline["distributions"][name], current["distributions"][name]
        if before["kind"] != after["kind"] and "none" not in (before["kind"], after["kind"]):
            alerts.append(
                ("distribución", "Media", f"«{name}» cambió el tipo de valores observado")
            )
        distance = _distance(before, after)
        if distance is not None:
            distances[name] = distance
            if distance >= spec.drift_threshold:
                alerts.append(
                    ("distribución", "Media", f"«{name}» cambió su distribución ({distance:.3f})")
                )
    return {
        "added": sorted(added),
        "removed": sorted(removed),
        "modified": schema,
        "reordered": reordered,
        "distances": distances,
        "missing_deltas": missing_deltas,
    }, alerts
