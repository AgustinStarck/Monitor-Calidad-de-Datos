"""Versioned pipeline definitions, reusable DuckDB plans and automatic reports."""

import json
from contextlib import suppress
from dataclasses import asdict, dataclass
from html import escape
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter

from .engine import ImportOptions, write_parquet
from .filter_scripts import script_header
from .filters import Condition, Filter, _compile, comparison_value
from .quality import checked_columns, connection, dashboard, identifier, literal, missing

STEPS = {
    "filter": "Filtrar y seleccionar columnas",
    "drop_missing": "Eliminar filas con faltantes",
    "fill": "Rellenar faltantes con un valor",
    "distinct": "Quitar duplicados (conservar primera fila)",
    "group": "Agrupar y agregar",
}
MEASURES = {"SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT DISTINCT", "COUNT ROWS"}


@dataclass(frozen=True)
class Pipeline:
    name: str
    source: str
    options: dict
    steps: tuple[dict, ...]
    interval_minutes: int = 0
    watch_file: bool = False

    @classmethod
    def from_json(cls, value: str):
        obj = json.loads(value)
        if not isinstance(obj, dict) or obj.pop("version", None) != 1:
            raise ValueError("Versión de pipeline incompatible.")
        obj["steps"] = tuple(obj["steps"])
        pipeline = cls(**obj)
        pipeline.validate()
        return pipeline

    def validate(self):
        if not self.name.strip() or not self.source.strip():
            raise ValueError("Ingresá un nombre y un archivo de entrada.")
        if type(self.interval_minutes) is not int or self.interval_minutes < 0:
            raise ValueError("El intervalo debe ser un número entero no negativo.")
        if any(not isinstance(step, dict) or step.get("kind") not in STEPS for step in self.steps):
            raise ValueError("El pipeline contiene un paso desconocido.")
        ImportOptions(**self.options)

    def to_json(self):
        self.validate()
        return json.dumps({"version": 1, **asdict(self)}, ensure_ascii=False, indent=2)


def _columns(db, view):
    return {name: kind for name, kind, *_ in db.execute(f"DESCRIBE {view}").fetchall()}


def step_sql(types, step, source):
    kind = step["kind"]
    if kind == "filter":
        spec = Filter(
            tuple(step["columns"] or types),
            tuple(Condition(**item) for item in step.get("conditions", [])),
            step.get("match_all", True),
        )
        fields, where, _ = _compile(types, spec)
        return f"SELECT {fields} FROM {source} WHERE {where}"
    if kind == "group":
        keys = tuple(step.get("columns", []))
        if keys:
            checked_columns(types, keys)
        function = step["function"]
        if function not in MEASURES:
            raise ValueError("La agregación elegida no está disponible.")
        name = step.get("name", "resultado").strip()
        if not name or name.casefold() in {key.casefold() for key in keys}:
            raise ValueError("La medida debe tener un nombre diferente de las claves.")
        if function == "COUNT ROWS":
            aggregate = "count(*)"
        else:
            column = step["column"]
            checked_columns(types, (column,))
            field = identifier(column)
            aggregate = (
                f"count(DISTINCT {field})"
                if function == "COUNT DISTINCT"
                else f"{function}({field})"
            )
        projected = ", ".join(map(identifier, keys))
        select = (projected + ", " if keys else "") + f"{aggregate} AS {identifier(name)}"
        return f"SELECT {select} FROM {source}" + (
            f" GROUP BY {projected} ORDER BY {projected}" if keys else ""
        )
    columns = tuple(step["columns"] or (types if kind != "fill" else ()))
    checked_columns(types, columns)
    if kind == "drop_missing":
        predicates = " OR ".join(missing(name, types[name]) for name in columns)
        return f"SELECT * FROM {source} WHERE NOT ({predicates})"
    if kind == "distinct":
        partition = ", ".join(map(identifier, columns))
        order_name = "__dql_orden"
        while order_name.casefold() in {name.casefold() for name in types}:
            order_name += "_"
        order = identifier(order_name)
        return (
            f"SELECT * EXCLUDE ({order}) FROM (SELECT *, row_number() OVER () AS {order} FROM {source}) "
            f"QUALIFY row_number() OVER (PARTITION BY {partition} ORDER BY {order}) = 1 ORDER BY {order}"
        )
    if kind == "fill":
        if len(columns) != 1 or not step["value"].strip():
            raise ValueError("Indicá una sola columna y un valor de relleno.")
        name = columns[0]
        dtype = types[name]
        parsed = comparison_value(step["value"], dtype)
        field = identifier(name)
        value = literal(str(parsed))
        predicate = missing(name, dtype)
        return (
            f"SELECT * REPLACE (CASE WHEN {predicate} THEN CAST({value} AS {dtype}) "
            f"ELSE {field} END AS {field}) FROM {source}"
        )
    raise ValueError("Paso de pipeline desconocido.")


def _plan(db, pipeline, *, trace=None):
    previous = "datos"
    statements = []
    for number, step in enumerate(pipeline.steps, 1):
        started = perf_counter()
        try:
            query = step_sql(_columns(db, previous), step, previous)
            current = f"paso_{number}"
            db.execute(f"CREATE TEMP VIEW {current} AS {query}")
            if trace is not None:
                count = db.execute(f"SELECT count(*) FROM {current}").fetchone()[0]
                trace.append(
                    {
                        "step": STEPS[step["kind"]],
                        "rows": count,
                        "seconds": round(perf_counter() - started, 4),
                    }
                )
        except Exception as error:
            raise ValueError(f"Paso {number} ({STEPS[step['kind']]}): {error}") from error
        statements.append(f"{current} AS (\n    {query}\n)")
        previous = current
    prefix = "WITH " + ",\n".join(statements) + "\n" if statements else ""
    return prefix + f"SELECT * FROM {previous}"


def _normalize(pipeline, directory):
    source = Path(pipeline.source).resolve(strict=True)
    before = source.stat()
    target = directory / "entrada.parquet"
    write_parquet(source, target, ImportOptions(**pipeline.options))
    after = source.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise ValueError("El archivo de entrada cambió durante la lectura.")
    return target


def _register(db, path):
    db.execute(f"CREATE TEMP VIEW datos AS SELECT * FROM read_parquet({literal(str(path))})")


def execute_pipeline(pipeline: Pipeline, destination: Path) -> dict:
    pipeline.validate()
    destination.mkdir(parents=True, exist_ok=False)
    output = destination / "resultado.parquet"
    trace = []
    try:
        with TemporaryDirectory(dir=destination) as temporary, connection() as db:
            source = _normalize(pipeline, Path(temporary))
            _register(db, source)
            _plan(db, pipeline, trace=trace)
            final = f"paso_{len(pipeline.steps)}" if pipeline.steps else "datos"
            if pipeline.steps:
                db.table(final).write_parquet(str(output))
            else:
                copyfile(source, output)
        report = dashboard(output)
        summary = {
            "pipeline": pipeline.name,
            "source": pipeline.source,
            "rows": report.rows,
            "columns": len(report.column_missing),
            "missing": report.missing_cells,
            "completeness": report.completeness,
            "uniqueness": report.uniqueness,
            "quality": report.score,
            "steps": trace,
        }
        (destination / "informe.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (destination / "informe.html").write_text(_html(summary), encoding="utf-8")
        (destination / "pipeline.json").write_text(pipeline.to_json(), encoding="utf-8")
    except Exception:
        for path in (
            output,
            destination / "informe.json",
            destination / "informe.html",
            destination / "pipeline.json",
        ):
            with suppress(OSError):
                path.unlink(missing_ok=True)
        raise
    return summary


def _html(result):
    def metric(value):
        return (
            "N/A" if value is None else f"{value:.1f} %" if isinstance(value, float) else str(value)
        )

    stats = (
        ("Filas", result["rows"]),
        ("Columnas", result["columns"]),
        ("Faltantes", result["missing"]),
        ("Completitud", result["completeness"]),
        ("Unicidad", result["uniqueness"]),
        ("Calidad", result["quality"]),
    )
    metrics = "".join(f"<tr><th>{name}</th><td>{metric(value)}</td></tr>" for name, value in stats)
    steps = "".join(
        f"<tr><td>{escape(item['step'])}</td><td>{item['rows']}</td><td>{item['seconds']:.4f}</td></tr>"
        for item in result["steps"]
    )
    name = escape(result["pipeline"])
    return (
        '<!doctype html><html lang="es"><meta charset="utf-8">'
        f"<title>{name}</title><style>"
        "body{font:16px system-ui;color:#202937;background:#f1f3f6;max-width:850px;margin:3em auto;padding:0 1em}"
        "table{width:100%;border-collapse:collapse;background:white}"
        "th,td{padding:.6em;border:1px solid #cbd3df;text-align:left}</style>"
        f"<h1>{name}</h1><p>{escape(result['source'])}</p>"
        f"<h2>Calidad del resultado</h2><table>{metrics}</table>"
        "<h2>Pasos ejecutados</h2><table><tr><th>Paso</th><th>Filas</th><th>Segundos</th></tr>"
        f"{steps}</table></html>"
    )


def export_pipeline(pipeline: Pipeline) -> tuple[str, str]:
    with TemporaryDirectory() as temporary, connection() as db:
        source = _normalize(pipeline, Path(temporary))
        _register(db, source)
        query = _plan(db, pipeline)
    input_file = Path(pipeline.source).resolve()
    raw_sql = (
        "-- DuckDB. Actualizá la ruta a un Parquet de entrada con el mismo esquema.\n"
        "CREATE OR REPLACE TEMP VIEW datos AS SELECT * FROM read_parquet('entrada.parquet');\n"
        f"{query};\n"
    )
    python = script_header(
        input_file.name, input_file.suffix.lower(), pipeline.options, "duckdb"
    ).replace("Aplica el filtro exportado.", "Ejecuta el pipeline exportado.")
    python += (
        f"\nconsulta = {query!r}\n"
        "with duckdb.connect() as db:\n"
        "    db.register('datos', original)\n"
        "    resultado = db.sql(consulta)\n"
        "    if args.salida:\n"
        "        resultado.write_parquet(str(args.salida))\n"
        "    else:\n"
        "        resultado.show()\n"
    )
    return python, raw_sql
