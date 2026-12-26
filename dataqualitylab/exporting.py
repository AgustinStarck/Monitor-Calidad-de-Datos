"""Local export of complete or filtered snapshots."""

import csv
import json
import os
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from .filters import Filter, filter_select
from .quality import connection
from .repository import Catalog

EXCEL_ROWS = 1_048_576
EXCEL_COLUMNS = 16_384


def _flat(value):
    if isinstance(value, (list, dict, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return value


def _csv_value(value):
    value = _flat(value)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    if isinstance(value, str) and value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def _excel_value(sheet, value):
    value = _flat(value)
    if isinstance(value, Decimal) or (type(value) is int and abs(value) >= 10**15):
        value = str(value)
    if isinstance(value, float) and not isfinite(value):
        value = str(value)
    if isinstance(value, (datetime, time)) and value.utcoffset() is not None:
        value = value.isoformat()
    if isinstance(value, timedelta):
        value = str(value)
    if isinstance(value, str):
        if len(value) > 32_767 or ILLEGAL_CHARACTERS_RE.search(value):
            raise ValueError("Una celda excede el límite de texto de Excel o contiene controles.")
        cell = WriteOnlyCell(sheet, value=value)
        cell.data_type = "s"
        return cell
    if value is None or isinstance(value, (int, float, date, time)):
        return value
    return _excel_value(sheet, str(value))


def _batches(cursor):
    while rows := cursor.fetchmany(4096):
        yield from rows


def export_anomalies(catalog, destination, dataset_id, report):
    target = checked_destination(catalog, destination)
    if target.suffix.lower() != ".csv":
        raise ValueError("Elegí un destino con extensión .csv.")
    with TemporaryDirectory(dir=target.parent) as directory:
        pending = Path(directory) / target.name
        with pending.open("w", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output)
            model_score = report.method == "Isolation Forest"
            writer.writerow(
                [
                    "Dataset",
                    "Método",
                    "Fila",
                    *(f"Valor: {name}" for name in report.columns),
                    *(["Puntaje"] if model_score else []),
                ]
            )
            for row, values, score in zip(
                report.flagged_rows, report.flagged_values, report.flagged_scores, strict=True
            ):
                writer.writerow(
                    [
                        dataset_id,
                        report.method,
                        int(row),
                        *map(float, values),
                        *([float(score)] if model_score else []),
                    ]
                )
        os.replace(pending, target)
    return report.flagged


def checked_destination(catalog, destination, *sources):
    target = destination.absolute()
    resolved = target.resolve()
    if resolved.is_relative_to(catalog.root.resolve()) or any(
        original.resolve() == resolved for original in (*catalog.protected_sources(), *sources)
    ):
        raise ValueError("Elige un destino distinto de los archivos de origen y del catálogo.")
    return target


def export_dataset(
    catalog: Catalog, dataset_id: str, destination: Path, spec: Filter | None = None
) -> int:
    return export_snapshot(catalog, catalog.parquet(dataset_id), destination, spec)


def export_snapshot(
    catalog: Catalog,
    path: Path,
    destination: Path,
    spec: Filter | None = None,
    *,
    source: Path | None = None,
) -> int:
    target = checked_destination(catalog, destination, path, *([source] if source else []))
    extension = target.suffix.lower()
    if extension not in {".csv", ".xlsx", ".parquet"}:
        raise ValueError("Selecciona CSV, Excel (.xlsx) o Parquet.")
    with TemporaryDirectory(dir=target.parent) as directory, connection() as db:
        pending = Path(directory) / target.name
        query = filter_select(db, path, spec) if spec else "SELECT * FROM read_parquet(?)"
        parameter = [str(path)]
        if extension == ".parquet":
            count = db.execute(f"SELECT count(*) FROM ({query})", parameter).fetchone()[0]
            db.sql(query, params=parameter).write_parquet(str(pending))
        elif extension == ".csv":
            cursor = db.execute(query, parameter)
            with pending.open("w", encoding="utf-8-sig", newline="") as output:
                writer = csv.writer(output)
                writer.writerow([_csv_value(column[0]) for column in cursor.description])
                count = 0
                for count, row in enumerate(_batches(cursor), start=1):
                    writer.writerow(map(_csv_value, row))
        else:
            count = db.execute(f"SELECT count(*) FROM ({query})", parameter).fetchone()[0]
            if count >= EXCEL_ROWS:
                raise ValueError("El resultado supera el máximo de filas de una hoja de Excel.")
            cursor = db.execute(query, parameter)
            if len(cursor.description) > EXCEL_COLUMNS:
                raise ValueError("El resultado supera el máximo de columnas de Excel.")
            book = Workbook(write_only=True)
            sheet = book.create_sheet("Datos")
            sheet.append([_excel_value(sheet, column[0]) for column in cursor.description])
            try:
                for row in _batches(cursor):
                    sheet.append([_excel_value(sheet, value) for value in row])
            finally:
                # Finaliza el stream incluso si se rechaza una fila.
                book.save(pending)
            book.close()
        os.replace(pending, target)
    return count
