"""Local project catalog. Every operation opens its own SQLite connection."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4


def timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Catalog:
    def __init__(self, root: Path):
        self.root = root
        (root / "datasets").mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] > 2:
                raise ValueError("Este catálogo requiere una versión más reciente.")
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
                    created TEXT NOT NULL, modified TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS datasets (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                    name TEXT NOT NULL, source TEXT NOT NULL, source_size INTEGER NOT NULL,
                    options TEXT NOT NULL, rows INTEGER NOT NULL, schema TEXT NOT NULL,
                    imported TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS datasets_project ON datasets(project_id, imported);
                CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS quality_rules (
                    id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(id),
                    name TEXT NOT NULL, definition TEXT NOT NULL, created TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS rules_dataset ON quality_rules(dataset_id, created);
                CREATE TABLE IF NOT EXISTS dataset_scores (
                    dataset_id TEXT PRIMARY KEY REFERENCES datasets(id),
                    measured TEXT NOT NULL, score REAL NOT NULL,
                    completeness REAL NOT NULL, uniqueness REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sql_table_names (
                    dataset_id TEXT PRIMARY KEY REFERENCES datasets(id),
                    project_id TEXT NOT NULL REFERENCES projects(id),
                    name TEXT COLLATE NOCASE NOT NULL,
                    UNIQUE(project_id, name)
                );
                PRAGMA user_version = 2;
                COMMIT;
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.root / "catalog.sqlite3")
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("PRAGMA foreign_keys = ON")
                yield db
        finally:
            db.close()

    def projects(self) -> list[sqlite3.Row]:
        with self.connect() as db:
            return db.execute("SELECT * FROM projects ORDER BY modified DESC, id").fetchall()

    def save_project(self, name: str, description: str, project_id: str | None = None) -> str:
        name = name.strip()
        if not name:
            raise ValueError("Escribe un nombre para el proyecto.")
        now = timestamp()
        with self.connect() as db:
            if project_id is None:
                project_id = uuid4().hex
                db.execute(
                    "INSERT INTO projects VALUES (?, ?, ?, ?, ?)",
                    (project_id, name, description, now, now),
                )
            else:
                db.execute(
                    "UPDATE projects SET name=?, description=?, modified=? WHERE id=?",
                    (name, description, now, project_id),
                )
        return project_id

    def active_project(self) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT value FROM preferences WHERE key='active_project'").fetchone()
            return row[0] if row else None

    def select_project(self, project_id: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO preferences VALUES ('active_project', ?)", (project_id,)
            )

    def datasets(self, project_id: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM datasets WHERE project_id=? ORDER BY imported, id", (project_id,)
            ).fetchall()

    def add_dataset(
        self,
        dataset_id: str,
        project_id: str,
        source: Path,
        size: int,
        options: dict,
        rows: int,
        schema: list[tuple[str, str]],
        *,
        name: str | None = None,
    ) -> None:
        now = timestamp()
        with self.connect() as db:
            db.execute(
                "INSERT INTO datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    dataset_id,
                    project_id,
                    name or source.name,
                    str(source),
                    size,
                    json.dumps(options),
                    rows,
                    json.dumps(schema),
                    now,
                ),
            )
            db.execute("UPDATE projects SET modified=? WHERE id=?", (now, project_id))

    def parquet(self, dataset_id: str) -> Path:
        return self.root / "datasets" / (UUID(dataset_id).hex + ".parquet")

    def record_score(self, dataset_id, report):
        if report.score is not None:
            with self.connect() as db:
                db.execute(
                    "INSERT OR IGNORE INTO dataset_scores VALUES (?, ?, ?, ?, ?)",
                    (dataset_id, timestamp(), report.score, report.completeness, report.uniqueness),
                )

    def dataset_score(self, dataset_id):
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM dataset_scores WHERE dataset_id=?", (dataset_id,)
            ).fetchone()

    def active_dataset(self, project_id: str) -> str | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT value FROM preferences WHERE key=?", (f"dataset:{project_id}",)
            ).fetchone()
        return row[0] if row else None

    def sql_table_names(self, project_id):
        with self.connect() as db:
            return dict(
                db.execute(
                    "SELECT dataset_id, name FROM sql_table_names WHERE project_id=?", (project_id,)
                ).fetchall()
            )

    def set_sql_table_name(self, project_id, dataset_id, name):
        with self.connect() as db:
            db.execute(
                "INSERT INTO sql_table_names (dataset_id, project_id, name) "
                "SELECT id, project_id, ? FROM datasets WHERE project_id=? AND id=? "
                "ON CONFLICT(dataset_id) DO UPDATE SET name=excluded.name",
                (name, project_id, dataset_id),
            )

    def workspace(self, project_id: str) -> str | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT value FROM preferences WHERE key=?", (f"workspace:{project_id}",)
            ).fetchone()
        return row[0] if row else None

    def save_workspace(self, project_id: str, snapshot: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO preferences VALUES (?, ?)",
                (f"workspace:{project_id}", snapshot),
            )

    def select_dataset(self, project_id: str, dataset_id: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO preferences VALUES (?, ?)",
                (f"dataset:{project_id}", dataset_id),
            )

    def protected_sources(self) -> list[Path]:
        with self.connect() as db:
            return [Path(row[0]) for row in db.execute("SELECT DISTINCT source FROM datasets")]

    def quality_rules(self, root: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM quality_rules WHERE dataset_id=? ORDER BY created, id", (root,)
            ).fetchall()

    def add_rule(self, root: str, name: str, definition: dict) -> str:
        rule_id = uuid4().hex
        with self.connect() as db:
            db.execute(
                "INSERT INTO quality_rules VALUES (?, ?, ?, ?, ?)",
                (rule_id, root, name, json.dumps(definition), timestamp()),
            )
        return rule_id

    def update_rule(self, root: str, rule_id: str, name: str, definition: dict) -> None:
        with self.connect() as db:
            changed = db.execute(
                "UPDATE quality_rules SET name=?, definition=? WHERE dataset_id=? AND id=?",
                (name, json.dumps(definition), root, rule_id),
            ).rowcount
            if not changed:
                raise ValueError("La regla ya no existe en este dataset.")

    def delete_rule(self, root: str, rule_id: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM quality_rules WHERE dataset_id=? AND id=?", (root, rule_id))
