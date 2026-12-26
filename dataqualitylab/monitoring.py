"""Persistent monitoring schedule, observations, and alert inbox."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from time import sleep, time
from uuid import uuid4

from .observability import Monitor, detect_changes, snapshot
from .repository import Catalog, timestamp


class Monitoring:
    def __init__(self, catalog):
        self.catalog = catalog
        with catalog.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS monitors (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
                    definition TEXT NOT NULL, generation INTEGER NOT NULL, next_at REAL
                );
                CREATE TABLE IF NOT EXISTS monitoring_runs (
                    id TEXT PRIMARY KEY, monitor TEXT NOT NULL REFERENCES monitors(id),
                    generation INTEGER NOT NULL, started TEXT NOT NULL, finished TEXT,
                    trigger TEXT NOT NULL, status TEXT NOT NULL, metrics TEXT, changes TEXT, error TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS monitor_active_run
                    ON monitoring_runs(monitor) WHERE status='running';
                CREATE INDEX IF NOT EXISTS monitoring_history
                    ON monitoring_runs(monitor, generation, started DESC);
                CREATE TABLE IF NOT EXISTS monitoring_alerts (
                    id TEXT PRIMARY KEY, monitor TEXT NOT NULL REFERENCES monitors(id),
                    run TEXT NOT NULL REFERENCES monitoring_runs(id), created TEXT NOT NULL,
                    kind TEXT NOT NULL, severity TEXT NOT NULL, message TEXT NOT NULL, reviewed TEXT
                );
                CREATE INDEX IF NOT EXISTS alerts_by_monitor
                    ON monitoring_alerts(monitor, reviewed, created DESC);
            """)

    def save(self, project, monitor, key=None, *, now=None):
        now = time() if now is None else now
        monitor.validate()
        if monitor.engine == "sqlite":
            monitor = replace(monitor, file=str(Path(monitor.file).resolve()))
        definition = monitor.to_json()
        due = now + monitor.interval_minutes * 60 if monitor.enabled else None
        with self.catalog.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if key is None:
                key = uuid4().hex
                db.execute(
                    "INSERT INTO monitors VALUES (?, ?, ?, 1, ?)", (key, project, definition, due)
                )
            else:
                row = db.execute(
                    "SELECT * FROM monitors WHERE id=? AND project=?", (key, project)
                ).fetchone()
                if row is None:
                    raise ValueError("Monitor inexistente para este proyecto.")
                old = Monitor.from_json(row["definition"])
                changed = old.identity() != monitor.identity()
                if (
                    not changed
                    and old.interval_minutes == monitor.interval_minutes
                    and old.enabled == monitor.enabled
                ):
                    due = row["next_at"]
                db.execute(
                    "UPDATE monitors SET definition=?,generation=?,next_at=? WHERE id=?",
                    (definition, row["generation"] + int(changed), due, key),
                )
        return key

    def monitors(self, project=None):
        with self.catalog.connect() as db:
            if project is None:
                return db.execute("SELECT * FROM monitors ORDER BY id").fetchall()
            return db.execute(
                "SELECT * FROM monitors WHERE project=? ORDER BY id", (project,)
            ).fetchall()

    def runs(self, key, limit=200):
        with self.catalog.connect() as db:
            return db.execute(
                "SELECT * FROM monitoring_runs WHERE monitor=? ORDER BY started DESC,rowid DESC LIMIT ?",
                (key, limit),
            ).fetchall()

    def alerts(self, key, limit=200):
        with self.catalog.connect() as db:
            return db.execute(
                "SELECT * FROM monitoring_alerts WHERE monitor=? "
                "ORDER BY (reviewed IS NOT NULL), created DESC,rowid DESC LIMIT ?",
                (key, limit),
            ).fetchall()

    def unread(self, key):
        with self.catalog.connect() as db:
            return db.execute(
                "SELECT count(*) FROM monitoring_alerts WHERE monitor=? AND reviewed IS NULL",
                (key,),
            ).fetchone()[0]

    def acknowledge(self, key, alert):
        with self.catalog.connect() as db:
            db.execute(
                "UPDATE monitoring_alerts SET reviewed=? WHERE monitor=? AND id=? AND reviewed IS NULL",
                (timestamp(), key, alert),
            )

    def claim(self, key, *, manual=False, now=None):
        now = time() if now is None else now
        with self.catalog.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM monitors WHERE id=?", (key,)).fetchone()
            if row is None:
                raise ValueError("Monitor inexistente.")
            monitor = Monitor.from_json(row["definition"])
            due = row["next_at"]
            scheduled = monitor.enabled and due is not None and due <= now
            if not (scheduled or manual):
                return None
            if db.execute(
                "SELECT 1 FROM monitoring_runs WHERE monitor=? AND status='running'", (key,)
            ).fetchone():
                if manual:
                    raise ValueError("Este monitor ya tiene una ejecución en curso.")
                return None
            if scheduled:
                db.execute(
                    "UPDATE monitors SET next_at=? WHERE id=?",
                    (now + monitor.interval_minutes * 60, key),
                )
            run = uuid4().hex
            db.execute(
                "INSERT INTO monitoring_runs VALUES (?, ?, ?, ?, NULL, ?, 'running', NULL, NULL, NULL)",
                (run, key, row["generation"], timestamp(), "manual" if manual else "programado"),
            )
            return run, key, row["generation"], monitor

    def run_claim(self, claim, password=None):
        if claim is None:
            return None
        run, key, generation, monitor = claim
        try:
            metrics = snapshot(monitor, password)
            encoded = json.dumps(metrics, ensure_ascii=False, allow_nan=False)
        except Exception as exc:  # noqa: BLE001 - a failed source is recorded without stopping other monitors
            error = str(exc)
            if password:
                error = error.replace(password, "••••")
            return self.finish(run, key, generation, monitor, error=error)
        return self.finish(run, key, generation, monitor, metrics=metrics, encoded=encoded)

    def finish(self, run, key, generation, monitor, *, metrics=None, encoded=None, error=None):
        with self.catalog.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            running = db.execute("SELECT status FROM monitoring_runs WHERE id=?", (run,)).fetchone()
            if not running or running["status"] != "running":
                return run, "interrupted", 0
            latest = db.execute(
                "SELECT status FROM monitoring_runs WHERE monitor=? AND generation=? AND id<>? "
                "AND status IN ('success','error') ORDER BY finished DESC,rowid DESC LIMIT 1",
                (key, generation, run),
            ).fetchone()
            changes, findings = {}, []
            status = "error" if error is not None else "success"
            if error is not None:
                if not latest or latest["status"] != "error":
                    findings.append(
                        ("origen", "Alta", f"Falló la lectura de «{monitor.table}»: {error}")
                    )
            else:
                if latest and latest["status"] == "error":
                    findings.append(
                        ("recuperación", "Info", f"Se restableció la lectura de «{monitor.table}»")
                    )
                baseline = db.execute(
                    "SELECT metrics FROM monitoring_runs WHERE monitor=? AND generation=? AND status='success' "
                    "ORDER BY finished DESC,rowid DESC LIMIT 1",
                    (key, generation),
                ).fetchone()
                if baseline:
                    changes, detected = detect_changes(
                        json.loads(baseline["metrics"]), metrics, monitor
                    )
                    findings.extend(detected)
            finished = timestamp()
            db.execute(
                "UPDATE monitoring_runs SET finished=?,status=?,metrics=?,changes=?,error=? WHERE id=?",
                (finished, status, encoded, json.dumps(changes, ensure_ascii=False), error, run),
            )
            db.executemany(
                "INSERT INTO monitoring_alerts VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                [
                    (uuid4().hex, key, run, finished, kind, severity, message)
                    for kind, severity, message in findings
                ],
            )
        return run, status, len(findings)

    def recover(self, run):
        with self.catalog.connect() as db:
            return bool(
                db.execute(
                    "UPDATE monitoring_runs SET status='interrupted',finished=?,error=? WHERE id=? AND status='running'",
                    (timestamp(), "Marcada como interrumpida por el usuario.", run),
                ).rowcount
            )

    def tick(self, passwords=None):
        passwords = passwords or {}
        results = []
        for row in self.monitors():
            claim = self.claim(row["id"])
            if claim:
                results.append(self.run_claim(claim, passwords.get(row["id"])))
        return results


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Ejecuta el monitoreo de Data Quality Lab sin abrir Qt."
    )
    parser.add_argument(
        "--root", type=Path, required=True, help="Carpeta de datos de la aplicación"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "tick", "watch"):
        commands.add_parser(name)
    for name in ("run", "recover"):
        command = commands.add_parser(name)
        command.add_argument("id")
    args = parser.parse_args(argv)
    if not (args.root / "catalog.sqlite3").is_file():
        parser.error("La carpeta indicada no contiene un catálogo.")
    store = Monitoring(Catalog(args.root))
    if args.command == "list":
        for row in store.monitors():
            print(row["id"], Monitor.from_json(row["definition"]).name)
    elif args.command == "recover":
        return int(not store.recover(args.id))
    elif args.command == "run":
        try:
            result = store.run_claim(store.claim(args.id, manual=True))
        except ValueError as error:
            parser.error(str(error))
        print(*result)
        return int(result[1] != "success")
    elif args.command == "tick":
        results = store.tick()
        for result in results:
            print(*result)
        return int(any(status != "success" for _, status, _ in results))
    else:
        try:
            while True:
                for result in store.tick():
                    print(*result, flush=True)
                sleep(5)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
