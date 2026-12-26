import duckdb
import pytest
from openpyxl import Workbook

from dataqualitylab.engine import ImportOptions, guess_delimited, import_dataset, query_page, sheets
from dataqualitylab.repository import Catalog


@pytest.fixture
def catalog(tmp_path):
    return Catalog(tmp_path / "library")


def test_project_persists(catalog):
    project = catalog.save_project("Ventas", "Importación mensual")
    catalog.save_project("Ventas 2026", "Actualizado", project)
    catalog.select_project(project)
    reopened = Catalog(catalog.root)
    assert reopened.active_project() == project
    assert reopened.projects()[0]["name"] == "Ventas 2026"


def test_csv_preserves_codes_and_source(catalog, tmp_path):
    source = tmp_path / "origen.csv"
    raw = "id;ciudad\n001;Córdoba\n002;Málaga\n003;\n".encode("cp1252")
    source.write_bytes(raw)
    delimiter, encoding = guess_delimited(source)
    project = catalog.save_project("Ventas", "")
    dataset = import_dataset(catalog, project, source, ImportOptions(delimiter, encoding))
    assert catalog.datasets(project)[0]["rows"] == 3
    assert query_page(catalog.parquet(dataset), 1, 2) == [("002", "Málaga"), ("003", None)]
    assert source.read_bytes() == raw


def test_header_only_csv(catalog, tmp_path):
    source = tmp_path / "empty.csv"
    source.write_text("id,name\n", encoding="utf-8")
    project = catalog.save_project("P", "")
    dataset = import_dataset(catalog, project, source, ImportOptions())
    assert query_page(catalog.parquet(dataset), 0, 250) == []


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("data.json", '[{"id":1},{"id":2}]'),
        ("data.jsonl", '{"id":1}\n{"id":2}\n'),
    ],
)
def test_json_formats(catalog, tmp_path, filename, content):
    source = tmp_path / filename
    source.write_text(content, encoding="utf-8")
    project = catalog.save_project("P", "")
    dataset = import_dataset(catalog, project, source, ImportOptions())
    assert query_page(catalog.parquet(dataset), 0, 10) == [(1,), (2,)]


def test_excel_sheet_selection(catalog, tmp_path):
    source = tmp_path / "data.xlsx"
    book = Workbook()
    selected = book.create_sheet("Ventas")
    selected.append(["Código", "Total"])
    selected.append(["001", 22])
    selected.append(["002", None])
    book.save(source)
    assert sheets(source) == ["Sheet", "Ventas"]

    project = catalog.save_project("P", "")
    dataset = import_dataset(catalog, project, source, ImportOptions(sheet="Ventas"))
    assert query_page(catalog.parquet(dataset), 0, 10) == [("001", 22), ("002", None)]


def test_invalid_csv_is_rolled_back(catalog, tmp_path):
    source = tmp_path / "duplicate.csv"
    source.write_text("Id,id\n1,2\n", encoding="utf-8")
    project = catalog.save_project("P", "")
    with pytest.raises(ValueError, match="duplicados"):
        import_dataset(catalog, project, source, ImportOptions())
    assert catalog.datasets(project) == []
    assert list((catalog.root / "datasets").iterdir()) == []


def test_sql_boundaries_and_quoted_path(catalog, tmp_path):
    source = tmp_path / "test's.csv"
    source.write_text("key\n1\n2\n", encoding="utf-8")
    project = catalog.save_project("P", "")
    dataset = import_dataset(catalog, project, source, ImportOptions(preserve_text=False))
    path = tmp_path / "test's.parquet"
    catalog.parquet(dataset).rename(path)
    assert query_page(path, 1, 10) == [(2,)]
    with pytest.raises(ValueError):
        query_page(path, -1, 10)
    with pytest.raises(duckdb.IOException):
        query_page(tmp_path / "missing.parquet", 0, 1)
