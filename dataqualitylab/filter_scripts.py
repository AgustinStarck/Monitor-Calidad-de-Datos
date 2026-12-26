"""Emit portable scripts from the same structured filters used by the explorer."""

from inspect import getsource
from textwrap import indent

from .engine import DELIMITED, _xls_rows, check_headers, excel_frame


def _raw_loader(suffix: str, options: dict) -> str:
    if suffix in DELIMITED:
        delimiter, encoding = options["delimiter"], options["encoding"]
        header, infer = options["header"], not options["preserve_text"]
        return (
            "from io import BytesIO\n"
            f"with path.open(encoding={encoding!r}, newline='') as source:\n"
            "    content = BytesIO(source.read().encode('utf-8'))\n"
            f"return pl.read_csv(content, separator={delimiter!r}, has_header={header!r},\n"
            f"                   infer_schema={infer!r}, infer_schema_length=10_000).to_arrow()\n"
        )
    if suffix == ".json":
        return "return pl.read_json(path, infer_schema_length=None).to_arrow()\n"
    if suffix in {".jsonl", ".ndjson"}:
        return "return pl.read_ndjson(path, infer_schema_length=None).to_arrow()\n"
    sheet = options.get("sheet")
    if suffix == ".xls":
        select = f"workbook.sheet_by_name({sheet!r})" if sheet else "workbook.sheet_by_index(0)"
        return (
            "import xlrd\n\n"
            + getsource(_xls_rows)
            + "\n"
            + getsource(check_headers)
            + "\n"
            + getsource(excel_frame)
            + "\nwith xlrd.open_workbook(str(path), on_demand=True) as workbook:\n"
            + f"    return excel_frame(_xls_rows(workbook, {select})).to_arrow()\n"
        )
    if suffix == ".xlsx":
        select = f"workbook[{sheet!r}]" if sheet else "workbook.worksheets[0]"
        return (
            "import defusedxml  # Enables safe XML parsing in openpyxl.\n"
            "from openpyxl import load_workbook\n\n"
            + getsource(check_headers)
            + "\n"
            + getsource(excel_frame)
            + "\nworkbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)\n"
            + "try:\n"
            + f"    return excel_frame({select}.values).to_arrow()\n"
            + "finally:\n    workbook.close()\n"
        )
    return ""


def script_header(filename: str, suffix: str, options: dict | None, backend: str) -> str:
    raw = _raw_loader(suffix, options) if options is not None else ""
    dependencies = {"pandas": "pandas", "duckdb": "duckdb", "postgres": "psycopg[binary]"}
    excel = {"xls": ", xlrd", "xlsx": ", openpyxl, defusedxml"}.get(suffix.lstrip("."), "")
    original_deps = f", polars{excel} (para abrir el original)" if raw else ""
    imports = {
        "pandas": "import operator\nfrom decimal import Decimal\nimport pandas as pd",
        "duckdb": "import duckdb",
        "postgres": "import os\nimport psycopg",
    }
    code = (
        f"# Instalar: pyarrow, {dependencies[backend]}{original_deps}.\n"
        "import argparse\nfrom pathlib import Path\nimport pyarrow.parquet as pq\n"
        f"{imports[backend]}\n\n"
        "parser = argparse.ArgumentParser(description='Aplica el filtro exportado.')\n"
        f"parser.add_argument('origen', nargs='?', type=Path, default=Path(__file__).resolve().parent / {filename!r})\n"
        "parser.add_argument('-o', '--salida', type=Path, help='Guardar como Parquet')\n"
    )
    if suffix in DELIMITED and raw:
        code += (
            "parser.add_argument('--csv', action='store_true', help='Forzar lectura delimitada')\n"
        )
    if backend == "postgres":
        code += "parser.add_argument('--dsn', default=os.environ.get('DQL_POSTGRES_DSN'))\n"
    code += (
        "args = parser.parse_args()\n"
        "if args.salida and args.salida.resolve() == args.origen.resolve():\n"
        "    parser.error('La salida debe ser distinta del archivo de origen')\n"
    )
    if backend == "postgres":
        code += "if not args.dsn:\n    parser.error('Configura DQL_POSTGRES_DSN o usa --dsn')\n"
    code += "\ndef leer(path):\n"
    if raw:
        condition = " and not args.csv" if suffix in DELIMITED else ""
        code += f"    if path.suffix.lower() == '.parquet'{condition}:\n        return pq.read_table(path)\n"
        code += "    import polars as pl\n" + indent(raw, "    ")
    else:
        code += "    return pq.read_table(path)\n"
    return code + "\noriginal = leer(args.origen)\n"


ARROW_OUTPUT = """
if args.salida:
    pq.write_table(resultado, args.salida)
else:
    print(resultado.to_string())
"""


def postgres_body(projection, where, row_name, commands, upload, null_only):
    return (
        "\n# PostgreSQL recibe solo las columnas necesarias para evaluar el filtro.\n"
        f"crear, copiar = {commands!r}\n"
        f"consulta = {('SELECT ' + row_name + ' FROM datos WHERE ' + where + ' ORDER BY ' + row_name)!r}\n"
        f"columnas = {upload!r}\n"
        f"solo_nulos = {null_only!r}\n"
        "with psycopg.connect(args.dsn) as db, db.transaction(force_rollback=True):\n"
        "    with db.cursor() as cursor:\n"
        "        cursor.execute(crear)\n"
        "        with cursor.copy(copiar) as copy:\n"
        "            offset = 0\n"
        "            for batch in original.to_batches(max_chunksize=8192):\n"
        "                cols = [batch.column(batch.schema.get_field_index(c)).to_pylist() for c in columnas]\n"
        "                for i in range(batch.num_rows):\n"
        "                    valores = [col[i] for col in cols]\n"
        "                    for j in solo_nulos:\n"
        "                        if valores[j] is not None:\n"
        "                            valores[j] = 1\n"
        "                    copy.write_row((offset + i, *valores))\n"
        "                offset += batch.num_rows\n"
        "        cursor.execute(consulta)\n"
        "        seleccion = [fila[0] for fila in cursor]\n"
        f"resultado = original.take(seleccion).select({projection!r}) if seleccion else original.slice(0, 0).select({projection!r})\n"
        + ARROW_OUTPUT
    )
