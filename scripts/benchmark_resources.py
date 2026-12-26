"""Compare 0.7 and current readers in separate processes with elapsed time and peak RSS."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import duckdb
import polars as pl
from openpyxl import Workbook, load_workbook

from dataqualitylab.engine import ImportOptions, excel_frame, query_page, write_parquet


def peak_mib():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("faults", wintypes.DWORD),
                ("peak", ctypes.c_size_t),
                ("working", ctypes.c_size_t),
                ("peak_paged", ctypes.c_size_t),
                ("paged", ctypes.c_size_t),
                ("peak_nonpaged", ctypes.c_size_t),
                ("nonpaged", ctypes.c_size_t),
                ("pagefile", ctypes.c_size_t),
                ("peak_pagefile", ctypes.c_size_t),
            ]

        values = Counters()
        values.cb = ctypes.sizeof(values)
        process = ctypes.windll.kernel32.GetCurrentProcess
        process.restype = wintypes.HANDLE
        usage = ctypes.windll.psapi.GetProcessMemoryInfo
        usage.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        usage.restype = wintypes.BOOL
        if not usage(process(), ctypes.byref(values), values.cb):
            raise ctypes.WinError()
        return values.peak / 1024**2
    import resource

    units = 1024**2 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / units


def worker(mode, path, position):
    start = perf_counter()
    if mode == "page-before":
        with duckdb.connect(config={"threads": 2}) as db:
            rows = db.execute(
                "SELECT * FROM read_parquet(?) LIMIT 250 OFFSET ?",
                [str(path), position],
            ).fetchall()
    elif mode == "page-after":
        rows = query_page(path, position, 250)
    elif mode == "excel-before":
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            excel_frame(book.worksheets[0].values).write_parquet(path.with_suffix(".parquet"))
        finally:
            book.close()
        rows = []
    else:
        write_parquet(path, path.with_suffix(".parquet"), ImportOptions())
        rows = []
    elapsed = perf_counter() - start
    print(
        json.dumps(
            {
                "seconds": elapsed,
                "peak_mib": peak_mib(),
                "rows": len(rows),
                "first": rows[0][0] if rows else None,
            }
        )
    )


def make_parquet(path, n):
    base = pl.LazyFrame({"id": pl.int_range(n, eager=True)})
    base.with_columns(
        *[(pl.col("id") * (i + 2)).alias(f"m{i}") for i in range(6)],
        (pl.col("id") % 13).cast(pl.String).alias("segmento"),
    ).sink_parquet(path, row_group_size=32_768)


def make_excel(path, n):
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Datos")
    sheet.append(["id", *(f"m{i}" for i in range(8)), "segmento"])
    for row in range(n):
        sheet.append([row, *(row * (i + 2) for i in range(8)), f"segmento {row % 17}"])
    workbook.save(path)


def measure(mode, source, offset, repeats):
    samples = []
    for _ in range(repeats):
        process = subprocess.run(
            [
                sys.executable,
                __file__,
                "--worker",
                mode,
                "--source",
                str(source),
                "--offset",
                str(offset),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        samples.append(json.loads(process.stdout))
    return {
        key: round(median(item[key] for item in samples), 4) for key in ("seconds", "peak_mib")
    }, samples[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=2_000_000)
    parser.add_argument("--excel-rows", type=int, default=60_000)
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument(
        "--worker", choices=["page-before", "page-after", "excel-before", "excel-after"]
    )
    parser.add_argument("--source", type=Path)
    parser.add_argument("--offset", type=int, default=0)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.source, args.offset)
        return
    if args.rows < 250 or args.excel_rows < 15_000 or args.repeat < 1:
        parser.error("Usá al menos 250 filas para Parquet, 15000 para Excel y 1 repetición.")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        parquet, excel = root / "large.parquet", root / "large.xlsx"
        make_parquet(parquet, args.rows)
        make_excel(excel, args.excel_rows)
        result = {}
        for mode in ("page-before", "page-after", "excel-before", "excel-after"):
            is_page = mode.startswith("page")
            offset = args.rows - 250 if is_page else 0
            stats, example = measure(mode, parquet if is_page else excel, offset, args.repeat)
            if is_page and (example["rows"], example["first"]) != (250, offset):
                raise ValueError("La página medida presentó resultados distintos.")
            result[mode] = stats
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
