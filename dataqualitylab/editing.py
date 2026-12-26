"""Persistent table edits and checked conversions using lazy Polars plans."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from math import isfinite
from pathlib import Path

import polars as pl

from .engine import check_headers, derive_snapshot
from .repository import Catalog

TYPES = {
    "Texto": pl.String,
    "Entero (64 bits)": pl.Int64,
    "Número decimal (flotante)": pl.Float64,
    "Booleano": pl.Boolean,
    "Fecha": pl.Date,
    "Fecha y hora": pl.Datetime("us"),
}
BOOL_TEXT = {"true": True, "false": False, "1": True, "0": False, "verdadero": True, "falso": False}
ACTIONS = {
    "edit_cell": "celda editada",
    "add_row": "fila agregada",
    "delete_row": "fila eliminada",
    "add_column": "columna agregada",
    "rename_column": "columna renombrada",
    "delete_column": "columna eliminada",
    "convert": "tipo convertido",
    "deduplicate": "duplicados tratados",
    "join": "join",
    "concat": "concatenación",
    "group": "agrupación",
    "pivot": "pivot",
    "unpivot": "unpivot",
    "sql": "consulta SQL",
}


def persist(catalog, dataset, frame: pl.LazyFrame, action: str, affected: int, **details):
    return derive_snapshot(
        catalog,
        dataset,
        {"action": action, **details},
        affected,
        frame.sink_parquet,
        name=f"{Path(dataset['source']).name} · {ACTIONS[action]}",
    )


def unique_label(names, initial: str) -> str:
    while initial in names:
        initial += "_"
    return initial


def parse_cell(value: str | None, kind):
    if value is None:
        return None
    text = value.strip()
    try:
        if kind == pl.String:
            return value
        if kind.is_integer():
            return int(text)
        if kind.is_float():
            result = float(text)
            if isfinite(result):
                return result
        elif kind.is_decimal():
            result = Decimal(text)
            if result.is_finite():
                with localcontext() as context:
                    context.prec = max(context.prec, len(result.as_tuple().digits))
                    if result.normalize().as_tuple().exponent >= -kind.scale:
                        return result
        elif kind == pl.Boolean and text.lower() in BOOL_TEXT:
            return BOOL_TEXT[text.lower()]
        elif kind == pl.Date:
            return date.fromisoformat(text)
        elif kind.base_type() == pl.Datetime:
            result = datetime.fromisoformat(text)
            if (result.utcoffset() is None) == (kind.time_zone is None):
                return result
        elif kind == pl.Time:
            result = time.fromisoformat(text)
            if result.utcoffset() is None:
                return result
        elif kind.base_type() == pl.Duration:
            return timedelta(microseconds=int(text))
    except (ValueError, InvalidOperation, OverflowError) as error:
        raise ValueError(f"Valor incompatible con {kind}.") from error
    raise ValueError(f"Valor incompatible con {kind}. Convierte la columna si necesitas otro tipo.")


def edit(
    catalog: Catalog,
    dataset: dict,
    action: str,
    *,
    column: str = "",
    row: int | None = None,
    value: str | None = None,
    target: str = "",
) -> str:
    path = catalog.parquet(dataset["id"])
    frame = pl.scan_parquet(path)
    schema = frame.collect_schema()
    rows = dataset["rows"]
    details = {"column": column}
    if action in {"edit_cell", "delete_row"} and (row is None or not 0 <= row < rows):
        raise ValueError("Selecciona una fila válida.")
    if action in {"edit_cell", "rename_column", "delete_column"} and column not in schema:
        raise ValueError("Selecciona una columna válida.")
    count = 1
    index = unique_label(schema, "__row")
    match action:
        case "edit_cell":
            kind = schema[column]
            parsed = parse_cell(value, kind)
            # Construct the scalar eagerly so overflows raise before the write.
            scalar = pl.Series([parsed], dtype=kind, strict=True)
            if parsed is not None and kind.is_float() and not isfinite(scalar[0]):
                raise ValueError(f"El valor excede el rango de {kind}.")
            frame = (
                frame.with_row_index(index)
                .with_columns(
                    pl.when(pl.col(index) == row)
                    .then(pl.lit(scalar[0], dtype=kind))
                    .otherwise(pl.col(column))
                    .alias(column)
                )
                .drop(index)
            )
            details.update(row=row + 1, value=value)
        case "add_row":
            blank = pl.DataFrame(
                {name: pl.Series([None], dtype=kind) for name, kind in schema.items()}
            ).lazy()
            frame = pl.concat([frame, blank])
        case "delete_row":
            frame = frame.with_row_index(index).filter(pl.col(index) != row).drop(index)
            details["row"] = row + 1
        case "add_column":
            check_headers([*schema, column])
            if target not in TYPES:
                raise ValueError("Selecciona el tipo de la nueva columna.")
            frame = frame.with_columns(pl.lit(None, dtype=TYPES[target]).alias(column))
            details["target"] = target
            count = rows
        case "rename_column":
            check_headers([target if name == column else name for name in schema])
            if column == target:
                raise ValueError("Escribe un nombre diferente.")
            frame = frame.rename({column: target})
            details["target"] = target
            count = rows
        case "delete_column":
            if len(schema) == 1:
                raise ValueError("El dataset debe conservar al menos una columna.")
            frame = frame.drop(column)
            count = rows
        case _:
            raise ValueError("Operación de edición desconocida.")
    return persist(catalog, dataset, frame, action, count, **details)


def _conversion(kind, target, name):
    col = pl.col(name)
    base = col
    if kind == pl.String and target != pl.String:
        trimmed = col.str.strip_chars()
        base = pl.when(trimmed == "").then(None).otherwise(trimmed)
    if kind.is_float():
        base = col.fill_nan(None)

    if target == pl.String or kind == pl.Null or kind == target:
        return base, base.cast(target, strict=False), pl.lit(False)
    if kind.is_nested() or kind in {pl.Binary, pl.Object, pl.Time}:
        raise ValueError("La conversión de este tipo no está disponible.")
    if kind == pl.String and target == pl.Boolean:
        converted = base.str.to_lowercase().replace_strict(
            BOOL_TEXT, default=None, return_dtype=pl.Boolean
        )
    elif kind == pl.String and target == pl.Date:
        converted = base.str.to_date("%Y-%m-%d", strict=False)
    elif kind == pl.String and target.base_type() == pl.Datetime:
        converted = base.str.replace("T", " ").str.to_datetime("%Y-%m-%d %H:%M:%S%.f", strict=False)
    elif target in {pl.Date, pl.Datetime("us")} and kind.base_type() not in {pl.Date, pl.Datetime}:
        raise ValueError("Convierte fechas desde texto ISO o desde un tipo de fecha.")
    elif kind.base_type() in {pl.Date, pl.Datetime, pl.Duration} and target.is_numeric():
        raise ValueError("Convierte primero a texto si necesitas cambiar el formato de una fecha.")
    else:
        converted = base.cast(target, strict=False)

    lossy = pl.lit(False)
    if kind.is_numeric() and target in {pl.Int64, pl.Float64, pl.Boolean}:
        lossy = converted.cast(kind, strict=False).ne_missing(base)
    if kind.base_type() == pl.Datetime and target in {pl.Date, pl.Datetime("us")}:
        lossy = converted.cast(kind, strict=False).ne_missing(base)
    if target == pl.Float64:
        lossy |= ~converted.is_finite().fill_null(True)
    return base, converted, lossy


@dataclass(frozen=True)
class ConversionPreview:
    valid: int
    missing: int
    invalid: int
    examples: list[tuple]
    invalid_examples: list[str]


def _conversion_frame(path: Path, column: str, target: str):
    frame = pl.scan_parquet(path)
    schema = frame.collect_schema()
    if column not in schema or target not in TYPES:
        raise ValueError("Selecciona una columna y un tipo de destino válidos.")
    kind = schema[column]
    dtype = TYPES[target]
    if kind == dtype:
        raise ValueError("La columna ya tiene ese tipo.")
    base, converted, lossy = _conversion(kind, dtype, column)
    invalid = base.is_not_null() & (converted.is_null() | lossy)
    return frame, base, converted, invalid


def preview_conversion(path: Path, column: str, target: str) -> ConversionPreview:
    frame, base, converted, invalid = _conversion_frame(path, column, target)
    valid, nulls, errors = (
        frame.select(
            (base.is_not_null() & ~invalid).sum().alias("valid"),
            base.is_null().sum().alias("nulls"),
            invalid.sum().alias("invalid"),
        )
        .collect(engine="streaming")
        .row(0)
    )
    examples = (
        frame.filter(base.is_not_null() & ~invalid)
        .select(pl.col(column).alias("before"), converted.alias("after"))
        .head(6)
        .collect()
        .rows()
    )
    bad = frame.filter(invalid).select(pl.col(column)).head(6).collect().to_series().to_list()
    return ConversionPreview(valid, nulls, errors, examples, list(map(str, bad)))


def convert_column(catalog: Catalog, dataset: dict, column: str, target: str) -> str:
    path = catalog.parquet(dataset["id"])
    preview = preview_conversion(path, column, target)
    if preview.invalid:
        raise ValueError(f"{preview.invalid:,} valores no se pueden convertir sin pérdida.")
    frame, _, converted, _ = _conversion_frame(path, column, target)
    return persist(
        catalog,
        dataset,
        frame.with_columns(converted.alias(column)),
        "convert",
        preview.valid,
        column=column,
        target=target,
    )


@dataclass(frozen=True)
class DuplicateReport:
    groups: int
    members: int
    excess: int
    sample: list[tuple]


def _keys(frame: pl.LazyFrame, columns: tuple[str, ...]):
    schema = frame.collect_schema()
    if not columns or len(set(columns)) != len(columns) or not set(columns) <= schema.keys():
        raise ValueError("Selecciona al menos una columna de comparación.")
    group_size = unique_label(schema, "__count")
    return frame.group_by(columns).len(name=group_size).filter(pl.col(group_size) > 1), group_size


def duplicates(path: Path, columns: tuple[str, ...]) -> DuplicateReport:
    groups, size = _keys(pl.scan_parquet(path), columns)
    amount, members = (
        groups.select(pl.len().alias("groups"), pl.col(size).sum())
        .collect(engine="streaming")
        .row(0)
    )
    sample = groups.sort(size, descending=True).limit(30).collect().rows()
    return DuplicateReport(amount, members, members - amount, sample)


def deduplicate(catalog: Catalog, dataset: dict, columns: tuple[str, ...], keep: str) -> str:
    if keep not in {"first", "last", "none"}:
        raise ValueError("Selecciona qué registros preservar.")
    path = catalog.parquet(dataset["id"])
    report = duplicates(path, columns)
    if not report.excess:
        raise ValueError("Las columnas elegidas no tienen duplicados.")
    frame = pl.scan_parquet(path).unique(subset=columns, keep=keep, maintain_order=True)
    return persist(
        catalog,
        dataset,
        frame,
        "deduplicate",
        report.members if keep == "none" else report.excess,
        columns=columns,
        keep=keep,
    )
