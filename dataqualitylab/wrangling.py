"""Lazy relational transformations over immutable project datasets."""

from dataclasses import asdict, dataclass
from pathlib import Path

import polars as pl

from .engine import check_headers, derive_snapshot
from .repository import Catalog

JOIN_KINDS = {
    "inner": "INNER",
    "left": "LEFT",
    "right": "RIGHT",
    "full": "FULL OUTER",
    "cross": "CROSS",
    "semi": "SEMI",
    "anti": "ANTI",
}
CONCAT_KINDS = {
    "vertical": "Vertical (mismas columnas)",
    "diagonal": "Vertical (unión de columnas)",
    "horizontal": "Horizontal (por posición)",
}
FUNCTIONS = ("SUM", "AVG", "MIN", "MAX", "MEDIAN", "COUNT", "COUNT DISTINCT", "COUNT ROWS")
MAX_PIVOT_LEVELS = 1000


@dataclass(frozen=True)
class Join:
    how: str
    left_keys: tuple[str, ...] = ()
    right_keys: tuple[str, ...] = ()
    suffix: str = "_der"


@dataclass(frozen=True)
class Concat:
    how: str
    suffix: str = "_der"


@dataclass(frozen=True)
class Aggregate:
    function: str
    column: str = ""
    name: str = ""


@dataclass(frozen=True)
class Group:
    keys: tuple[str, ...]
    aggregates: tuple[Aggregate, ...]


@dataclass(frozen=True)
class Pivot:
    keys: tuple[str, ...]
    category: str
    value: str
    function: str


@dataclass(frozen=True)
class Unpivot:
    columns: tuple[str, ...]
    variable: str = "variable"
    value: str = "valor"


Operation = Join | Concat | Group | Pivot | Unpivot


@dataclass(frozen=True)
class JoinCounts:
    left_matched: int
    right_matched: int
    left_unmatched: int
    right_unmatched: int
    left_duplicate_keys: int
    right_duplicate_keys: int
    cardinality: str
    rows: int


@dataclass(frozen=True)
class Preview:
    columns: tuple[tuple[str, str], ...]
    rows: int
    sample: list[tuple]
    join: JoinCounts | None = None


def _check(schema, columns, *, required=True):
    if (
        (required and not columns)
        or len(columns) != len(set(columns))
        or not set(columns) <= schema.keys()
    ):
        raise ValueError("Selecciona columnas válidas y sin repetir.")


def _aggregate(schema, spec: Aggregate, values=None):
    function = spec.function
    if function not in FUNCTIONS:
        raise ValueError("Selecciona una función disponible.")
    if function == "COUNT ROWS":
        return pl.len() if values is None else values.len()
    _check(schema, (spec.column,))
    kind = schema[spec.column]
    col = pl.col(spec.column) if values is None else values
    if kind.is_float():
        col = col.fill_nan(None)
    if function in {"SUM", "AVG", "MEDIAN"} and not (kind.is_numeric() or kind == pl.Null):
        raise ValueError(
            f"{function} requiere una columna numérica. Convierte «{spec.column}» primero."
        )
    if function == "SUM":
        if kind.is_integer():
            col = col.cast(pl.Decimal(38, 0))
        if kind == pl.Null:
            col = col.cast(pl.Float64)
        return pl.when(col.count() > 0).then(col.sum()).otherwise(None)
    if function == "AVG":
        return col.mean()
    if function == "MEDIAN":
        return col.median()
    if function == "MIN":
        return col.min()
    if function == "MAX":
        return col.max()
    if function == "COUNT":
        return col.count()
    return col.drop_nulls().n_unique()


def _aggregate_name(spec: Aggregate):
    if spec.name.strip():
        return spec.name.strip()
    function = spec.function.lower().replace(" ", "_")
    return f"{function}_{spec.column}" if spec.column else function


def _join_keys(left, right, operation: Join):
    ls, rs = left.collect_schema(), right.collect_schema()
    if operation.how not in JOIN_KINDS:
        raise ValueError("Elige un tipo de join válido.")
    if operation.how != "cross":
        _check(ls, operation.left_keys)
        _check(rs, operation.right_keys)
        if len(operation.left_keys) != len(operation.right_keys):
            raise ValueError("El join requiere la misma cantidad de claves en ambos datasets.")
        for a, b in zip(operation.left_keys, operation.right_keys, strict=True):
            if ls[a] != rs[b]:
                raise ValueError(f"Tipos incompatibles en «{a}» ({ls[a]}) y «{b}» ({rs[b]}).")
    if not operation.suffix.strip():
        raise ValueError("Escribe un sufijo para nombres de columna repetidos.")


def _join_counts(left, right, operation: Join) -> JoinCounts:
    n_left = left.select(pl.len()).collect().item()
    n_right = right.select(pl.len()).collect().item()
    how = operation.how
    if how == "cross":
        return JoinCounts(
            n_left if n_right else 0,
            n_right if n_left else 0,
            0 if n_right else n_left,
            0 if n_left else n_right,
            0,
            0,
            "Producto cartesiano",
            n_left * n_right,
        )
    keys = [f"key_{i}" for i in range(len(operation.left_keys))]

    def counts(frame, selected, alias):
        expressions = []
        schema = frame.collect_schema()
        for source, name in zip(selected, keys, strict=True):
            column = pl.col(source)
            expressions.append(
                (column.fill_nan(None) if schema[source].is_float() else column).alias(name)
            )
        return frame.select(expressions).drop_nulls().group_by(keys).len(name=alias)

    left_groups = counts(left, operation.left_keys, "left_n")
    right_groups = counts(right, operation.right_keys, "right_n")
    stats = (
        left_groups.join(right_groups, on=keys, how="full", coalesce=True)
        .select(
            pl.when(pl.col("right_n").is_not_null()).then(pl.col("left_n")).sum().alias("lm"),
            pl.when(pl.col("left_n").is_not_null()).then(pl.col("right_n")).sum().alias("rm"),
            (pl.col("left_n").cast(pl.Int128) * pl.col("right_n").cast(pl.Int128))
            .sum()
            .alias("pairs"),
            (pl.col("left_n") > 1).sum().alias("ld"),
            (pl.col("right_n") > 1).sum().alias("rd"),
            pl.col("left_n").filter(pl.col("right_n").is_not_null()).max().alias("lmax"),
            pl.col("right_n").filter(pl.col("left_n").is_not_null()).max().alias("rmax"),
        )
        .collect(engine="streaming")
        .row(0)
    )
    lm, rm, pairs, ld, rd, lmax, rmax = stats
    left_only, right_only = n_left - lm, n_right - rm
    rows = {
        "inner": pairs,
        "left": pairs + left_only,
        "right": pairs + right_only,
        "full": pairs + left_only + right_only,
        "semi": lm,
        "anti": left_only,
    }[how]
    cardinality = (
        "Sin coincidencias"
        if not pairs
        else (("N" if lmax > 1 else "1") + ":" + ("N" if rmax > 1 else "1"))
    )
    return JoinCounts(lm, rm, left_only, right_only, ld, rd, cardinality, rows)


def _join_plan(left, right, operation: Join):
    _join_keys(left, right, operation)
    if operation.how == "cross":
        return left.join(right, how="cross", suffix=operation.suffix, maintain_order="left_right")

    def with_normalized_keys(frame, keys):
        # A NaN key behaves like NULL. Retain the original values in the output.
        schema = frame.collect_schema()
        result = []
        for key in keys:
            expr = pl.col(key)
            result.append(expr.fill_nan(None) if schema[key].is_float() else expr)
        return result

    left_on = with_normalized_keys(left, operation.left_keys)
    right_on = with_normalized_keys(right, operation.right_keys)
    # Column expressions require retaining both keys when any key is normalized.
    coalesce = not any(left.collect_schema()[key].is_float() for key in operation.left_keys)
    return left.join(
        right,
        how=operation.how,
        left_on=left_on,
        right_on=right_on,
        coalesce=coalesce,
        suffix=operation.suffix,
        maintain_order="left_right",
    )


def _concat_plan(left, right, operation: Concat):
    ls, rs = left.collect_schema(), right.collect_schema()
    if operation.how == "horizontal":
        used = {name.casefold() for name in ls}
        rename = {}
        if not operation.suffix.strip():
            raise ValueError("Escribe un sufijo para nombres de columna repetidos.")
        for name in rs:
            candidate = name
            while candidate.casefold() in used:
                candidate += operation.suffix
            rename[name] = candidate
            used.add(candidate.casefold())
        return pl.concat([left, right.rename(rename)], how="horizontal_extend")
    if operation.how not in {"vertical", "diagonal"}:
        raise ValueError("Elige un tipo de concatenación válido.")
    if operation.how == "vertical" and ls.keys() != rs.keys():
        raise ValueError("La concatenación estricta requiere las mismas columnas.")
    for name in ls.keys() & rs.keys():
        if ls[name] != rs[name]:
            raise ValueError(f"Tipos diferentes en «{name}». Iguala el tipo antes de concatenar.")
    if operation.how == "vertical":
        return pl.concat([left, right.select(list(ls))], how="vertical")
    return pl.concat([left, right], how="diagonal")


def _group_plan(frame, operation: Group):
    schema = frame.collect_schema()
    _check(schema, operation.keys, required=False)
    if not operation.aggregates:
        raise ValueError("Agrega al menos una medida.")
    names = [_aggregate_name(spec) for spec in operation.aggregates]
    check_headers([*operation.keys, *names])
    measures = [
        _aggregate(schema, spec).alias(name)
        for spec, name in zip(operation.aggregates, names, strict=True)
    ]
    if operation.keys:
        return frame.group_by(operation.keys, maintain_order=True).agg(measures)
    return frame.select(measures)


def _pivot_plan(frame, operation: Pivot):
    schema = frame.collect_schema()
    keys, category, value = operation.keys, operation.category, operation.value
    if operation.function == "COUNT ROWS":
        value = category
        _check(schema, (*keys, category))
    else:
        _check(schema, (*keys, category, value))
    category_type = schema[category]
    if category_type.is_nested() or category_type == pl.Binary:
        raise ValueError("La categoría del pivot debe ser escalar.")
    levels = (
        frame.select(pl.col(category).unique(maintain_order=True))
        .limit(MAX_PIVOT_LEVELS + 1)
        .collect()
        .to_series()
        .to_list()
    )
    if not levels:
        raise ValueError("El pivot requiere al menos una categoría.")
    if len(levels) > MAX_PIVOT_LEVELS:
        raise ValueError(f"El pivot admite hasta {MAX_PIVOT_LEVELS} categorías por operación.")
    used = {key.casefold() for key in keys}
    headings = []
    for level in levels:
        label = "(nulo)" if level is None else str(level)
        if not label.strip():
            label = "(vacío)"
        heading, duplicate = label, 2
        while heading.casefold() in used:
            heading = f"{label}_{duplicate}"
            duplicate += 1
        headings.append(heading)
        used.add(heading.casefold())
    values = pl.col(value)
    spec = Aggregate(operation.function, value)
    expressions = [
        _aggregate(
            schema,
            spec,
            values.filter(pl.col(category).eq_missing(pl.lit(level, dtype=category_type))),
        ).alias(heading)
        for level, heading in zip(levels, headings, strict=True)
    ]
    return (
        frame.group_by(keys, maintain_order=True).agg(expressions)
        if keys
        else frame.select(expressions)
    )


def _unpivot_plan(frame, operation: Unpivot):
    schema = frame.collect_schema()
    _check(schema, operation.columns)
    keys = [name for name in schema if name not in operation.columns]
    check_headers([*keys, operation.variable, operation.value])
    kinds = {schema[column] for column in operation.columns} - {pl.Null}
    if len(kinds) > 1:
        raise ValueError("Las columnas a pasar a filas deben tener un tipo común.")
    return frame.unpivot(
        on=operation.columns,
        index=keys,
        variable_name=operation.variable,
        value_name=operation.value,
    )


def _plan(catalog: Catalog, left_id: str, operation: Operation, right_id: str | None):
    left = pl.scan_parquet(catalog.parquet(left_id))
    if isinstance(operation, (Join, Concat)):
        if right_id is None:
            raise ValueError("Selecciona el segundo dataset.")
        right = pl.scan_parquet(catalog.parquet(right_id))
        frame = (
            _join_plan(left, right, operation)
            if isinstance(operation, Join)
            else (_concat_plan(left, right, operation))
        )
    elif isinstance(operation, Group):
        frame = _group_plan(left, operation)
    elif isinstance(operation, Pivot):
        frame = _pivot_plan(left, operation)
    else:
        frame = _unpivot_plan(left, operation)
    check_headers(list(frame.collect_schema()))
    return frame


def preview(
    catalog: Catalog, left_id: str, operation: Operation, right_id: str | None = None
) -> Preview:
    frame = _plan(catalog, left_id, operation, right_id)
    schema = tuple((name, str(kind)) for name, kind in frame.collect_schema().items())
    if isinstance(operation, Join):
        counts = _join_counts(
            pl.scan_parquet(catalog.parquet(left_id)),
            pl.scan_parquet(catalog.parquet(right_id)),
            operation,
        )
        rows = counts.rows
    else:
        counts = None
        rows = frame.select(pl.len()).collect(engine="streaming").item()
    sample = frame.head(25).collect(engine="streaming").rows() if rows <= 500_000 else []
    return Preview(schema, rows, sample, counts)


OPERATION_NAMES = {
    Join: "Join",
    Concat: "Concatenación",
    Group: "Agrupación",
    Pivot: "Pivot",
    Unpivot: "Unpivot",
}


def apply_operation(
    catalog: Catalog,
    dataset: dict,
    operation: Operation,
    report: Preview,
    right_id: str | None = None,
    name: str = "",
) -> str:
    frame = _plan(catalog, dataset["id"], operation, right_id)
    action = type(operation).__name__.lower()
    title = name.strip() or f"{Path(dataset['source']).name} · {OPERATION_NAMES[type(operation)]}"
    return derive_snapshot(
        catalog,
        dataset,
        {"action": action, "right_dataset": right_id, **asdict(operation)},
        report.rows,
        frame.sink_parquet,
        name=title,
    )
