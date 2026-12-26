"""Persistent run history and local scheduler. Also usable without Qt."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from time import sleep, time
from uuid import uuid4

from .pipelines import Pipeline, execute_pipeline
from .repository import Catalog, timestamp


def signature(path):
    try:
        stat = Path(path).stat()
        return f"{stat.st_mtime_ns}:{stat.st_size}" if Path(path).is_file() else None
    except OSError:
        return None


class Automation:
    def __init__(self, catalog):
        self.catalog = catalog
        with catalog.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS pipelines (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
                    definition TEXT NOT NULL, next_at REAL, processed TEXT, observed TEXT
                );
                CREATE TABLE IF NOT EXISTS pipeline_runs (
                    id TEXT PRIMARY KEY, pipeline TEXT NOT NULL REFERENCES pipelines(id),
                    started TEXT NOT NULL, finished TEXT, status TEXT NOT NULL,
                    trigger TEXT NOT NULL, detail TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS pipeline_active_run
                    ON pipeline_runs(pipeline) WHERE status='running';
            """)

    def save(self, project, pipeline, pipeline_id=None):
        pipeline.validate()
        pipeline = replace(pipeline, source=str(Path(pipeline.source).resolve()))
        definition = pipeline.to_json()
        due = time() + pipeline.interval_minutes * 60 if pipeline.interval_minutes else None
        initial = signature(pipeline.source)
        key = pipeline_id or uuid4().hex
        with self.catalog.connect() as db:
            if pipeline_id:
                if not db.execute(
                    "UPDATE pipelines SET definition=?, next_at=?, processed=?, observed=? WHERE id=? AND project=?",
                    (definition, due, initial, initial, key, project),
                ).rowcount:
                    raise ValueError("El pipeline no pertenece a este proyecto.")
            else:
                db.execute(
                    "INSERT INTO pipelines VALUES (?, ?, ?, ?, ?, ?)",
                    (key, project, definition, due, initial, initial),
                )
        return key

    def list(self, project=None):
        with self.catalog.connect() as db:
            if project is None:
                return db.execute("SELECT * FROM pipelines ORDER BY id").fetchall()
            return db.execute(
                "SELECT * FROM pipelines WHERE project=? ORDER BY id", (project,)
            ).fetchall()

    def runs(self, pipeline):
        with self.catalog.connect() as db:
            return db.execute(
                "SELECT * FROM pipeline_runs WHERE pipeline=? ORDER BY started DESC,id", (pipeline,)
            ).fetchall()

    def directory(self, run):
        return self.catalog.root / "runs" / uuid_from_id(run)

    def claim(self, key, *, manual=False, now=None):
        now = time() if now is None else now
        with self.catalog.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM pipelines WHERE id=?", (key,)).fetchone()
            if row is None:
                raise ValueError("Pipeline inexistente.")
            if db.execute(
                "SELECT 1 FROM pipeline_runs WHERE pipeline=? AND status='running'", (key,)
            ).fetchone():
                if manual:
                    raise ValueError("Este pipeline ya tiene una ejecución en curso.")
                return None
            pipeline = Pipeline.from_json(row["definition"])
            current = signature(pipeline.source) if pipeline.watch_file else None
            file_due = (
                pipeline.watch_file
                and current is not None
                and current == row["observed"]
                and current != row["processed"]
            )
            if pipeline.watch_file:
                db.execute("UPDATE pipelines SET observed=? WHERE id=?", (current, key))
            scheduled = row["next_at"] is not None and row["next_at"] <= now
            if not (manual or scheduled or file_due):
                return None
            trigger = "manual" if manual else "archivo" if file_due else "programado"
            if scheduled:
                db.execute(
                    "UPDATE pipelines SET next_at=? WHERE id=?",
                    (now + pipeline.interval_minutes * 60, key),
                )
            if (
                pipeline.watch_file
                and current is not None
                and (manual or file_due or current == row["observed"])
            ):
                db.execute("UPDATE pipelines SET processed=? WHERE id=?", (current, key))
            run = uuid4().hex
            db.execute(
                "INSERT INTO pipeline_runs VALUES (?, ?, ?, NULL, 'running', ?, '')",
                (run, key, timestamp(), trigger),
            )
        return run, pipeline

    def run_claim(self, claim):
        if claim is None:
            return None
        run, pipeline = claim
        try:
            detail = json.dumps(execute_pipeline(pipeline, self.directory(run)), ensure_ascii=False)
            status = "success"
        except Exception as error:  # noqa: BLE001 - persist job failures and continue scheduling
            detail, status = str(error), "error"
        with self.catalog.connect() as db:
            db.execute(
                "UPDATE pipeline_runs SET finished=?, status=?, detail=? WHERE id=?",
                (timestamp(), status, detail, run),
            )
        return run, status

    def tick(self):
        results = []
        for row in self.list():
            result = self.run_claim(self.claim(row["id"]))
            if result:
                results.append(result)
        return results

    def recover(self, run):
        with self.catalog.connect() as db:
            return db.execute(
                "UPDATE pipeline_runs SET finished=?, status='error',detail=? WHERE id=? AND status='running'",
                (timestamp(), "Marcada como interrumpida por el usuario.", run),
            ).rowcount


def uuid_from_id(value):
    from uuid import UUID

    return UUID(value).hex


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Ejecuta pipelines de Data Quality Lab sin abrir Qt."
    )
    parser.add_argument(
        "--root", type=Path, required=True, help="Carpeta de datos de la aplicación"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("tick", help="Ejecuta las tareas pendientes una vez")
    commands.add_parser("watch", help="Ejecuta las tareas pendientes continuamente")
    commands.add_parser("list", help="Lista los pipelines y sus IDs")
    run = commands.add_parser("run", help="Ejecuta un pipeline inmediatamente")
    run.add_argument("id")
    recover = commands.add_parser(
        "recover", help="Marca una ejecución interrumpida tras confirmar que se detuvo"
    )
    recover.add_argument("id")
    args = parser.parse_args(argv)
    if not (args.root / "catalog.sqlite3").is_file():
        parser.error("La carpeta indicada no contiene un catálogo.")
    automation = Automation(Catalog(args.root))
    if args.command == "list":
        for row in automation.list():
            print(row["id"], Pipeline.from_json(row["definition"]).name)
    elif args.command == "recover":
        return 0 if automation.recover(args.id) else 1
    elif args.command == "run":
        result = automation.run_claim(automation.claim(args.id, manual=True))
        print(*result)
        return 0 if result[1] == "success" else 1
    elif args.command == "tick":
        results = automation.tick()
        for result in results:
            print(*result)
        return int(any(status == "error" for _, status in results))
    else:
        try:
            while True:
                for result in automation.tick():
                    print(*result, flush=True)
                sleep(5)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
