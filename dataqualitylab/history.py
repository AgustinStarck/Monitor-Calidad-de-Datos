"""Navigation through immutable branches and comparison of two snapshots."""

import json
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp

from .quality import Dashboard, connection, dashboard, identifier


def parent_id(dataset: dict) -> str | None:
    return json.loads(dataset["options"]).get("parent_dataset")


def dataset_dependencies(dataset):
    options = json.loads(dataset["options"])
    operation = options.get("operation") or {}
    sources = [options.get("parent_dataset"), operation.get("right_dataset")]
    aliases, query = operation.get("aliases"), operation.get("query")
    if aliases and query:
        try:
            statement = sqlglot.parse_one(query, read="duckdb")
            ctes = {cte.alias_or_name.casefold() for cte in statement.find_all(exp.CTE)}
            lookup = {key.casefold(): value for key, value in aliases.items()}
            sources.extend(
                lookup.get(table.name.casefold())
                for table in statement.find_all(exp.Table)
                if table.name.casefold() not in ctes
            )
        except sqlglot.errors.ParseError:
            pass
    return tuple(dict.fromkeys(key for key in sources if key))


@dataclass
class History:
    versions: dict[str, dict]

    def provenance(self, selected):
        levels = {selected: 0}
        edges = []
        # Breadth-first traversal keeps shared inputs in a single node.
        pending = [selected]
        for child in pending:
            if child not in self.versions:
                continue
            for source in dataset_dependencies(self.versions[child]):
                edges.append((source, child))
                if source not in levels:
                    levels[source] = levels[child] + 1
                    pending.append(source)
        return levels, edges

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

            def difference(left, right, schema):
                columns = ", ".join(map(identifier, schema))
                query = (
                    f"SELECT {columns} FROM read_parquet(?) EXCEPT ALL "
                    f"SELECT {columns} FROM read_parquet(?)"
                )
                params = [str(left), str(right)]
                count = db.execute(f"SELECT count(*) FROM ({query})", params).fetchone()[0]
                sample = db.execute(f"SELECT * FROM ({query}) LIMIT 25", params).fetchall()
                return count, sample

            removed, left = difference(before, after, schema_before)
            added, right = difference(after, before, schema_after)
        else:
            removed = added = None
            left = db.execute("SELECT * FROM read_parquet(?) LIMIT 25", [str(before)]).fetchall()
            right = db.execute("SELECT * FROM read_parquet(?) LIMIT 25", [str(after)]).fetchall()
    return Comparison(
        before_report, after_report, schema_before, schema_after, removed, added, left, right
    )
