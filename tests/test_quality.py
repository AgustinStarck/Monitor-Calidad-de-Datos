import json
import math
from datetime import date
from statistics import stdev

import polars as pl
import pytest

from dataqualitylab.cleaning import Cleaning, affected_rows, clean_dataset
from dataqualitylab.engine import ImportOptions, import_dataset, query_page
from dataqualitylab.quality import aggregate, dashboard, profile
from dataqualitylab.repository import Catalog


@pytest.fixture
def snapshot(tmp_path):
    source = tmp_path / "ventas.parquet"
    amount = [12.5, 0, None, 7.5, 7.5, float("nan"), None]
    text = ["Norte", " N ", "\u2003", "Sur", "Sur", None, None]
    pl.DataFrame({"importe": amount, "segmento": text}).write_parquet(source)
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Ventas", "")
    dataset_id = import_dataset(catalog, project, source, ImportOptions())
    dataset = dict(catalog.datasets(project)[0])
    return catalog, dataset, catalog.parquet(dataset_id)


def test_exact_dashboard_counts(snapshot):
    _, _, path = snapshot
    report = dashboard(path)
    assert report.rows == 7
    assert report.cells == 14
    assert report.column_missing == {"importe": 3, "segmento": 3}
    assert report.rows_missing == report.empty_rows == 3
    assert (report.duplicate_groups, report.duplicate_rows, report.duplicate_excess) == (1, 2, 1)
    assert report.completeness == pytest.approx(100 * 8 / 14)
    assert report.uniqueness == pytest.approx(100 * 6 / 7)
    assert report.score == pytest.approx((100 * 8 / 14 + 100 * 6 / 7) / 2)


def test_column_profiles_and_aggregations(snapshot):
    _, _, path = snapshot
    amount = profile(path, "importe")
    assert amount.metrics["Mínimo"] == 0
    assert amount.metrics["Q1 (25 %)"] == pytest.approx(5.625)
    assert amount.metrics["Mediana"] == 7.5
    assert amount.metrics["Desviación estándar muestral"] == pytest.approx(
        stdev([0, 7.5, 7.5, 12.5])
    )
    assert sum(count for _, count in amount.histogram) == 4
    assert amount.metrics["Valores distintos"] == 3
    assert amount.metrics["Valores únicos"] == 2
    assert amount.frequencies[0] == ("7.5", 2)
    text = profile(path, "segmento")
    assert text.metrics["Con espacios en los bordes"] == 1
    assert text.metrics["Longitud promedio"] == 3.5
    assert aggregate(path, "importe", "SUM") == 27.5
    assert aggregate(path, "importe", "COUNT DISTINCT") == 3
    assert aggregate(path, "segmento", "COUNT") == 4
    with pytest.raises(ValueError, match="4 valores"):
        aggregate(path, "segmento", "SUM", True)


def test_empty_snapshot_and_extreme_numbers(tmp_path):
    path = tmp_path / "empty.parquet"
    pl.DataFrame(schema={"n": pl.Int64, "fecha": pl.Date}).write_parquet(path)
    report = dashboard(path)
    assert report.score is report.completeness is report.uniqueness is None
    assert report.duplicate_groups == 0
    assert profile(path, "n").histogram == []
    assert profile(path, "fecha").metrics["Primero"] is None

    pl.DataFrame(
        {"n": [-1e308, 1e308, math.inf, -math.inf, math.nan], "fecha": [date(2026, 1, 1)] * 5}
    ).write_parquet(path)
    result = profile(path, "n")
    assert result.metrics["Infinitos"] == 2
    assert result.metrics["Faltantes"] == 1
    assert sum(count for _, count in result.histogram) == 2
    assert profile(path, "fecha").metrics["Último"] == date(2026, 1, 1)


def test_fill_and_delete_create_new_datasets(snapshot):
    catalog, dataset, path = snapshot
    before = path.read_bytes()
    operation = Cleaning("constant", ("importe",), "1")
    assert affected_rows(path, operation) == 3
    filled_id = clean_dataset(catalog, dataset, operation)
    filled = catalog.parquet(filled_id)
    assert aggregate(filled, "importe", "SUM") == 30.5
    assert dashboard(filled).missing_cells == 3
    assert path.read_bytes() == before
    history = json.loads(catalog.datasets(dataset["project_id"])[-1]["options"])
    assert history == {
        "parent_dataset": dataset["id"],
        "affected_rows": 3,
        "operation": {"action": "constant", "columns": ["importe"], "value": "1"},
    }

    remove = Cleaning("delete", ("importe", "segmento"))
    assert affected_rows(path, remove) == 3
    pruned = catalog.parquet(clean_dataset(catalog, dataset, remove))
    assert query_page(pruned, 0, 10) == [(12.5, "Norte"), (0.0, " N "), (7.5, "Sur"), (7.5, "Sur")]

    mode = catalog.parquet(clean_dataset(catalog, dataset, Cleaning("mode", ("segmento",))))
    assert profile(mode, "segmento").frequencies[0] == ("Sur", 5)
    mean = catalog.parquet(clean_dataset(catalog, dataset, Cleaning("mean", ("importe",))))
    assert aggregate(mean, "importe", "SUM") == pytest.approx(48.125)


def test_invalid_numeric_fill_preserves_original_and_catalog(snapshot):
    catalog, dataset, path = snapshot
    with pytest.raises(ValueError):
        clean_dataset(catalog, dataset, Cleaning("constant", ("importe",), "NaN"))
    assert len(catalog.datasets(dataset["project_id"])) == 1
    assert list(path.parent.iterdir()) == [path]


def test_text_aggregation_with_explicit_conversion(tmp_path):
    path = tmp_path / "text.parquet"
    pl.DataFrame({"importe": ["12.5", "0", "  ", None, "-2.5"]}).write_parquet(path)
    assert aggregate(path, "importe", "SUM", True) == 10
    with pytest.raises(ValueError, match="numéricos"):
        aggregate(path, "importe", "SUM")
