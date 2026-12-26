"""Import local files into immutable Parquet snapshots and query row pages."""

import codecs
import csv
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import duckdb
import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq
import xlrd
from openpyxl import load_workbook

from .repository import Catalog

DELIMITED = {".csv", ".tsv", ".txt"}
EXCEL = {".xlsx", ".xls"}
SUPPORTED = DELIMITED | EXCEL | {".json", ".jsonl", ".ndjson", ".parquet"}


@dataclass(frozen=True)
class ImportOptions:
    delimiter: str = ","
    encoding: str = "utf-8-sig"
    header: bool = True
    preserve_text: bool = True
    sheet: str | None = None


def guess_delimited(path: Path) -> tuple[str, str]:
    with path.open("rb") as file:
        sample = file.read(65536)
    if sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    else:
        try:
            codecs.getincrementaldecoder("utf-8-sig")().decode(sample, final=False)
            encoding = "utf-8-sig"
        except UnicodeDecodeError:
            encoding = "cp1252"
    fallback = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        delimiter = (
            csv.Sniffer()
            .sniff(sample.decode(encoding, errors="replace"), delimiters=",;\t|")
            .delimiter
        )
    except csv.Error:
        delimiter = fallback
    return delimiter, encoding


def sheets(path: Path) -> list[str]:
    if path.suffix.lower() == ".xls":
        with xlrd.open_workbook(str(path), on_demand=True) as workbook:
            return workbook.sheet_names()
    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        return workbook.sheetnames
    finally:
        workbook.close()


def check_headers(headers: list[str]) -> None:
    if not headers or any(not header.strip() for header in headers):
        raise ValueError("El archivo necesita encabezados completos o importación sin encabezado.")
    if len({header.casefold() for header in headers}) != len(headers):
        raise ValueError("El archivo contiene encabezados duplicados.")


def _xls_rows(workbook, sheet):
    for index in range(sheet.nrows):
        values = []
        for cell in sheet.row(index):
            match cell.ctype:
                case xlrd.XL_CELL_EMPTY | xlrd.XL_CELL_BLANK:
                    value = None
                case xlrd.XL_CELL_DATE:
                    value = xlrd.xldate_as_datetime(cell.value, workbook.datemode)
                case xlrd.XL_CELL_BOOLEAN:
                    value = bool(cell.value)
                case xlrd.XL_CELL_ERROR:
                    value = xlrd.error_text_from_code.get(cell.value, "#ERROR!")
                case _:
                    value = cell.value
            values.append(value)
        yield values


def excel_frame(records) -> pl.DataFrame:
    first = next(records, ())
    headers = [str(value) if value is not None else "" for value in first]
    check_headers(headers)
    values = [[] for _ in headers]
    for row in records:
        for column, value in zip(values, row, strict=True):
            column.append(value)
    series = []
    for name, column in zip(headers, values, strict=True):
        kinds = {type(value) for value in column if value is not None}
        # Preserve the literal values of mixed Excel columns and large integers.
        # Polars can otherwise coerce the entire column to a lossy common type.
        numeric = kinds <= {int, float}
        large_integer = (
            numeric
            and len(kinds) > 1
            and any(type(value) is int and abs(value) > 2**53 for value in column)
        )
        if (len(kinds) > 1 and not numeric) or large_integer:
            column = [None if value is None else str(value) for value in column]
        series.append(pl.Series(name, column, strict=False))
    return pl.DataFrame(series)


def _stream_excel(sheet, output: Path, *, block_size: int = 4096) -> None:
    records = iter(sheet.values)
    header = next(records, ())
    headers = [str(value) if value is not None else "" for value in header]
    check_headers(headers)
    # Keep a representative of each cell type and the integer extremes. The
    # complete type pass avoids letting the first block decide the whole schema.
    kinds = [{} for _ in headers]
    integer_ranges = [None for _ in headers]
    for row in records:
        for index, (observed, value) in enumerate(zip(kinds, row, strict=True)):
            if value is not None:
                observed.setdefault(type(value), value)
            if type(value) is int:
                bounds = integer_ranges[index]
                integer_ranges[index] = (
                    (value, value)
                    if bounds is None
                    else (min(value, bounds[0]), max(value, bounds[1]))
                )
    schema = {}
    for name, observed, bounds in zip(headers, kinds, integer_ranges, strict=True):
        values = list(observed.values())
        if bounds is not None:
            values.extend(bounds)
        schema[name] = excel_frame(iter([(name,), *((value,) for value in values)])).schema[name]

    records = iter(sheet.values)
    next(records)
    arrow_schema = pl.DataFrame(schema=schema).to_arrow().schema
    with pq.ParquetWriter(output, arrow_schema, compression="zstd") as writer:
        block = [[] for _ in headers]
        count = 0

        def flush():
            columns = {
                name: pl.Series(
                    name,
                    [str(value) if value is not None else None for value in values]
                    if schema[name] == pl.String
                    else values,
                    dtype=schema[name],
                    strict=False,
                )
                for name, values in zip(headers, block, strict=True)
            }
            writer.write_table(pl.DataFrame(columns).to_arrow())
            for values in block:
                values.clear()

        for row in records:
            for target, value in zip(block, row, strict=True):
                target.append(value)
            count += 1
            if count == block_size:
                flush()
                count = 0
        if count:
            flush()


def write_parquet(source: Path, output: Path, options: ImportOptions) -> None:
    suffix = source.suffix.lower()
    if suffix in DELIMITED:
        if options.delimiter not in {",", ";", "\t", "|"}:
            raise ValueError("Delimitador no compatible.")
        with TemporaryDirectory(dir=output.parent) as work:
            input_path = source
            with source.open(encoding=options.encoding, newline="") as incoming:
                if options.header:
                    check_headers(next(csv.reader(incoming, delimiter=options.delimiter), []))
                    incoming.seek(0)
                if options.encoding != "utf-8-sig":
                    input_path = Path(work) / "input.csv"
                    with input_path.open("w", encoding="utf-8", newline="") as converted:
                        shutil.copyfileobj(incoming, converted)
            pl.scan_csv(
                input_path,
                separator=options.delimiter,
                has_header=options.header,
                infer_schema=not options.preserve_text,
                infer_schema_length=10000,
            ).sink_parquet(output)
    elif suffix == ".xls":
        with xlrd.open_workbook(str(source), on_demand=True) as workbook:
            sheet = (
                workbook.sheet_by_name(options.sheet)
                if options.sheet
                else workbook.sheet_by_index(0)
            )
            excel_frame(_xls_rows(workbook, sheet)).write_parquet(output)
    elif suffix == ".xlsx":
        workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
        try:
            sheet = workbook[options.sheet] if options.sheet else workbook.worksheets[0]
            rows, columns = sheet.max_row, sheet.max_column
            if rows is None or columns is None or rows * columns >= 150_000:
                _stream_excel(sheet, output)
            else:
                excel_frame(sheet.values).write_parquet(output)
        finally:
            workbook.close()
    elif suffix == ".json":
        pl.read_json(source, infer_schema_length=None).write_parquet(output)
    elif suffix in {".jsonl", ".ndjson"}:
        pl.scan_ndjson(source, infer_schema_length=None).sink_parquet(output)
    elif suffix == ".parquet":
        pl.scan_parquet(source).sink_parquet(output)
    else:
        raise ValueError("Formato de archivo no compatible.")


def query_page(path: Path, offset: int, limit: int) -> list[tuple]:
    if offset < 0 or not 1 <= limit <= 1000:
        raise ValueError("Página fuera del rango permitido.")
    try:
        with pq.ParquetFile(path) as file:
            types = file.schema_arrow.types
            if all(
                pa.types.is_integer(kind)
                or pa.types.is_boolean(kind)
                or pa.types.is_float32(kind)
                or pa.types.is_float64(kind)
                or pa.types.is_string(kind)
                or pa.types.is_large_string(kind)
                or pa.types.is_decimal(kind)
                or pa.types.is_null(kind)
                for kind in types
            ):
                return _row_group_page(file, offset, limit)
    except (pa.ArrowException, OSError):
        # Keep DuckDB's existing behavior and diagnostics for other encodings,
        # unsupported types and unreadable snapshots.
        pass
    with duckdb.connect(config={"threads": 2}) as db:
        return db.execute(
            "SELECT * FROM read_parquet(?) LIMIT ? OFFSET ?", [str(path), limit, offset]
        ).fetchall()


def _row_group_page(file, offset, limit):
    rows = []
    for group in range(file.num_row_groups):
        size = file.metadata.row_group(group).num_rows
        if offset >= size:
            offset -= size
            continue
        for batch in file.iter_batches(batch_size=4096, row_groups=[group], use_threads=False):
            if offset >= batch.num_rows:
                offset -= batch.num_rows
                continue
            page = batch.slice(offset, limit - len(rows))
            rows.extend(zip(*(column.to_pylist() for column in page.columns), strict=True))
            offset = 0
            if len(rows) == limit:
                return rows
    return rows


def import_dataset(catalog: Catalog, project_id: str, source: Path, options: ImportOptions) -> str:
    source = source.resolve(strict=True)
    before = source.stat()

    def write(pending: Path) -> None:
        write_parquet(source, pending, options)
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("El archivo cambió durante la importación. Intenta de nuevo.")

    return save_snapshot(catalog, project_id, source, before.st_size, asdict(options), write)


def save_snapshot(
    catalog: Catalog,
    project_id: str,
    source: Path,
    source_size: int,
    options: dict,
    write,
    *,
    name: str | None = None,
) -> str:
    dataset_id = uuid4().hex
    output = catalog.parquet(dataset_id)
    pending = output.with_suffix(".part")
    try:
        write(pending)
        schema = pl.read_parquet_schema(pending)
        check_headers(list(schema))
        with pq.ParquetFile(pending) as file:
            rows = file.metadata.num_rows
        pending.rename(output)
        catalog.add_dataset(
            dataset_id,
            project_id,
            source,
            source_size,
            options,
            rows,
            [(name, str(dtype)) for name, dtype in schema.items()],
            name=name,
        )
    except Exception:
        pending.unlink(missing_ok=True)
        output.unlink(missing_ok=True)
        raise
    return dataset_id


def derive_snapshot(
    catalog: Catalog, dataset: dict, operation: dict, affected: int, write, *, name: str
) -> str:
    return save_snapshot(
        catalog,
        dataset["project_id"],
        Path(dataset["source"]),
        dataset["source_size"],
        {"parent_dataset": dataset["id"], "operation": operation, "affected_rows": affected},
        write,
        name=name,
    )
