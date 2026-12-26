"""Navigation through immutable branches and comparison of two snapshots."""

import json
from dataclasses import dataclass
from pathlib import Path

from .quality import Dashboard, connection, dashboard, identifier


def parent_id(dataset: dict) -> str | None:
    return json.loads(dataset["options"]).get("parent_dataset")


@dataclass
class History:
    versions: dict[str, dict]

    def lineage(self, selected: str) -> list[dict]:
        result = []
        current = self.versions.get(selected)
        visited = set()
        while current is not None and current["id"] not in visited:
            visited.add(current["id"])
            result.append(current)
            current = self.versions.get(parent_id(current))
        return result

    def children(self, selected: str) -> list[dict]:
        return [version for version in self.versions.values() if parent_id(version) == selected]

    def related(self, selected: str) -> list[dict]:
        root = self.lineage(selected)[-1]["id"]
        return [
            version
            for version in self.versions.values()
            if self.lineage(version["id"])[-1]["id"] == root
        ]


@dataclass(frozen=True)
class Comparison:
    before: Dashboard
    after: Dashboard
    schema_before: dict[str, str]
    schema_after: dict[str, str]
    removed: int | None
    added: int | None
    before_examples: list[tuple]
    after_examples: list[tuple]


def compare(before: Path, after: Path, schema_before: dict, schema_after: dict) -> Comparison:
    before_report, after_report = dashboard(before), dashboard(after)
    with connection() as db:
        if schema_before == schema_after:
            columns = ", ".join(map(identifier, schema_before))
            query = (
                f"SELECT {columns} FROM read_parquet(?) EXCEPT ALL "
                f"SELECT {columns} FROM read_parquet(?)"
            )

            def difference(left, right):
                params = [str(left), str(right)]
                count = db.execute(f"SELECT count(*) FROM ({query})", params).fetchone()[0]
                sample = db.execute(f"SELECT * FROM ({query}) LIMIT 25", params).fetchall()
                return count, sample

            removed, left = difference(before, after)
            added, right = difference(after, before)
            schema_after = dict(schema_before)
        else:
            removed = added = None
            left = db.execute("SELECT * FROM read_parquet(?) LIMIT 25", [str(before)]).fetchall()
            right = db.execute("SELECT * FROM read_parquet(?) LIMIT 25", [str(after)]).fetchall()
    return Comparison(
        before_report, after_report, schema_before, schema_after, removed, added, left, right
    )
