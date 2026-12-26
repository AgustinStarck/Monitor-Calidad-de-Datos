import math

import polars as pl
import pytest

from dataqualitylab.analytics import anomalies, correlations, dataset_comparison, similar_rows


def snapshot(tmp_path, name, values):
    path = tmp_path / (name + ".parquet")
    pl.DataFrame(values).write_parquet(path)
    return path


def test_correlations_use_pairs_and_average_ties(tmp_path):
    path = snapshot(
        tmp_path,
        "stats",
        {
            "x": [1.0, 2.0, 2.0, 3.0, None, 4.0],
            "y": [4.0, 1.0, 2.0, 3.0, 9.0, float("inf")],
            "constant": [1] * 6,
        },
    )
    pearson = correlations(path, ("x", "y", "constant"), "Pearson")
    spearman = correlations(path, ("x", "y"), "Spearman")
    assert pearson.counts[0][1] == 4
    assert pearson.values[0][1] == pytest.approx(-1 / math.sqrt(10))
    assert spearman.values[0][1] == pytest.approx(-1 / math.sqrt(10))
    assert pearson.values[0][2] is None
    assert pearson.values[2][2] is None
    assert pearson.values[1][0] == pearson.values[0][1]


@pytest.mark.parametrize(("method", "factor"), [("IQR", 1.5), ("Z-score", 2), ("MAD", 3.5)])
def test_anomalies_flag_known_row_without_changing_input(tmp_path, method, factor):
    path = snapshot(tmp_path, "values", {"x": [0.0, 0.0, None, 0.0, 0.0, 0.0, 999.0, float("inf")]})
    report = anomalies(path, ("x",), method, factor)
    assert (report.evaluated, report.excluded, report.flagged) == (6, 2, 1)
    assert report.examples == [(7, 999.0)]
    assert report.sample[-1] == (7, 999.0, True)
    assert pl.read_parquet(path).height == 8


def test_isolation_forest_reproducible(tmp_path):
    path = snapshot(
        tmp_path,
        "cloud",
        {
            "x": [i % 3 for i in range(60)] + [1000],
            "y": [i % 5 for i in range(60)] + [1200],
        },
    )
    result = anomalies(path, ("x", "y"), "Isolation Forest", 4)
    assert 61 in {item[0] for item in result.examples}
    assert result.examples == anomalies(path, ("x", "y"), "Isolation Forest", 4).examples


def test_fuzzy_pairs_use_normalization_and_exact_blocking(tmp_path):
    path = snapshot(
        tmp_path,
        "names",
        {
            "nombre": ["Pérez, Juan", "JUAN PEREZ", "Nora", "Juan Perez", None],
            "sede": ["A", "A", "A", "B", "A"],
        },
    )
    result = similar_rows(path, "nombre", 90, "sede")
    assert result.tested == 3
    assert result.matches == 1
    assert result.examples == [(1, "Pérez, Juan", 2, "JUAN PEREZ", 100.0)]
    assert result.histogram[-1] == ("80–100", 1)
    assert similar_rows(path, "nombre", 90).matches == 3


def test_comparison_between_unrelated_datasets(tmp_path):
    before = snapshot(tmp_path, "baseline", {"id": [1, 2, 3], "total": [5, 10, 30]})
    after = snapshot(tmp_path, "current", {"id": [1, 2, 4], "total": [7, 10, 50]})
    schema = {"id": "Int64", "total": "Int64"}
    keyed = dataset_comparison(before, after, (schema, schema), ("id",))
    assert (keyed.quality.added, keyed.quality.removed, keyed.changed) == (1, 1, 1)
    assert set(keyed.key_examples) == {("Agregada", 4), ("Eliminada", 3), ("Modificada", 1)}
    unkeyed = dataset_comparison(before, after, (schema, schema))
    assert (unkeyed.quality.added, unkeyed.quality.removed, unkeyed.changed) == (2, 2, None)


def test_comparison_rejects_non_unique_keys(tmp_path):
    left = snapshot(tmp_path, "baseline", {"id": [1, 1]})
    right = snapshot(tmp_path, "current", {"id": [1, 2]})
    schema = {"id": "Int64"}
    with pytest.raises(ValueError, match="únicas"):
        dataset_comparison(left, right, (schema, schema), ("id",))
