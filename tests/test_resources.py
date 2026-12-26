from pathlib import Path

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq

from dataqualitylab.engine import _stream_excel, excel_frame, query_page
from dataqualitylab.quality import connection
from dataqualitylab.session import Session


def test_row_group_page_crosses_multiple_groups(tmp_path):
    path = tmp_path / "rows.parquet"
    pq.write_table(
        pa.table({"id": list(range(4000)), "str": ["A"] * 4000}), path, row_group_size=129
    )
    assert query_page(path, 121, 500) == [(i, "A") for i in range(121, 621)]
    assert query_page(path, 3998, 250) == [(3998, "A"), (3999, "A")]
    assert query_page(path, 4000, 250) == []


def test_streaming_excel_preserves_types_across_late_blocks(tmp_path):
    class Sheet:
        @property
        def values(self):
            return iter(
                [
                    ("id", "monto", "variable", "grande", "faltante"),
                    (1, 5, 2, 2**53 + 1, None),
                    (2, None, 10, 5, None),
                    (3, 9.5, "tarde", 3.5, None),
                ]
            )

    path = tmp_path / "sheet.parquet"
    _stream_excel(Sheet(), path, block_size=2)
    actual = pl.read_parquet(path)
    reference = excel_frame(Sheet().values)
    assert actual.schema == reference.schema
    assert actual.rows() == reference.rows()


def test_memory_budget_applies_to_analytical_connections(monkeypatch):
    monkeypatch.setenv("DQL_DUCKDB_MEMORY_MB", "192")
    with connection() as db:
        limit = db.execute("SELECT current_setting('memory_limit')").fetchone()[0]
        directory = Path(db.execute("SELECT current_setting('temp_directory')").fetchone()[0])
        assert directory.is_dir()
    assert limit.startswith("183.")  # DuckDB reports decimal MB as binary MiB.
    assert not directory.exists()


def test_corrupt_or_incomplete_session_is_ignored():
    assert Session.parse("garbage") == Session()
    session = Session.parse('{"version":1,"offset":-8,"draft":"select 1","spec":[]}')
    assert session.offset == 0 and session.spec is None
    assert session.draft == "select 1"
