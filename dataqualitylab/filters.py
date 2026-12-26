"""Structured filters, paginated DuckDB execution, and standalone code export."""

import math
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal, InvalidOperation, localcontext
from pathlib import Path

from .editing import unique_label
from .filter_scripts import ARROW_OUTPUT, postgres_body, script_header
from .quality import (
    FLOAT_TYPES,
    INTEGER_TYPES,
    WHITESPACE,
    checked_columns,
    column_types,
    connection,
    identifier,
    literal,
    missing,
)

OPERATORS = {
    "=": "eq",
    "!=": "ne",
    ">": "gt",
    ">=": "ge",
    "<": "lt",
    "<=": "le",
    "Contiene": "",
    "Es faltante": "",
    "Está presente": "",
}


@dataclass(frozen=True)
class Condition:
    column: str
    operator: str
    value: str = ""


@dataclass(frozen=True)
class Filter:
    columns: tuple[str, ...]
    conditions: tuple[Condition, ...] = ()
    match_all: bool = True


def comparison_value(value: str, kind: str):
    if kind == "VARCHAR":
        return value
    if kind == "BOOLEAN":
        choices = {
            "true": True,
            "false": False,
            "1": True,
            "0": False,
            "verdadero": True,
            "falso": False,
        }
        if value.strip().lower() in choices:
            return choices[value.strip().lower()]
        raise ValueError("Usa verdadero o falso para una columna booleana.")
    try:
        if kind in INTEGER_TYPES:
            result = int(value)
            if -(2**127) <= result < 2**128:
                return result
        elif kind in FLOAT_TYPES:
            result = float(value)
            if math.isfinite(result):
                return result
        elif kind.startswith("DECIMAL("):
            result = Decimal(value)
            if result.is_finite() and result.adjusted() < 38 and result.as_tuple().exponent >= -38:
                return result
        else:
            raise ValueError("Este tipo admite los filtros de faltantes y presentes.")
    except (ValueError, InvalidOperation) as error:
        raise ValueError(f"Comparación no válida para {kind}: {value!r}.") from error
    raise ValueError(f"Valor fuera del rango permitido para {kind}.")


def _decimal_comparison(column: str, op: str, value: Decimal, kind: str) -> str:
    precision, scale = map(int, kind[8:-1].split(","))
    with localcontext() as context:
        context.prec = 100
        maximum = Decimal(10**precision - 1).scaleb(-scale)
        if value < -maximum:
            return str(op in {">", ">=", "!="}).upper()
        if value > maximum:
            return str(op in {"<", "<=", "!="}).upper()
        bound = value.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_FLOOR)
    if value != bound:
        if op in {"=", "!="}:
            return str(op == "!=").upper()
        op = "<=" if op in {"<", "<="} else ">"
    return f"{column} {op} CAST({literal(format(bound, 'f'))} AS {kind})"


def _comparison(condition: Condition, kind: str):
    """Produce the equivalent SQL and pandas expressions from one validated condition."""
    op = condition.operator
    if op not in OPERATORS:
        raise ValueError("Operador de filtro no disponible.")
    name = condition.column
    col = identifier(name)
    pandas_col = f"df[{name!r}]"
    sql_missing = missing(name, kind)
    pandas_missing = f"{pandas_col}.isna()"
    if kind == "VARCHAR":
        pandas_missing += f" | {pandas_col}.str.fullmatch({WHITESPACE!r}, na=False)"
    if kind in FLOAT_TYPES:
        pandas_missing += f" | {pandas_col}.ne({pandas_col}).fillna(False)"
    if op == "Es faltante":
        return sql_missing, f"({pandas_missing})"
    if op == "Está presente":
        return f"NOT {sql_missing}", f"~({pandas_missing})"
    raw = comparison_value(condition.value, kind)
    if op == "Contiene":
        if kind != "VARCHAR":
            raise ValueError("Contiene solo se aplica a columnas de texto.")
        sql = f"contains({col}, {literal(raw)})"
        pandas = f"{pandas_col}.str.contains({raw!r}, regex=False, na=False)"
    else:
        if kind in FLOAT_TYPES:
            col = f"CAST({col} AS DOUBLE)"
            pandas_col += '.astype("double[pyarrow]")'
        sql_value = literal(raw) if isinstance(raw, str) else str(raw)
        if isinstance(raw, Decimal):
            sql_value = format(raw, "f")
        pandas_value = repr(raw)
        if isinstance(raw, Decimal) or kind in INTEGER_TYPES:
            # Python comparisons preserve exact integer and decimal thresholds.
            pandas = (
                f"{pandas_col}.astype(object).map("
                f"lambda value: value is not pd.NA and operator.{OPERATORS[op]}(value, "
                f"{pandas_value})).fillna(False)"
            )
            if kind in INTEGER_TYPES:
                sql_value = f"{sql_value}::UHUGEINT" if raw >= 2**127 else f"({sql_value})::HUGEINT"
                # Arrow uint64 and DuckDB HUGEINT use a different common type
                # only for thresholds beyond the source type's representable range.
                if kind != "UHUGEINT" and raw >= 2**127:
                    sql = "TRUE" if op in {"!=", "<", "<="} else "FALSE"
                    return f"(NOT {sql_missing} AND {sql})", f"(~({pandas_missing}) & {pandas})"
        else:
            pandas = f"{pandas_col}.{OPERATORS[op]}({pandas_value}).fillna(False)"
        sql = (
            _decimal_comparison(col, op, raw, kind)
            if isinstance(raw, Decimal)
            else f"{col} {op} {sql_value}"
        )
    return f"(NOT {sql_missing} AND {sql})", f"(~({pandas_missing}) & {pandas})"


def _compile(types: dict[str, str], spec: Filter) -> tuple[str, str, str]:
    checked_columns(types, spec.columns)
    sql, pandas = [], []
    for condition in spec.conditions:
        checked_columns(types, (condition.column,))
        sql_item, pandas_item = _comparison(condition, types[condition.column])
        sql.append(sql_item)
        pandas.append(pandas_item)
    projection = ", ".join(map(identifier, spec.columns))
    sql_join = " AND " if spec.match_all else " OR "
    pandas_join = " & " if spec.match_all else " | "
    return projection, sql_join.join(sql) or "TRUE", pandas_join.join(pandas)


def filter_select(db, path: Path, spec: Filter) -> str:
    projection, where, _ = _compile(column_types(db, path), spec)
    return f"SELECT {projection} FROM read_parquet(?) WHERE {where}"


def filter_page(path: Path, spec: Filter, offset: int, limit: int, *, count: bool = False):
    if offset < 0 or not 1 <= limit <= 1000:
        raise ValueError("Página fuera del rango permitido.")
    with connection() as db:
        query = filter_select(db, path, spec)
        rows = db.execute(
            f"{query} LIMIT ? OFFSET ?",
            [str(path), limit, offset],
        ).fetchall()
        total = None
        if count:
            total = db.execute(f"SELECT count(*) FROM ({query})", [str(path)]).fetchone()[0]
    return rows, total


@dataclass(frozen=True)
class FilterCode:
    sql: str
    pandas: str
    duckdb: str
    postgres: str


PG_WHITESPACE = (
    "\t\n\v\f\r \u0085\u00a0\u1680"
    + "".join(map(chr, range(0x2000, 0x200B)))
    + "\u2028\u2029\u202f\u205f\u3000"
)


def _pg_type(kind: str) -> str | None:
    if kind in INTEGER_TYPES or kind.startswith("DECIMAL("):
        return "numeric"
    if kind in FLOAT_TYPES:
        return "double precision"
    return {"VARCHAR": 'text COLLATE "C"', "BOOLEAN": "boolean"}.get(kind)


def _pg_predicate(condition: Condition, kind: str) -> str:
    col = identifier(condition.column)
    absent = f"{col} IS NULL"
    if kind == "VARCHAR":
        absent += f" OR btrim({col}, {literal(PG_WHITESPACE)}) = ''"
    if kind in FLOAT_TYPES:
        absent += f" OR {col} = 'NaN'::double precision"
    if condition.operator == "Es faltante":
        return f"({absent})"
    if condition.operator == "Está presente":
        return f"NOT ({absent})"
    value = comparison_value(condition.value, kind)
    if condition.operator == "Contiene":
        predicate = f"strpos({col}, {literal(value)}) > 0"
    else:
        if isinstance(value, str):
            bound = literal(value)
        elif isinstance(value, bool):
            bound = str(value).upper()
        elif kind in FLOAT_TYPES:
            # PostgreSQL orders NaN above finite values. The missing guard excludes it.
            bound = f"{literal(str(value))}::double precision"
        else:
            bound = f"{literal(str(value))}::numeric"
        predicate = f"{col} {condition.operator} {bound}"
    return f"(NOT ({absent}) AND {predicate})"


def export_code(
    path: Path, spec: Filter, csv_options: dict | None = None, *, original_suffix: str | None = None
) -> FilterCode:
    with connection() as db:
        types = column_types(db, path)
        projection, where, mask = _compile(types, spec)
    suffix = original_suffix or (".csv" if csv_options is not None else "")
    selection = f"\nWHERE {where}" if spec.conditions else ""
    filename = "datos.parquet"
    sql = (
        "-- Ejecutá desde la carpeta que contiene el archivo de datos.\n"
        f"SELECT {projection}\nFROM read_parquet({literal(filename)}){selection};\n"
    )
    duck_select = f"SELECT {projection}\nFROM datos{selection}"
    duck = (
        script_header(filename, suffix, csv_options, "duckdb")
        + (
            "\nwith duckdb.connect() as db:\n"
            "    db.register('datos', original)\n"
            f"    resultado = db.execute({duck_select!r}).to_arrow_table()\n"
        )
        + ARROW_OUTPUT
    )
    pandas = script_header(filename, suffix, csv_options, "pandas")
    pandas += "\ndf = original.to_pandas(types_mapper=pd.ArrowDtype)\n"
    if mask:
        pandas += f"mask = {mask}\n"
    pandas += f"resultado = df.loc[{('mask' if mask else ':')}, {list(spec.columns)!r}].copy()\n"
    pandas += (
        "\nif args.salida:\n    resultado.to_parquet(args.salida, index=False)\n"
        "else:\n    print(resultado.to_string(index=False))\n"
    )
    row = identifier(unique_label(types, "__dql_row"))
    upload = list(dict.fromkeys(item.column for item in spec.conditions))
    kinds = [_pg_type(types[name]) for name in upload]
    fields = [
        f"{row} bigint",
        *(
            f"{identifier(name)} {kind or 'integer'}"
            for name, kind in zip(upload, kinds, strict=True)
        ),
    ]
    names = [row, *map(identifier, upload)]
    commands = (
        f"CREATE TEMP TABLE datos ({', '.join(fields)}) ON COMMIT DROP",
        f"COPY datos ({', '.join(names)}) FROM STDIN",
    )
    pg_where = (" AND " if spec.match_all else " OR ").join(
        _pg_predicate(item, types[item.column]) for item in spec.conditions
    ) or "TRUE"
    postgres = script_header(filename, suffix, csv_options, "postgres") + postgres_body(
        list(spec.columns),
        pg_where,
        row,
        commands,
        upload,
        [index for index, kind in enumerate(kinds) if kind is None],
    )
    return FilterCode(sql, pandas, duck, postgres)
