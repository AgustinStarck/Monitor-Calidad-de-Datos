"""Compare schema and distributions of immutable datasets."""

from dataclasses import dataclass

from .observability import _distribution, detect_changes
from .quality import connection, percentage


@dataclass(frozen=True)
class DriftThresholds:
    drift_threshold: float = 0.25
    volume_threshold: float = 25
    missing_threshold: float = 5


def compare_snapshots(before, after, comparison, thresholds=DriftThresholds()):
    def snapshot(path, schema, report):
        with connection() as db:
            cursor = db.execute(
                "SELECT * FROM read_parquet(?) USING SAMPLE reservoir(5000 ROWS) REPEATABLE (42)",
                [str(path)],
            )
            columns = [item[0] for item in cursor.description]
            rows = cursor.fetchall()
        return {
            "schema": [{"name": name, "type": kind} for name, kind in schema.items()],
            "rows": report.rows,
            "completeness": report.completeness,
            "missing_by_column": report.column_missing,
            "distributions": {
                name: _distribution([row[i] for row in rows]) for i, name in enumerate(columns)
            },
            "sample": len(rows),
        }

    left = snapshot(before, comparison.schema_before, comparison.before)
    right = snapshot(after, comparison.schema_after, comparison.after)
    changes, alerts = detect_changes(left, right, thresholds)
    columns = []
    for name in comparison.schema_before.keys() & comparison.schema_after.keys():
        old = percentage(comparison.before.column_missing[name], comparison.before.rows)
        new = percentage(comparison.after.column_missing[name], comparison.after.rows)
        delta = new - old if old is not None and new is not None else None
        distance = changes["distances"].get(name)
        flagged = (distance is not None and distance >= thresholds.drift_threshold) or (
            delta is not None and abs(delta) >= thresholds.missing_threshold
        )
        columns.append((name, distance, old, new, delta, "Revisar" if flagged else ""))
    columns.sort(key=lambda row: (not bool(row[-1]), -(row[1] or 0), row[0]))
    return changes, alerts, columns, (left["sample"], right["sample"])
