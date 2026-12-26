"""Generate the fictional datasets shipped with Data Quality Lab."""

import argparse
import csv
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import polars as pl
from openpyxl import Workbook

FIELDS = ("venta_id", "cliente_id", "fecha", "region", "unidades", "importe", "correo")


def make_sales():
    rows = [
        {
            "venta_id": n,
            "cliente_id": (n - 1) % 12 + 1,
            "fecha": f"2026-04-{(n - 1) % 28 + 1:02}",
            "region": ("Norte", "Centro", "Sur")[(n - 1) % 3],
            "unidades": n % 9 + 1,
            "importe": (n % 9 + 1) * 19.5 + n % 5,
            "correo": f"cliente{(n - 1) % 12 + 1}@example.invalid",
        }
        for n in range(1, 65)
    ]
    rows[3]["correo"] = "correo-invalido"
    rows[6]["importe"] = None
    rows[11]["importe"] = 1120.0
    rows[13]["cliente_id"] = 999
    return [*rows, rows[17].copy()]


def write_demo(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    sales = make_sales()
    with (directory / "ventas.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(sales)
    aliases = [
        "Ana Pérez",
        "ANA PEREZ",
        "Bruno Vidal",
        "Carla Sosa",
        "Damián Lago",
        "Elena Ortiz",
        "Fabio Costa",
        "Gloria Luna",
        "Hugo Rivas",
        "Irene Sol",
        "Julián Mora",
        "Julia Mora",
    ]
    clients = [
        {"cliente_id": n, "nombre": name, "segmento": ("Hogar", "Empresas")[(n - 1) % 2]}
        for n, name in enumerate(aliases, 1)
    ]
    (directory / "clientes.json").write_text(
        json.dumps(clients, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with (directory / "incidencias.jsonl").open("w", encoding="utf-8") as stream:
        for n, issue in enumerate(("Faltante", "Formato", "Duplicado"), 1):
            stream.write(json.dumps({"id": n, "tipo": issue, "detalle": {"origen": "demo"}}) + "\n")
    before = [dict(row) for row in sales[:-1]]
    after = [dict(row) for row in before if row["venta_id"] != 19]
    after[0]["importe"] = 205.0
    after.append(dict(before[1], venta_id=65, importe=65.0))
    pl.DataFrame(before).write_parquet(directory / "ventas_referencia.parquet")
    pl.DataFrame(after).write_parquet(directory / "ventas_actual.parquet")
    book = Workbook()
    sheet = book.active
    sheet.title = "Ventas"
    sheet.append(FIELDS)
    for row in sales:
        sheet.append([row[field] for field in FIELDS])
    wide = book.create_sheet("Presupuesto")
    wide.append(("region", "abril", "mayo", "junio"))
    for index, region in enumerate(("Norte", "Centro", "Sur"), 1):
        wide.append((region, 1000 * index, 1200 * index, 1400 * index))
    book.save(directory / "operaciones.xlsx")
    book.close()
    for changed, name in ((False, "monitoreo_base.sqlite"), (True, "monitoreo_cambio.sqlite")):
        path = directory / name
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DROP TABLE IF EXISTS ventas_monitor")
            db.execute(
                "CREATE TABLE ventas_monitor (id INTEGER PRIMARY KEY, importe REAL, region TEXT"
                + (", canal TEXT)" if changed else ")")
            )
            for n in range(1, 17 if changed else 11):
                data = (
                    n,
                    50.0 + n * 0.5 + (100 if changed else 0),
                    "Norte" if not changed else "Sur",
                )
                if changed:
                    db.execute("INSERT INTO ventas_monitor VALUES (?, ?, ?, ?)", (*data, "Web"))
                else:
                    db.execute("INSERT INTO ventas_monitor VALUES (?, ?, ?)", data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "datasets")
    write_demo(parser.parse_args().output)
