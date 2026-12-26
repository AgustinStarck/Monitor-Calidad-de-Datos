import subprocess
import sys
from dataclasses import asdict
from decimal import Decimal
from shutil import copyfile

import duckdb
import polars as pl
import pytest
from openpyxl import Workbook

from dataqualitylab.engine import ImportOptions, import_dataset
from dataqualitylab.filters import Condition, Filter, export_code, filter_page
from dataqualitylab.repository import Catalog


def run_script(tmp_path, code, extra=()):
    script = tmp_path / "filtro.py"
    script.write_text(code, encoding="utf-8")
    output = tmp_path / "resultado.parquet"
    subprocess.run(
        [sys.executable, "-I", str(script), "-o", str(output), *map(str, extra)],
        check=True,
        capture_output=True,
        timeout=45,
        cwd=tmp_path.parent,
    )
    return pl.read_parquet(output).rows()


def test_filter_projection_and_code_against_original_csv(tmp_path, monkeypatch):
    source = tmp_path / "ventas.csv"
    source.write_bytes(
        "id;importe;ciudad\n001;12.5;Córdoba\n002;0;Rosario\n"
        '003;;Rosario\n004;8;O\'Higgins\n005;9;" "\n'.encode("cp1252")
    )
    options = ImportOptions(";", "cp1252", preserve_text=False)
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Ventas", "")
    path = catalog.parquet(import_dataset(catalog, project, source, options))
    spec = Filter(
        ("ciudad", "importe"),
        (Condition("importe", ">=", "8"), Condition("ciudad", "Contiene", "O'H")),
        match_all=False,
    )
    expected = [("Córdoba", 12.5), ("O'Higgins", 8.0), (" ", 9.0)]
    assert filter_page(path, spec, 0, 2, count=True) == (expected[:2], 3)
    assert filter_page(path, spec, 2, 2) == (expected[2:], None)

    code = export_code(path, spec, asdict(options))
    copyfile(path, tmp_path / "datos.parquet")
    monkeypatch.chdir(tmp_path)
    with duckdb.connect() as db:
        assert db.execute(code.sql).fetchall() == expected
    assert run_script(tmp_path, code.pandas) == expected
    assert run_script(tmp_path, code.duckdb) == expected
    path.unlink()
    assert run_script(tmp_path, code.pandas, ["--csv", source]) == expected
    assert run_script(tmp_path, code.duckdb, [source]) == expected


def test_duckdb_sql_runs_as_file_outside_catalog(tmp_path):
    data = tmp_path / "portable.parquet"
    pl.DataFrame({"id": [1, 2, 3], "texto": ["A", "B", " ']"]}).write_parquet(data)
    spec = Filter(("id",), (Condition("texto", "Contiene", "'"),))
    code = export_code(data, spec)
    bundle = tmp_path / "repo"
    bundle.mkdir()
    data.rename(bundle / "datos.parquet")
    for content in (code.sql, code.pandas, code.duckdb, code.postgres):
        assert str(tmp_path).replace("\\", "/") not in content.replace("\\", "/")
    assert run_script(bundle, code.pandas) == [(3,)]
    sql = bundle / "filtro.sql"
    sql.write_text(code.sql, encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import duckdb; from pathlib import Path; print(duckdb.execute(Path('filtro.sql').read_text(encoding='utf-8')).fetchall())",
        ],
        cwd=bundle,
        capture_output=True,
        text=True,
        check=True,
        timeout=40,
    )
    assert result.stdout.strip() == "[(3,)]"


def test_portable_filter_reads_xlsx_original(tmp_path):
    original = tmp_path / "hojas.xlsx"
    book = Workbook()
    sheet = book.create_sheet("Facturas")
    sheet.append(["id", "total"])
    sheet.append(["001", 6])
    sheet.append(["002", 20])
    book.save(original)
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Excel", "")
    options = ImportOptions(sheet="Facturas")
    imported = catalog.parquet(import_dataset(catalog, project, original, options))
    spec = Filter(("id", "total"), (Condition("total", ">", "10"),))
    code = export_code(imported, spec, asdict(options), original_suffix=".xlsx")
    imported.unlink()
    assert run_script(tmp_path, code.pandas, [original]) == [("002", 20)]
    assert run_script(tmp_path, code.duckdb, [original]) == [("002", 20)]


def test_export_floats_missing_and_exact_integers(tmp_path, monkeypatch):
    path = tmp_path / "test's.parquet"
    pl.DataFrame(
        {
            'a"b': [9007199254740993, None, 9007199254740992, 7],
            "number": [float("nan"), 0.0, float("inf"), None],
            "txt": ["", "\u2003", "x", "a'b"],
        }
    ).write_parquet(path)
    spec = Filter(
        ('a"b', "txt"),
        (
            Condition('a"b', "=", "9007199254740993"),
            Condition("number", "Es faltante"),
            Condition("txt", "Es faltante"),
        ),
    )
    expected = [(9007199254740993, "")]
    code = export_code(path, spec)
    assert filter_page(path, spec, 0, 100)[0] == expected
    assert run_script(tmp_path, code.pandas, [path]) == expected
    copyfile(path, tmp_path / "datos.parquet")
    monkeypatch.chdir(tmp_path)
    with duckdb.connect() as db:
        assert db.execute(code.sql).fetchall() == expected


def test_decimal_boundary_preserves_precision_across_engines(tmp_path):
    path = tmp_path / "decimal.parquet"
    maximum = "999999999999999999999999999999999999"
    pl.DataFrame(
        {
            "id": [1, 2],
            "peso": pl.Series(
                [Decimal(maximum + ".98"), Decimal(maximum + ".99")], dtype=pl.Decimal(38, 2)
            ),
        }
    ).write_parquet(path)
    spec = Filter(("id",), (Condition("peso", ">", maximum + ".985"),))
    code = export_code(path, spec)
    assert filter_page(path, spec, 0, 10)[0] == [(2,)]
    assert run_script(tmp_path, code.pandas, [path]) == [(2,)]
    assert run_script(tmp_path, code.duckdb, [path]) == [(2,)]


@pytest.mark.parametrize(
    ("dtype", "data", "condition", "expected"),
    [
        (pl.Decimal(12, 3), [Decimal("12.400"), None, Decimal("1.000")], (">", "12.3"), [(1,)]),
        (pl.UInt64, [2**64 - 1, None, 3], ("=", str(2**64 - 1)), [(1,)]),
        (pl.Float32, [0.1, None, 0.7], ("=", "0.7"), []),
        (pl.Boolean, [True, None, False], ("!=", "true"), [(3,)]),
    ],
)
def test_scripts_preserve_comparison_semantics(tmp_path, dtype, data, condition, expected):
    path = tmp_path / "types.parquet"
    pl.DataFrame({"v": pl.Series(data, dtype=dtype), "id": [1, 2, 3]}).write_parquet(path)
    spec = Filter(("id",), (Condition("v", *condition),))
    assert filter_page(path, spec, 0, 100)[0] == expected
    assert run_script(tmp_path, export_code(path, spec).pandas, [path]) == expected


def test_projection_without_conditions_and_no_matches(tmp_path):
    path = tmp_path / "test.parquet"
    pl.DataFrame({"id": [1], "texto": ["a"]}).write_parquet(path)
    assert filter_page(path, Filter(("texto",)), 0, 250, count=True) == ([("a",)], 1)
    spec = Filter(("texto",), (Condition("id", "=", "2"),))
    assert filter_page(path, spec, 0, 250, count=True) == ([], 0)
    with pytest.raises(ValueError, match="no disponible"):
        filter_page(path, Filter(("id",), (Condition("id", "LIKE", "1"),)), 0, 250)
