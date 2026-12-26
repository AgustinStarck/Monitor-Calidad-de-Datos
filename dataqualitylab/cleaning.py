"""Non-destructive missing-data operations on the selected dataset."""

import math
from dataclasses import asdict, dataclass
from pathlib import Path

from .engine import derive_snapshot
from .filters import comparison_value
from .quality import (
    FLOAT_TYPES,
    INTEGER_TYPES,
    checked_columns,
    column_types,
    connection,
    family,
    identifier,
    missing,
)
from .repository import Catalog


@dataclass(frozen=True)
class Cleaning:
    action: str
    columns: tuple[str, ...]
    value: str = ""


def _predicate(types: dict[str, str], operation: Cleaning) -> str:
    checked_columns(types, operation.columns)
    if operation.action not in {"delete", "constant", "mode", "mean", "median"}:
        raise ValueError("Método de limpieza no disponible.")
    if operation.action != "delete" and len(operation.columns) != 1:
        raise ValueError("El relleno se aplica a una columna por vez.")
    return " OR ".join(missing(column, types[column]) for column in operation.columns)


def affected_rows(path: Path, operation: Cleaning) -> int:
    with connection() as db:
        predicate = _predicate(column_types(db, path), operation)
        return db.execute(
            f"SELECT count(*) FROM read_parquet(?) WHERE {predicate}", [str(path)]
        ).fetchone()[0]


def _replacement(db, path: Path, name: str, kind: str, operation: Cleaning):
    col = identifier(name)
    if operation.action == "constant":
        if kind in INTEGER_TYPES | FLOAT_TYPES | {"BOOLEAN", "VARCHAR"} or kind.startswith(
            "DECIMAL("
        ):
            value = comparison_value(operation.value, kind)
        elif family(kind) == "Temporales":
            value = operation.value
        else:
            raise ValueError("El relleno constante requiere una columna de tipo escalar.")
        if isinstance(value, str) and not value.strip():
            raise ValueError("El valor de relleno no puede estar vacío.")
        converted = db.execute(f"SELECT CAST(? AS {kind})", [value]).fetchone()[0]
        if kind in FLOAT_TYPES and not math.isfinite(converted):
            raise ValueError("El valor de relleno debe ser finito.")
        if kind.startswith("DECIMAL(") and converted != value:
            raise ValueError("El relleno excede la escala decimal de la columna.")
        return converted

    condition = f"NOT {missing(name, kind)}"
    if kind in FLOAT_TYPES:
        condition += f" AND isfinite({col})"
    if operation.action == "mode":
        expression = f"mode({col} ORDER BY {col})"
    else:
        if kind not in FLOAT_TYPES:
            raise ValueError("Media y mediana requieren una columna decimal de tipo flotante.")
        function = "avg" if operation.action == "mean" else "median"
        expression = f"{function}({col})"
    value = db.execute(
        f"SELECT {expression} FROM read_parquet(?) WHERE {condition}", [str(path)]
    ).fetchone()[0]
    if value is None or (kind in FLOAT_TYPES and not math.isfinite(value)):
        raise ValueError("La columna no tiene valores utilizables para calcular el relleno.")
    return value


def clean_dataset(catalog: Catalog, dataset: dict, operation: Cleaning) -> str:
    path = catalog.parquet(dataset["id"])
    affected = affected_rows(path, operation)
    if not affected:
        raise ValueError("Las columnas seleccionadas no tienen faltantes.")

    def write(pending: Path) -> None:
        with connection() as db:
            types = column_types(db, path)
            predicate = _predicate(types, operation)
            if operation.action == "delete":
                result = db.sql(
                    f"SELECT * FROM read_parquet(?) WHERE NOT ({predicate})", params=[str(path)]
                )
            else:
                name = operation.columns[0]
                col, kind = identifier(name), types[name]
                value = _replacement(db, path, name, kind, operation)
                result = db.sql(
                    f"SELECT * REPLACE (CASE WHEN {predicate} THEN CAST(? AS {kind}) "
                    f"ELSE {col} END AS {col}) FROM read_parquet(?)",
                    params=[value, str(path)],
                )
            result.write_parquet(str(pending))

    action = "sin filas faltantes" if operation.action == "delete" else "relleno aplicado"
    return derive_snapshot(
        catalog, dataset, asdict(operation), affected, write, name=f"{dataset['name']} · {action}"
    )
