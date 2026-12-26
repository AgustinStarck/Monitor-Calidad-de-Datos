"""Dataset-scoped quality rules and exact violation counts."""

import json
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path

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
}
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


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    name: str
    rule: Rule
    evaluated: int
    failed: int
    samples: list[tuple[int, str | None]]
    status: str


def _rule_sql(db, types: dict, rule: Rule) -> tuple[str, str]:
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


def save_rule(
    catalog: Catalog, root: str, dataset_id: str, name: str, rule: Rule, rule_id: str | None = None
) -> str:
    if not name.strip():
        raise ValueError("Escribe un nombre para la regla.")
    path = catalog.parquet(dataset_id)
    with connection() as db:
        _rule_sql(db, column_types(db, path), rule)
    if rule_id is None:
        return catalog.add_rule(root, name.strip(), asdict(rule))
    catalog.update_rule(root, rule_id, name.strip(), asdict(rule))
    return rule_id


def evaluate(path: Path, definitions: list[dict]) -> list[RuleResult]:
    results = []
    with connection() as db:
        types = column_types(db, path)
        for row in definitions:
            rule = Rule(**json.loads(row["definition"]))
            rule_id, name = row["id"], row["name"]
            if rule.column not in types:
                results.append(RuleResult(rule_id, name, rule, 0, 0, [], "Columna ausente"))
                continue
            eligible, failure = _rule_sql(db, types, rule)
            row_alias = identifier(unique_label(types, "__row"))
            value = identifier(rule.column)
            query = (
                f"SELECT row_number() OVER () AS {row_alias}, CAST({value} AS VARCHAR) AS val, "
                f"({eligible}) AS eligible, ({failure}) AS failed FROM read_parquet(?)"
            )
            total, failed = db.execute(
                f"SELECT count(*) FILTER (WHERE eligible), "
                f"count(*) FILTER (WHERE eligible AND failed) FROM ({query})",
                [str(path)],
            ).fetchone()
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
