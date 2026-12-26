"""Statistical reports over project snapshots."""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappush, heapreplace
from itertools import combinations, combinations_with_replacement
from math import isfinite
from pathlib import Path

import numpy as np
from rapidfuzz import fuzz

from .drift import compare_snapshots
from .history import Comparison, compare
from .quality import (
    checked_columns,
    column_types,
    connection,
    dashboard,
    family,
    identifier,
    missing,
)

METHODS = ("IQR", "Z-score", "MAD", "Isolation Forest")
MAX_PAIRS = 500_000


def _numeric(db, path, columns):
    types = column_types(db, path)
    checked_columns(types, columns)
    if any(family(types[name]) != "Numéricas" for name in columns):
        raise ValueError(
            "Seleccioná columnas numéricas. Convertí las columnas de texto antes de analizarlas."
        )
    return types


@dataclass(frozen=True)
class Correlations:
    columns: tuple[str, ...]
    method: str
    values: list[list[float | None]]
    counts: list[list[int]]


def correlations(path: Path, columns: tuple[str, ...], method: str) -> Correlations:
    if not 2 <= len(columns) <= 16:
        raise ValueError("Seleccioná entre 2 y 16 columnas.")
    if method not in {"Pearson", "Spearman"}:
        raise ValueError("Método de correlación no disponible.")
    size = len(columns)
    values = [[None] * size for _ in columns]
    counts = [[0] * size for _ in columns]
    with connection() as db:
        _numeric(db, path, columns)
        for i, j in combinations_with_replacement(range(size), 2):
            a, b = identifier(columns[i]), identifier(columns[j])
            base = (
                f"SELECT {a} AS x, {b} AS y FROM read_parquet(?) "
                f"WHERE isfinite(CAST({a} AS DOUBLE)) AND isfinite(CAST({b} AS DOUBLE))"
            )
            if method == "Spearman":
                pairs = (
                    "SELECT rank() OVER (ORDER BY x) + (count(*) OVER (PARTITION BY x)-1)/2.0 AS x_, "
                    "rank() OVER (ORDER BY y) + (count(*) OVER (PARTITION BY y)-1)/2.0 AS y_ FROM valid"
                )
            else:
                pairs = (
                    "SELECT x::DOUBLE / nullif(max(abs(x::DOUBLE)) OVER (),0) AS x_, "
                    "y::DOUBLE / nullif(max(abs(y::DOUBLE)) OVER (),0) AS y_ FROM valid"
                )
            count, value = db.execute(
                f"WITH valid AS ({base}), pairs AS ({pairs}) SELECT count(*),corr(x_,y_) FROM pairs",
                [str(path)],
            ).fetchone()
            if value is not None:
                value = max(-1.0, min(1.0, value)) if isfinite(value) else None
            counts[i][j] = counts[j][i] = count
            values[i][j] = values[j][i] = value
    return Correlations(columns, method, values, counts)


@dataclass(frozen=True)
class Anomalies:
    method: str
    columns: tuple[str, ...]
    evaluated: int
    excluded: int
    flagged: int
    limits: tuple[float, ...]
    sample: list[tuple[int, float, bool]]
    examples: list[tuple]
    flagged_rows: np.ndarray
    flagged_values: np.ndarray
    flagged_scores: np.ndarray


def anomalies(path: Path, columns: tuple[str, ...], method: str, factor: float) -> Anomalies:
    if method not in METHODS or not isfinite(factor) or factor <= 0:
        raise ValueError("Seleccioná un método y un umbral positivo.")
    if method != "Isolation Forest" and len(columns) != 1:
        raise ValueError("Este método evalúa una columna por vez.")
    if method == "Isolation Forest" and factor > 50:
        raise ValueError("La contaminación debe estar entre 0 y 50 %.")
    with connection() as db:
        _numeric(db, path, columns)
        projection = ", ".join(f"CAST({identifier(name)} AS DOUBLE)" for name in columns)
        total = db.execute("SELECT count(*) FROM read_parquet(?)", [str(path)]).fetchone()[0]
        data = db.execute(f"SELECT {projection} FROM read_parquet(?)", [str(path)]).fetchnumpy()
    matrix = np.column_stack([np.ma.asarray(array).filled(np.nan) for array in data.values()])
    valid = np.isfinite(matrix).all(axis=1)
    row_numbers = np.flatnonzero(valid) + 1
    matrix = matrix[valid]
    if len(matrix) < 2:
        raise ValueError("Se necesitan al menos dos filas con datos finitos.")
    scales = np.max(np.abs(matrix), axis=0)
    normalized = matrix / np.where(scales == 0, 1, scales)
    if method == "Isolation Forest":
        from sklearn.ensemble import IsolationForest

        model = IsolationForest(contamination=factor / 100, random_state=42, n_jobs=1)
        model.fit(normalized)
        scores = -model.decision_function(normalized)
        flags = scores > 0
        plotted = scores
        limits = (0.0,)
    else:
        values = normalized[:, 0]
        if method == "IQR":
            p25, p75 = np.quantile(values, (0.25, 0.75))
            width = (p75 - p25) * factor
            low, high = p25 - width, p75 + width
        else:
            center = np.mean(values) if method == "Z-score" else np.median(values)
            spread = (
                np.std(values)
                if method == "Z-score"
                else np.median(np.abs(values - center)) * 1.4826
            )
            low, high = center - spread * factor, center + spread * factor
        flags = (values < low) | (values > high)
        scores = np.maximum(low - values, values - high)
        plotted = matrix[:, 0]
        with np.errstate(over="ignore"):
            limits = tuple(float(line * scales[0]) for line in (low, high))
    selected = np.flatnonzero(flags)
    top = selected
    if len(top):
        top = top[np.argsort(-scores[top], kind="stable")[:200]]
    indices = np.unique(
        np.r_[np.linspace(0, len(matrix) - 1, min(1500, len(matrix)), dtype=int), top]
    )
    chart = [(int(row_numbers[i]), float(plotted[i]), bool(flags[i])) for i in indices]
    examples = [
        (
            int(row_numbers[i]),
            *(float(value) for value in matrix[i]),
            *([float(scores[i])] if method == "Isolation Forest" else []),
        )
        for i in top
    ]
    return Anomalies(
        method,
        columns,
        len(matrix),
        total - len(matrix),
        len(selected),
        limits,
        chart,
        examples,
        row_numbers[selected],
        matrix[selected],
        scores[selected],
    )


@dataclass(frozen=True)
class Similarities:
    tested: int
    matches: int
    examples: list[tuple]
    histogram: list[tuple[str, int]]


def _normalize(value: str) -> str:
    stripped = "".join(
        char
        for char in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(char)
    )
    return " ".join(re.findall(r"[^\W_]+", stripped))


def similar_rows(path: Path, column: str, threshold: int, block: str | None = None) -> Similarities:
    if not 1 <= threshold <= 100:
        raise ValueError("El umbral debe estar entre 1 y 100.")
    with connection() as db:
        types = column_types(db, path)
        checked_columns(types, (column, block) if block else (column,))
        if types[column] != "VARCHAR":
            raise ValueError("Los duplicados aproximados requieren una columna de texto.")
        key = f"CAST({identifier(block)} AS VARCHAR)" if block else "''"
        rows = db.execute(
            f"SELECT row_number() OVER (), {identifier(column)}, {key} FROM read_parquet(?)",
            [str(path)],
        )
        groups = defaultdict(list)
        tested = 0
        while batch := rows.fetchmany(4096):
            for row, value, bucket in batch:
                if value is None or bucket is None:
                    continue
                normalized = _normalize(value)
                if normalized:
                    group = groups[bucket]
                    tested += len(group)
                    if tested > MAX_PAIRS:
                        raise ValueError(
                            f"El análisis supera {MAX_PAIRS:,} pares. Elegí una columna para "
                            "bloquear por coincidencia exacta y reducir las comparaciones."
                        )
                    group.append((row, value, normalized))
    heap = []
    bins = [0] * 5
    for group in groups.values():
        for (left, a, x), (right, b, y) in combinations(group, 2):
            score = fuzz.token_sort_ratio(x, y, score_cutoff=threshold)
            if not score:
                continue
            bins[min(4, int(score / 20))] += 1
            entry = (score, -left, -right, a, b)
            if len(heap) < 200:
                heappush(heap, entry)
            elif entry > heap[0]:
                heapreplace(heap, entry)
    examples = [
        (-left, a, -right, b, round(score, 2))
        for score, left, right, a, b in sorted(heap, reverse=True)
    ]
    labels = ("0–<20", "20–<40", "40–<60", "60–<80", "80–100")
    return Similarities(tested, sum(bins), examples, list(zip(labels, bins, strict=True)))


@dataclass(frozen=True)
class DatasetComparison:
    quality: Comparison
    changed: int | None
    keys: tuple[str, ...]
    key_examples: list[tuple]
    drift: tuple


def dataset_comparison(
    before: Path,
    after: Path,
    schemas: tuple[dict, dict],
    keys: tuple[str, ...] = (),
    *,
    thresholds=None,
) -> DatasetComparison:
    old, new = schemas

    def report(quality, changed=None, examples=()):
        options = {"thresholds": thresholds} if thresholds is not None else {}
        return DatasetComparison(
            quality,
            changed,
            keys,
            list(examples),
            compare_snapshots(before, after, quality, **options),
        )

    if not keys:
        return report(compare(before, after, old, new))
    with connection() as db:
        types_before, types_after = column_types(db, before), column_types(db, after)
        checked_columns(types_before, keys)
        checked_columns(types_after, keys)
        if any(types_before[key] != types_after[key] for key in keys):
            raise ValueError("Las claves deben tener el mismo tipo en los dos datasets.")
        key_fields = ", ".join(map(identifier, keys))
        for path, types in ((before, types_before), (after, types_after)):
            null_key = " OR ".join(missing(key, types[key]) for key in keys)
            invalid = db.execute(
                f"SELECT 1 FROM read_parquet(?) GROUP BY {key_fields} "
                f"HAVING {null_key} OR count(*) > 1 LIMIT 1",
                [str(path)],
            ).fetchone()
            if invalid:
                raise ValueError("Las claves de comparación deben ser únicas y no nulas.")
        fields = [
            name
            for name, kind in types_before.items()
            if types_after.get(name) == kind and name not in keys
        ]
        difference = (
            " OR ".join(
                f"a.{identifier(name)} IS DISTINCT FROM b.{identifier(name)}" for name in fields
            )
            or "FALSE"
        )
        present = identifier(keys[0])
        status = (
            f"CASE WHEN a.{present} IS NULL THEN 'Agregada' "
            f"WHEN b.{present} IS NULL THEN 'Eliminada' "
            f"WHEN {difference} THEN 'Modificada' ELSE 'Igual' END"
        )
        base = f"FROM read_parquet(?) a FULL JOIN read_parquet(?) b USING ({key_fields})"
        args = [str(before), str(after)]
        counts = dict(db.execute(f"SELECT {status}, count(*) {base} GROUP BY 1", args).fetchall())
        examples = db.execute(
            f"SELECT {status}, {key_fields} {base} WHERE ({status}) <> 'Igual' LIMIT 200", args
        ).fetchall()
        original = db.execute("SELECT * FROM read_parquet(?) LIMIT 25", [str(before)]).fetchall()
        revised = db.execute("SELECT * FROM read_parquet(?) LIMIT 25", [str(after)]).fetchall()
    results = Comparison(
        dashboard(before),
        dashboard(after),
        old,
        new,
        counts.get("Eliminada", 0),
        counts.get("Agregada", 0),
        original,
        revised,
    )
    return report(results, counts.get("Modificada", 0), examples)
