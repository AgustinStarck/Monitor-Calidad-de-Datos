import csv
import json
import struct
from datetime import date, datetime, timedelta

import polars as pl
import pytest
from openpyxl import load_workbook

from dataqualitylab.editing import convert_column, deduplicate, duplicates, edit, preview_conversion
from dataqualitylab.engine import ImportOptions, import_dataset, query_page, sheets
from dataqualitylab.exporting import export_dataset
from dataqualitylab.filters import Condition, Filter
from dataqualitylab.history import History, compare
from dataqualitylab.quality import dashboard, profile
from dataqualitylab.repository import Catalog
from dataqualitylab.rules import Rule, evaluate, save_rule, suggest_rules


@pytest.fixture
def library(tmp_path):
    source = tmp_path / "ventas.json"
    source.write_text(
        json.dumps(
            [
                {"id": "001", "precio": "15", "ciudad": "Norte"},
                {"id": "001", "precio": "20", "ciudad": "Sur"},
                {"id": "002", "precio": "7", "ciudad": "Sur"},
                {"id": None, "precio": "x", "ciudad": "Centro"},
                {"id": None, "precio": None, "ciudad": "Centro"},
            ]
        ),
        encoding="utf-8",
    )
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Ventas", "")
    original = import_dataset(catalog, project, source, ImportOptions())
    return catalog, project, original


def row(catalog, project, version):
    return next(dict(item) for item in catalog.datasets(project) if item["id"] == version)


def data(catalog, version):
    return query_page(catalog.parquet(version), 0, 100)


def test_business_rules_suggestions_and_score_history(library, tmp_path):
    catalog, project, reference = library
    today = date.today()
    source = tmp_path / "movimientos.json"
    source.write_text(
        json.dumps(
            [
                {"id": "001", "total": 12, "minimo": 10, "fecha": today.isoformat()},
                {
                    "id": "sin-cliente",
                    "total": 9,
                    "minimo": 10,
                    "fecha": (today - timedelta(days=9)).isoformat(),
                },
                {
                    "id": None,
                    "total": None,
                    "minimo": 10,
                    "fecha": (today + timedelta(days=1)).isoformat(),
                },
            ]
        ),
        encoding="utf-8",
    )
    dataset = import_dataset(catalog, project, source, ImportOptions())
    path = catalog.parquet(dataset)
    rules = {
        "Comparación": Rule("total", "compare", "minimo", ">="),
        "Referencia": Rule("id", "foreign_key", "id", reference=reference),
        "Personalizada": Rule("total", "sql", '"total" >= "minimo"'),
        "Frescura": Rule("fecha", "freshness", "7"),
    }
    for name, rule in rules.items():
        save_rule(catalog, dataset, dataset, name, rule)
    definitions = [dict(item) for item in catalog.quality_rules(dataset)]
    results = evaluate(path, definitions, {reference: catalog.parquet(reference)})
    assert {result.name: (result.evaluated, result.failed) for result in results} == {
        "Comparación": (3, 2),
        "Referencia": (2, 1),
        "Personalizada": (3, 2),
        "Frescura": (3, 2),
    }
    unavailable = next(item for item in evaluate(path, definitions) if item.name == "Referencia")
    assert unavailable.status.startswith("No evaluada")
    with pytest.raises(ValueError, match="expresión SQL por fila"):
        save_rule(catalog, dataset, dataset, "Subconsulta", Rule("id", "sql", "(SELECT TRUE)"))
    suggestions = suggest_rules(profile(path, "minimo"))
    assert [(rule.column, rule.kind) for _, rule in suggestions] == [("minimo", "required")]
    report = dashboard(path)
    catalog.record_score(dataset, report)
    original_score = dict(catalog.dataset_score(dataset))
    Catalog(catalog.root).record_score(dataset, report)
    assert dict(catalog.dataset_score(dataset)) == original_score
    assert original_score["score"] == report.score


def test_cell_rows_columns_and_branch_history(library):
    catalog, project, original = library
    base = row(catalog, project, original)
    edited = edit(catalog, base, "edit_cell", row=1, column="precio", value="27")
    assert data(catalog, edited)[1] == ("001", "27", "Sur")
    assert data(catalog, original)[1] == ("001", "20", "Sur")
    added = edit(catalog, row(catalog, project, edited), "add_row")
    assert data(catalog, added)[-1] == (None, None, None)
    dropped = edit(catalog, row(catalog, project, added), "delete_row", row=0)
    assert data(catalog, dropped)[0] == ("001", "27", "Sur")
    with_column = edit(
        catalog,
        row(catalog, project, dropped),
        "add_column",
        column="unidades",
        target="Entero (64 bits)",
    )
    renamed = edit(
        catalog,
        row(catalog, project, with_column),
        "rename_column",
        column="unidades",
        target="cantidad",
    )
    assert pl.read_parquet_schema(catalog.parquet(renamed))["cantidad"] == pl.Int64
    typed = edit(
        catalog, row(catalog, project, renamed), "edit_cell", column="cantidad", row=0, value="3"
    )
    assert data(catalog, typed)[0][-1] == 3
    no_column = edit(catalog, row(catalog, project, typed), "delete_column", column="ciudad")
    assert data(catalog, no_column)[0] == ("001", "27", 3)
    with pytest.raises(ValueError, match="incompatible"):
        edit(
            catalog,
            row(catalog, project, typed),
            "edit_cell",
            column="cantidad",
            row=0,
            value="3.5",
        )
    branch = edit(catalog, base, "edit_cell", row=0, column="id", value=None)
    catalog.select_dataset(project, branch)
    reopened = Catalog(catalog.root)
    assert reopened.active_dataset(project) == branch
    history = History({item["id"]: dict(item) for item in reopened.datasets(project)})
    assert {item["id"] for item in history.children(original)} == {edited, branch}
    assert history.lineage(no_column)[-1]["id"] == original
    assert len(history.related(branch)) == 9


@pytest.mark.parametrize(
    ("keep", "expected"),
    [
        ("first", [("001", "15", "Norte"), ("002", "7", "Sur"), (None, "x", "Centro")]),
        ("last", [("001", "20", "Sur"), ("002", "7", "Sur"), (None, None, "Centro")]),
        ("none", [("002", "7", "Sur")]),
    ],
)
def test_duplicate_treatment_validates_keys_and_order(library, keep, expected):
    catalog, project, original = library
    report = duplicates(catalog.parquet(original), ("id",))
    assert (report.groups, report.members, report.excess) == (2, 4, 2)
    version = deduplicate(catalog, row(catalog, project, original), ("id",), keep)
    assert data(catalog, version) == expected


def test_conversion_previews_and_refuses_incompatibles(library):
    catalog, project, original = library
    path = catalog.parquet(original)
    target = "Entero (64 bits)"
    report = preview_conversion(path, "precio", target)
    assert (report.valid, report.missing, report.invalid) == (3, 1, 1)
    assert report.invalid_examples == ["x"]
    with pytest.raises(ValueError, match="sin pérdida"):
        convert_column(catalog, row(catalog, project, original), "precio", target)
    cleaned = edit(
        catalog, row(catalog, project, original), "edit_cell", row=3, column="precio", value=None
    )
    converted = convert_column(catalog, row(catalog, project, cleaned), "precio", target)
    assert data(catalog, converted) == [
        ("001", 15, "Norte"),
        ("001", 20, "Sur"),
        ("002", 7, "Sur"),
        (None, None, "Centro"),
        (None, None, "Centro"),
    ]


def test_lossy_numeric_and_date_conversions(tmp_path):
    path = tmp_path / "typed.parquet"
    pl.DataFrame(
        {
            "integer": [2**53 + 1, 1, None],
            "float": [2.5, 3.0, None],
            "fecha": ["2026-01-01", "2026-13-01", "  "],
            "hora": [datetime(2026, 1, 1, 1, 2, 3), datetime(2026, 1, 1), None],
            "boolean": ["verdadero", "false", "quizás"],
        }
    ).write_parquet(path)
    assert preview_conversion(path, "integer", "Número decimal (flotante)").invalid == 1
    assert preview_conversion(path, "float", "Entero (64 bits)").invalid == 1
    report = preview_conversion(path, "fecha", "Fecha")
    assert (report.valid, report.missing, report.invalid) == (1, 1, 1)
    assert report.examples == [("2026-01-01", date(2026, 1, 1))]
    assert preview_conversion(path, "hora", "Fecha").invalid == 1
    assert preview_conversion(path, "boolean", "Booleano").invalid == 1


def test_cell_edit_rejects_float_overflow(tmp_path):
    path = tmp_path / "float.parquet"
    pl.DataFrame({"float": pl.Series([2.0], dtype=pl.Float32)}).write_parquet(path)
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Float", "")
    version = import_dataset(catalog, project, path, ImportOptions())
    with pytest.raises(ValueError, match="excede el rango"):
        edit(
            catalog,
            row(catalog, project, version),
            "edit_cell",
            row=0,
            column="float",
            value="1e100",
        )
    assert data(catalog, version) == [(2.0,)]


def test_rules_persist_and_work_across_versions(library):
    catalog, project, original = library
    rules = [
        ("Obligatorio", Rule("id", "required")),
        ("Único", Rule("id", "unique")),
        ("Precio", Rule("precio", "range", "10", "30")),
        ("Ciudad", Rule("ciudad", "allowed", "Sur\nNorte", severity="Advertencia")),
        ("Formato", Rule("id", "regex", "00[0-9]")),
        ("Tipo", Rule("precio", "type", "Entero")),
    ]
    for name, rule_info in rules:
        save_rule(catalog, original, original, name, rule_info)
    definitions = [dict(rule) for rule in Catalog(catalog.root).quality_rules(original)]
    results = {result.name: result for result in evaluate(catalog.parquet(original), definitions)}
    assert {name: (result.evaluated, result.failed) for name, result in results.items()} == {
        "Obligatorio": (5, 2),
        "Único": (3, 2),
        "Precio": (4, 2),
        "Ciudad": (5, 2),
        "Formato": (3, 0),
        "Tipo": (4, 1),
    }
    assert results["Tipo"].samples == [(4, "x")]
    assert results["Único"].samples == [(1, "001"), (2, "001")]
    renamed = edit(
        catalog, row(catalog, project, original), "rename_column", column="precio", target="importe"
    )
    refreshed = {result.name: result for result in evaluate(catalog.parquet(renamed), definitions)}
    assert refreshed["Precio"].status == "Columna ausente"
    assert len(catalog.quality_rules(original)) == 6


def test_snapshot_comparison_uses_multiset_differences(library):
    catalog, project, original = library
    base = row(catalog, project, original)
    after = edit(catalog, base, "edit_cell", row=0, column="precio", value="21")
    schema = json.loads(base["schema"])
    report = compare(catalog.parquet(original), catalog.parquet(after), dict(schema), dict(schema))
    assert (report.removed, report.added) == (1, 1)
    assert report.before_examples == [("001", "15", "Norte")]
    assert report.after_examples == [("001", "21", "Norte")]
    assert report.before.rows == report.after.rows == 5


def test_json_to_excel_and_csv_filtered_exports_are_real_files(library, tmp_path):
    catalog, project, original = library
    selection = Filter(("precio", "id"), (Condition("ciudad", "=", "Sur"),))
    excel = tmp_path / "salida.xlsx"
    csv_path = tmp_path / "salida.csv"
    assert export_dataset(catalog, original, excel, selection) == 2
    assert export_dataset(catalog, original, csv_path, selection) == 2
    assert sheets(excel) == ["Datos"]
    with csv_path.open(encoding="utf-8-sig", newline="") as input_file:
        assert list(csv.reader(input_file)) == [["precio", "id"], ["20", "001"], ["7", "002"]]
    imported = import_dataset(catalog, project, excel, ImportOptions(sheet="Datos"))
    assert data(catalog, imported) == [("20", "001"), ("7", "002")]


def test_export_preserves_nested_and_prevents_formulas(tmp_path):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Conversiones", "")
    source = tmp_path / "source.json"
    source.write_text(
        json.dumps(
            [
                {
                    "=cabecera": "=1+1",
                    "id": 1234567890123456,
                    "meta": {"active": True},
                    "items": [1, 2],
                }
            ]
        ),
        encoding="utf-8",
    )
    version = import_dataset(catalog, project, source, ImportOptions())
    csv_path, workbook = tmp_path / "safe.csv", tmp_path / "safe.xlsx"
    export_dataset(catalog, version, csv_path)
    export_dataset(catalog, version, workbook)
    book = load_workbook(workbook, read_only=True)
    try:
        header, values = list(book.active.rows)
        assert header[0].value == "=cabecera" and header[0].data_type == "s"
        assert values[0].value == "=1+1" and values[0].data_type == "s"
        assert values[1].value == "1234567890123456"
        assert json.loads(values[2].value) == {"active": True}
        assert json.loads(values[3].value) == [1, 2]
    finally:
        book.close()
    assert csv_path.read_text(encoding="utf-8-sig").startswith("'=cabecera,id,meta,items\n'=1+1")
    with pytest.raises(ValueError, match="archivos de origen"):
        export_dataset(catalog, version, catalog.parquet(version))

    csv_version = import_dataset(catalog, project, csv_path, ImportOptions())
    before = csv_path.read_bytes()
    with pytest.raises(ValueError, match="archivos de origen"):
        export_dataset(catalog, csv_version, csv_path)
    assert csv_path.read_bytes() == before


def test_reads_legacy_excel_biff(tmp_path):
    def record(code, body=b""):
        return struct.pack("<HH", code, len(body)) + body

    def label(index, value):
        return record(4, struct.pack("<HH3xB", index, 0, len(value)) + value)

    source = tmp_path / "legado.xls"
    source.write_bytes(
        record(9, struct.pack("<HH", 2, 0x10))
        + label(0, b"Codigo")
        + label(1, b"0001")
        + record(10)
    )
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Excel", "")
    sheet = sheets(source)[0]
    version = import_dataset(catalog, project, source, ImportOptions(sheet=sheet))
    assert data(catalog, version) == [("0001",)]


def test_catalog_migration_preserves_projects_and_snapshots(library):
    catalog, project, original = library
    with catalog.connect() as db:
        db.execute("DROP TABLE quality_rules")
        db.execute("PRAGMA user_version=1")
    upgraded = Catalog(catalog.root)
    assert upgraded.projects()[0]["id"] == project
    assert upgraded.datasets(project)[0]["id"] == original
    assert upgraded.quality_rules(original) == []
