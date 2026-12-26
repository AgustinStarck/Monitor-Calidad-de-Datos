"""Exact quality counts and on-demand profiles over stored Parquet snapshots."""

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from math import isfinite
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

# Explicit Unicode whitespace shared by DuckDB's RE2 and generated Python regexes.
WHITESPACE = "[\t\n\v\f\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]*"
FLOAT_TYPES = {"FLOAT", "DOUBLE"}
INTEGER_TYPES = {
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "UHUGEINT",
}


@contextmanager
def connection(**config):
    memory_mb = int(environ.get("DQL_DUCKDB_MEMORY_MB", "512"))
    with (
        TemporaryDirectory(prefix="dql-duckdb-") as temporary,
        duckdb.connect(
            config={
                "threads": 2,
                "memory_limit": f"{memory_mb}MB",
                "temp_directory": temporary,
                **config,
            },
        ) as db,
    ):
        yield db


def identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def column_types(db, path: Path) -> dict[str, str]:
    return {
        name: kind
        for name, kind, *_ in db.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]
        ).fetchall()
    }


def family(kind: str) -> str:
    if kind in INTEGER_TYPES | FLOAT_TYPES or kind.startswith("DECIMAL("):
        return "Numéricas"
    if kind == "VARCHAR":
        return "Texto"
    if kind == "BOOLEAN":
        return "Booleanas"
    if kind.startswith(("DATE", "TIME")):
        return "Temporales"
    return "Otras"


def missing(name: str, kind: str) -> str:
    column = identifier(name)
    if kind == "VARCHAR":
        return f"({column} IS NULL OR regexp_full_match({column}, {literal(WHITESPACE)}))"
    if kind in FLOAT_TYPES:
        return f"({column} IS NULL OR isnan({column}))"
    return f"({column} IS NULL)"


def checked_columns(types: dict[str, str], selected: tuple[str, ...]) -> None:
    if not selected or len(set(selected)) != len(selected) or not set(selected) <= types.keys():
        raise ValueError("Selecciona columnas válidas y sin repetir.")


def percentage(numerator: int, denominator: int) -> float | None:
    return 100 * numerator / denominator if denominator else None


@dataclass(frozen=True)
class Dashboard:
    rows: int
    column_missing: dict[str, int]
    rows_missing: int
    empty_rows: int
    duplicate_groups: int
    duplicate_rows: int
    duplicate_excess: int
    type_counts: dict[str, int]
    parquet_bytes: int

    @property
    def cells(self) -> int:
        return self.rows * len(self.column_missing)

    @property
    def missing_cells(self) -> int:
        return sum(self.column_missing.values())

    @property
    def completeness(self) -> float | None:
        return percentage(self.cells - self.missing_cells, self.cells)

    @property
    def uniqueness(self) -> float | None:
        return percentage(self.rows - self.duplicate_excess, self.rows)

    @property
    def score(self) -> float | None:
        values = [value for value in (self.completeness, self.uniqueness) if value is not None]
        return sum(values) / len(values) if values else None


def dashboard(path: Path) -> Dashboard:
    with connection() as db:
        types = column_types(db, path)
        conditions = [missing(name, kind) for name, kind in types.items()]
        counts = [
            "count(*)",
            f"count(*) FILTER (WHERE {' OR '.join(conditions)})",
            f"count(*) FILTER (WHERE {' AND '.join(conditions)})",
            *(f"count(*) FILTER (WHERE {condition})" for condition in conditions),
        ]
        rows, rows_missing, empty_rows, *by_column = db.execute(
            f"SELECT {', '.join(counts)} FROM read_parquet(?)", [str(path)]
        ).fetchone()
        fields = ", ".join(map(identifier, types))
        groups, duplicate_rows, excess = db.execute(
            "SELECT count(*), coalesce(sum(n), 0), coalesce(sum(n - 1), 0) "
            f"FROM (SELECT count(*) AS n FROM read_parquet(?) GROUP BY {fields} HAVING count(*) > 1)",
            [str(path)],
        ).fetchone()
    return Dashboard(
        rows,
        dict(zip(types, by_column, strict=True)),
        rows_missing,
        empty_rows,
        groups,
        duplicate_rows,
        excess,
        dict(Counter(map(family, types.values()))),
        path.stat().st_size,
    )


@dataclass(frozen=True)
class Profile:
    name: str
    kind: str
    metrics: dict[str, object]
    frequencies: list[tuple[str, int]]
    histogram: list[tuple[str, int]]


def numeric_histogram(
    db, path: Path, column: str, predicate: str, low: float, high: float
) -> list[tuple[str, int]]:
    x = f"CAST({column} AS DOUBLE)"
    if low == high:
        count = db.execute(
            f"SELECT count(*) FROM read_parquet(?) WHERE {predicate}", [str(path)]
        ).fetchone()[0]
        return [(f"{low:.6g}", count)]
    lower, upper = low, high
    if not isfinite(high - low):
        x = f"({x} / 2)"
        lower, upper = low / 2, high / 2
    buckets = 10
    result = db.execute(
        f"SELECT greatest(0, least(?, floor((({x} - ?) / ?) * ?)))::INTEGER AS bucket, "
        f"count(*) FROM read_parquet(?) WHERE {predicate} GROUP BY bucket",
        [buckets - 1, lower, upper - lower, buckets, str(path)],
    ).fetchall()
    counts = dict(result)
    edges = [low * (1 - i / buckets) + high * (i / buckets) for i in range(buckets + 1)]
    return [(f"{edges[i]:.6g} – {edges[i + 1]:.6g}", counts.get(i, 0)) for i in range(buckets)]


def profile(path: Path, name: str) -> Profile:
    with connection() as db:
        types = column_types(db, path)
        checked_columns(types, (name,))
        kind = types[name]
        column = identifier(name)
        present = f"NOT {missing(name, kind)}"
        rows, absent = db.execute(
            f"SELECT count(*), count(*) FILTER (WHERE NOT ({present})) FROM read_parquet(?)",
            [str(path)],
        ).fetchone()
        frequencies_sql = (
            f"SELECT {column} AS value, count(*) AS n FROM read_parquet(?) "
            f"WHERE {present} GROUP BY {column}"
        )
        distinct, singleton = db.execute(
            f"SELECT count(*), count(*) FILTER (WHERE n=1) FROM ({frequencies_sql})",
            [str(path)],
        ).fetchone()
        frequencies = db.execute(
            f"SELECT CAST(value AS VARCHAR), n FROM ({frequencies_sql}) "
            "ORDER BY n DESC, CAST(value AS VARCHAR) LIMIT 12",
            [str(path)],
        ).fetchall()
        metrics = {
            "Filas": rows,
            "Faltantes": absent,
            "Presentes": rows - absent,
            "Completitud": percentage(rows - absent, rows),
            "Valores distintos": distinct,
            "Valores únicos": singleton,
            "Duplicados excedentes": rows - absent - distinct,
        }
        histogram = []
        if family(kind) == "Numéricas":
            finite = f"{present} AND isfinite({column})" if kind in FLOAT_TYPES else present
            stats = {
                "Mínimo": f"min({column})",
                "Máximo": f"max({column})",
                "Media": f"avg({column})",
                "Mediana": f"median({column})",
                "Q1 (25 %)": f"quantile_cont({column}, 0.25)",
                "Q3 (75 %)": f"quantile_cont({column}, 0.75)",
                "Ceros": f"count(*) FILTER (WHERE {column}=0)",
                "Negativos": f"count(*) FILTER (WHERE {column}<0)",
                "Positivos": f"count(*) FILTER (WHERE {column}>0)",
                "Valores finitos": "count(*)",
            }
            values = db.execute(
                f"SELECT {', '.join(stats.values())} FROM read_parquet(?) WHERE {finite}",
                [str(path)],
            ).fetchone()
            metrics.update(zip(stats, values, strict=True))
            metrics["Infinitos"] = rows - absent - metrics.pop("Valores finitos")
            metrics["Desviación estándar muestral"] = None
            if values[0] is not None:
                scale = max(abs(float(values[0])), abs(float(values[1]))) or 1
                deviation = db.execute(
                    f"SELECT stddev_samp(CAST({column} AS DOUBLE) / ?) FROM read_parquet(?) "
                    f"WHERE {finite}",
                    [scale, str(path)],
                ).fetchone()[0]
                metrics["Desviación estándar muestral"] = (
                    deviation * scale if deviation is not None else None
                )
                histogram = numeric_histogram(
                    db, path, column, finite, float(values[0]), float(values[1])
                )
        elif kind == "VARCHAR":
            size = f"length({column})"
            space = WHITESPACE[:-1]
            edges = literal(f"(^{space}|{space}$)")
            low, high, average, padded = db.execute(
                f"SELECT min({size}), max({size}), avg({size}), "
                f"count(*) FILTER (WHERE regexp_matches({column}, {edges})) "
                f"FROM read_parquet(?) WHERE {present}",
                [str(path)],
            ).fetchone()
            metrics.update(
                {
                    "Longitud mínima": low,
                    "Longitud máxima": high,
                    "Longitud promedio": average,
                    "Con espacios en los bordes": padded,
                }
            )
        elif family(kind) == "Temporales":
            low, high = db.execute(
                f"SELECT min({column}), max({column}) FROM read_parquet(?)", [str(path)]
            ).fetchone()
            metrics.update({"Primero": low, "Último": high})
    return Profile(name, kind, metrics, frequencies, histogram)


FUNCTIONS = ("SUM", "AVG", "MIN", "MAX", "MEDIAN", "COUNT", "COUNT DISTINCT")


def aggregate(path: Path, name: str, function: str, numeric_text: bool = False):
    if function not in FUNCTIONS:
        raise ValueError("Función no disponible.")
    with connection() as db:
        types = column_types(db, path)
        checked_columns(types, (name,))
        kind = types[name]
        column = identifier(name)
        predicate = f"NOT {missing(name, kind)}"
        numeric_operation = function in {"SUM", "AVG", "MEDIAN"}
        if numeric_operation and family(kind) != "Numéricas":
            if not numeric_text or kind != "VARCHAR":
                raise ValueError("Esta función necesita valores numéricos.")
            column = f"try_cast({column} AS DOUBLE)"
            invalid = db.execute(
                f"SELECT count(*) FROM read_parquet(?) WHERE {predicate} "
                f"AND ({column} IS NULL OR NOT isfinite({column}))",
                [str(path)],
            ).fetchone()[0]
            if invalid:
                raise ValueError(f"{invalid:,} valores presentes no son números finitos.")
        if numeric_operation and kind in FLOAT_TYPES:
            predicate += f" AND isfinite({column})"
        expression = (
            f"count(DISTINCT {column})"
            if function == "COUNT DISTINCT"
            else (f"{function}({column})")
        )
        return db.execute(
            f"SELECT {expression} FROM read_parquet(?) WHERE {predicate}", [str(path)]
        ).fetchone()[0]
