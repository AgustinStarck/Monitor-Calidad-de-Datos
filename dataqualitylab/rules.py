"""Dataset-scoped quality rules and exact violation counts."""

import json
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path

import duckdb
import sqlglot
from sqlglot import exp

from .editing import unique_label
from .quality import column_types, connection, identifier, literal, missing
from .repository import Catalog

RULES = {
    "Campo obligatorio": "required",
    "Valor único": "unique",
    "Expresión regular (coincidencia completa)": "regex",
    "Formato de correo electrónico": "email",
    "Lista de valores permitidos": "allowed",
    "Rango numérico inclusivo": "range",
    "Tipo esperado": "type",
    "Comparación de columnas": "compare",
    "Integridad referencial": "foreign_key",
    "Condición SQL (DuckDB)": "sql",
    "Frescura por fecha": "freshness",
}
COMPARISONS = ("=", "<>", "<", "<=", ">", ">=")
EXPECTED_TYPES = {
    "Entero": "BIGINT",
    "Número": "DOUBLE",
    "Booleano": "BOOLEAN",
    "Fecha ISO": "DATE",
    "Fecha y hora ISO": "TIMESTAMP",
}


@dataclass(frozen=True)
class Rule:
    column: str
    kind: str
    parameter: str = ""
    maximum: str = ""
    severity: str = "Error"
    reference: str = ""


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    name: str
    rule: Rule
    evaluated: int
    failed: int
    samples: list[tuple[int, str | None]]
    status: str


def suggest_rules(profile):
    metrics = profile.metrics
    present = metrics["Presentes"]
    if not present:
        return []
    column = profile.name
    suggestions = []
    if not metrics["Faltantes"]:
        suggestions.append((f"{column} obligatorio", Rule(column, "required")))
    if present >= 2 and metrics["Valores distintos"] == present:
        suggestions.append((f"{column} único", Rule(column, "unique")))
    if profile.kind == "VARCHAR" and 1 <= metrics["Valores distintos"] <= 12:
        values = [value for value, _ in profile.frequencies]
        if len(values) == metrics["Valores distintos"] and all(
            len(value.splitlines()) == 1 and "\n" not in value and "\r" not in value
            for value in values
        ):
            suggestions.append(
                (f"{column} en categorías observadas", Rule(column, "allowed", "\n".join(values)))
            )
    return suggestions


def _rule_sql(db, types: dict, rule: Rule, references: dict) -> tuple[str, str]:
    if rule.column not in types or rule.kind not in RULES.values():
        raise ValueError("Selecciona una columna y un tipo de regla válidos.")
    if rule.severity not in {"Error", "Advertencia"}:
        raise ValueError("Severidad no disponible.")
    variable = identifier(rule.column)
    absent = missing(rule.column, types[rule.column])
    present = f"NOT {absent}"
    text = f"CAST({variable} AS VARCHAR)"
    candidate = f"trim({text})"
    match rule.kind:
        case "compare":
            if rule.parameter not in types or rule.maximum not in COMPARISONS:
                raise ValueError("Elegí otra columna y un operador válido.")
            other = identifier(rule.parameter)
            return "TRUE", (
                f"{absent} OR {missing(rule.parameter, types[rule.parameter])} "
                f"OR NOT ({variable} {rule.maximum} {other})"
            )
        case "foreign_key":
            path = references.get(rule.reference)
            if path is None:
                raise ValueError("El dataset de referencia no está disponible.")
            target = column_types(db, path).get(rule.parameter)
            if target is None or target != types[rule.column]:
                raise ValueError("La clave de referencia debe existir y tener el mismo tipo.")
            other = identifier(rule.parameter)
            return present, (
                f"{variable} NOT IN (SELECT {other} FROM read_parquet({literal(str(path))}) "
                f"WHERE NOT {missing(rule.parameter, target)})"
            )
        case "sql":
            try:
                expressions = sqlglot.parse(f"SELECT ({rule.parameter})", read="duckdb")
            except sqlglot.errors.ParseError as error:
                raise ValueError("Escribí una condición SQL válida.") from error
            query = expressions[0]
            if (
                len(expressions) != 1
                or not isinstance(query, exp.Select)
                or len(query.expressions) != 1
                or not isinstance(query.expressions[0], exp.Paren)
                or any(query.find(node) for node in (exp.Subquery, exp.Table, exp.Window))
                or any(value for key, value in query.args.items() if key != "expressions")
            ):
                raise ValueError("Usá una sola expresión SQL por fila, sin consultas internas.")
            predicate = query.expressions[0].sql(dialect="duckdb")
            return "TRUE", f"NOT coalesce({predicate}, FALSE)"
        case "freshness":
            if not rule.parameter.isdecimal() or len(rule.parameter) > 5:
                raise ValueError("Ingresá una antigüedad máxima entre 0 y 99999 días.")
            days = int(rule.parameter)
            date = f"try_cast({variable} AS DATE)"
            return "TRUE", (
                f"{absent} OR NOT isfinite({date}) OR {date} IS NULL "
                f"OR {date} NOT BETWEEN current_date - {days} AND current_date"
            )
        case "required":
            return "TRUE", absent
        case "unique":
            return present, f"count(*) OVER (PARTITION BY {variable}) > 1"
        case "regex" | "email":
            pattern = rule.parameter if rule.kind == "regex" else r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+"
            if not pattern or "\0" in pattern:
                raise ValueError("Escribe una expresión regular válida.")
            db.execute("SELECT regexp_full_match('', ?)", [pattern]).fetchone()
            failure = f"NOT regexp_full_match({text}, {literal(pattern)})"
        case "allowed":
            choices = rule.parameter.splitlines()
            if not choices or any("\0" in value for value in choices):
                raise ValueError("Escribe un valor permitido por línea.")
            failure = f"{text} NOT IN ({', '.join(map(literal, choices))})"
        case "range":
            try:
                low, high = float(rule.parameter), float(rule.maximum)
            except ValueError as error:
                raise ValueError("Escribe límites numéricos válidos.") from error
            if not isfinite(low) or not isfinite(high) or low > high:
                raise ValueError("El mínimo y el máximo deben ser finitos y estar ordenados.")
            number = f"try_cast({candidate} AS DOUBLE)"
            failure = f"{number} IS NULL OR NOT isfinite({number}) OR {number} NOT BETWEEN {low!r} AND {high!r}"
        case "type":
            target = EXPECTED_TYPES.get(rule.parameter)
            if target is None:
                raise ValueError("Selecciona un tipo esperado.")
            cast = f"try_cast({candidate} AS {target})"
            failure = f"{cast} IS NULL"
            if target == "BIGINT":
                failure += f" OR NOT regexp_full_match({candidate}, '[+-]?[0-9]+')"
            elif target == "DOUBLE":
                failure += f" OR NOT isfinite({cast})"
            elif target == "DATE":
                failure += (
                    f" OR NOT regexp_full_match({candidate}, '[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}')"
                )
            elif target == "TIMESTAMP":
                failure += (
                    f" OR NOT regexp_full_match({candidate}, "
                    "'[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?')"
                )
        case _:
            raise ValueError("Regla no disponible.")
    return present, failure


@contextmanager
def _connection(paths):
    with connection(
        autoinstall_known_extensions=False,
        autoload_known_extensions=False,
        python_enable_replacements=False,
    ) as db:
        allowed = ", ".join(literal(str(path.resolve())) for path in paths)
        db.execute(f"SET allowed_paths = [{allowed}]")
        db.execute("SET enable_external_access = false")
        db.execute("SET lock_configuration = true")
        yield db


def _checks(db, path, types, rule, references):
    eligible, failure = _rule_sql(db, types, rule, references)
    row_alias = identifier(unique_label(types, "__row"))
    value = identifier(rule.column)
    query = (
        f"SELECT row_number() OVER () AS {row_alias}, CAST({value} AS VARCHAR) AS val, "
        f"({eligible}) AS eligible, ({failure}) AS failed FROM read_parquet(?)"
    )
    return query, row_alias


def save_rule(
    catalog: Catalog, root: str, dataset_id: str, name: str, rule: Rule, rule_id: str | None = None
) -> str:
    if not name.strip():
        raise ValueError("Escribe un nombre para la regla.")
    path = catalog.parquet(dataset_id)
    references = (
        {rule.reference: catalog.parquet(rule.reference)}
        if rule.kind == "foreign_key" and rule.reference
        else {}
    )
    with _connection([path, *references.values()]) as db:
        query, _ = _checks(db, path, column_types(db, path), rule, references)
        db.execute(f"EXPLAIN SELECT * FROM ({query}) WHERE eligible AND failed", [str(path)])
    if rule_id is None:
        return catalog.add_rule(root, name.strip(), asdict(rule))
    catalog.update_rule(root, rule_id, name.strip(), asdict(rule))
    return rule_id


def evaluate(path: Path, definitions: list[dict], references=None) -> list[RuleResult]:
    results = []
    references = {key: value for key, value in (references or {}).items() if value.is_file()}
    with _connection([path, *references.values()]) as db:
        types = column_types(db, path)
        for row in definitions:
            rule = Rule(**json.loads(row["definition"]))
            rule_id, name = row["id"], row["name"]
            if rule.column not in types:
                results.append(RuleResult(rule_id, name, rule, 0, 0, [], "Columna ausente"))
                continue
            try:
                query, row_alias = _checks(db, path, types, rule, references)
                total, failed = db.execute(
                    f"SELECT count(*) FILTER (WHERE eligible), "
                    f"count(*) FILTER (WHERE eligible AND failed) FROM ({query})",
                    [str(path)],
                ).fetchone()
            except (ValueError, duckdb.Error) as error:
                results.append(RuleResult(rule_id, name, rule, 0, 0, [], f"No evaluada · {error}"))
                continue
            examples = (
                db.execute(
                    f"SELECT {row_alias}, val FROM ({query}) WHERE eligible AND failed "
                    f"ORDER BY {row_alias} LIMIT 25",
                    [str(path)],
                ).fetchall()
                if failed
                else []
            )
            status = ("Incumplida" if failed else "Aprobada") if total else "Sin evaluaciones"
            results.append(RuleResult(rule_id, name, rule, total, failed, examples, status))
    return results
