import json

import polars as pl
import pytest

from dataqualitylab.engine import ImportOptions, import_dataset, query_page
from dataqualitylab.repository import Catalog
from dataqualitylab.wrangling import (
    Aggregate,
    Concat,
    Group,
    Join,
    Pivot,
    Unpivot,
    apply_operation,
    preview,
)


@pytest.fixture
def datasets(tmp_path):
    catalog = Catalog(tmp_path / "library")
    project = catalog.save_project("Integración", "")

    def snapshot(name, values):
        path = tmp_path / f"{name}.parquet"
        pl.DataFrame(values).write_parquet(path)
        return import_dataset(catalog, project, path, ImportOptions())

    left = snapshot(
        "ventas",
        {
            "id": [1, 1, 2, 3, None],
            "zona": ["N", "N", "S", "S", "N"],
            "importe": [10, 20, 5, None, 90],
        },
    )
    right = snapshot(
        "clientes",
        {
            "id": [1, 1, 2, 4, None],
            "zona": ["N", "S", "S", "S", "N"],
            "cliente": ["A", "B", "C", "D", "X"],
        },
    )
    return catalog, project, snapshot, left, right


@pytest.mark.parametrize(
    ("kind", "rows"),
    [
        ("inner", 5),
        ("left", 7),
        ("right", 7),
        ("full", 9),
        ("semi", 3),
        ("anti", 2),
        ("cross", 25),
    ],
)
def test_join_counts_and_saved_rows(datasets, kind, rows):
    catalog, project, _, left, right = datasets
    variant = Join(kind, ("id",), ("id",))
    prediction = preview(catalog, left, variant, right)
    assert prediction.rows == rows
    assert len(prediction.sample) == rows
    assert prediction.join.cardinality == ("Producto cartesiano" if kind == "cross" else "N:N")
    if kind != "cross":
        assert (prediction.join.left_matched, prediction.join.right_unmatched) == (3, 2)
        assert (prediction.join.left_duplicate_keys, prediction.join.right_duplicate_keys) == (1, 1)
    left_record = next(dict(row) for row in catalog.datasets(project) if row["id"] == left)
    result = apply_operation(catalog, left_record, variant, prediction, right)
    assert len(query_page(catalog.parquet(result), 0, 100)) == rows
    options = json.loads(
        next(row for row in catalog.datasets(project) if row["id"] == result)["options"]
    )
    assert options["parent_dataset"] == left
    assert options["operation"]["right_dataset"] == right
    assert len(query_page(catalog.parquet(left), 0, 100)) == 5


def test_join_composite_and_nan_keys(datasets):
    catalog, _, snapshot, left, right = datasets
    prediction = preview(catalog, left, Join("inner", ("id", "zona"), ("id", "zona")), right)
    assert prediction.sample == [(1, "N", 10, "A"), (1, "N", 20, "A"), (2, "S", 5, "C")]
    assert prediction.join.cardinality == "N:1"
    left = snapshot("floats_a", {"k": [0.0, float("nan"), None]})
    right = snapshot("floats_b", {"k": [0.0, float("nan"), None]})
    result = preview(catalog, left, Join("inner", ("k",), ("k",)), right)
    assert result.rows == len(result.sample) == 1 and result.join.left_unmatched == 2


def test_join_preflight_reports_explosion_without_creating_rows(datasets):
    catalog, _, snapshot, _, _ = datasets
    first = snapshot("many_a", {"key": [1] * 1000})
    second = snapshot("many_b", {"key": [1] * 1000})
    result = preview(catalog, first, Join("inner", ("key",), ("key",)), second)
    assert result.rows == 1_000_000 and result.sample == []


def test_concat_strict_union_and_horizontal(datasets):
    catalog, _, snapshot, left, right = datasets
    with pytest.raises(ValueError, match="mismas columnas"):
        preview(catalog, left, Concat("vertical"), right)
    reorder = snapshot("reorder", {"importe": [9], "zona": ["N"], "id": [9]})
    strict = preview(catalog, left, Concat("vertical"), reorder)
    assert strict.rows == 6 and strict.sample[-1] == (9, "N", 9)
    union = preview(catalog, left, Concat("diagonal"), right)
    assert union.rows == 10 and union.sample[-1] == (None, "N", None, "X")
    first = snapshot("horizontal_a", {"id": [1, 2, 3]})
    second = snapshot("horizontal_b", {"id": [20]})
    result = preview(catalog, first, Concat("horizontal"), second)
    assert result.columns == (("id", "Int64"), ("id_der", "Int64"))
    assert result.sample == [(1, 20), (2, None), (3, None)]


def test_grouping_precise_sum_and_empty_group(datasets):
    catalog, _, snapshot, left, _ = datasets
    result = preview(
        catalog,
        left,
        Group(
            ("zona",),
            (
                Aggregate("SUM", "importe", "total"),
                Aggregate("AVG", "importe"),
                Aggregate("COUNT ROWS"),
                Aggregate("COUNT", "importe"),
                Aggregate("COUNT DISTINCT", "id"),
            ),
        ),
    )
    assert result.sample == [("N", 120, 40.0, 3, 3, 1), ("S", 5, 5.0, 2, 1, 2)]
    large = snapshot("large", {"n": [2**63 - 1, 1]})
    assert preview(catalog, large, Group((), (Aggregate("SUM", "n"),))).sample == [(2**63,)]
    only_null = snapshot("empty_sum", {"n": pl.Series([None], dtype=pl.Int64)})
    assert preview(catalog, only_null, Group((), (Aggregate("SUM", "n"),))).sample == [(None,)]


def test_pivot_and_unpivot(datasets):
    catalog, _, snapshot, left, _ = datasets
    pivot = preview(catalog, left, Pivot(("id",), "zona", "importe", "SUM"))
    assert [name for name, _ in pivot.columns] == ["id", "N", "S"]
    assert pivot.sample == [(1, 30, None), (2, None, 5), (3, None, None), (None, 90, None)]
    counted = preview(catalog, left, Pivot(("id",), "zona", "", "COUNT ROWS"))
    assert counted.sample == [(1, 2, 0), (2, 0, 1), (3, 0, 1), (None, 1, 0)]
    wide = snapshot("wide", {"id": [1, 2], "enero": [20, None], "febrero": [30, 40]})
    result = preview(catalog, wide, Unpivot(("enero", "febrero"), "mes", "total"))
    assert result.rows == 4
    assert set(result.sample) == {
        (1, "enero", 20),
        (2, "enero", None),
        (1, "febrero", 30),
        (2, "febrero", 40),
    }
    with pytest.raises(ValueError, match="tipo común"):
        preview(catalog, left, Unpivot(("zona", "importe")))


def test_pivot_keeps_empty_and_case_distinct_categories(datasets):
    catalog, _, snapshot, _, _ = datasets
    source = snapshot(
        "categories",
        {
            "id": [1] * 5,
            "tipo": ["A", "a", "", None, "id"],
            "valor": [7, 8, 9, 10, 11],
        },
    )
    result = preview(catalog, source, Pivot(("id",), "tipo", "valor", "SUM"))
    assert [name for name, _ in result.columns] == ["id", "A", "a_2", "(vacío)", "(nulo)", "id_2"]
    assert result.sample == [(1, 7, 8, 9, 10, 11)]
