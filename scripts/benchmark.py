import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from dataqualitylab.engine import ImportOptions, import_dataset, query_page
from dataqualitylab.repository import Catalog


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=1_000_000)
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows debe ser positivo")

    with TemporaryDirectory() as temp:
        root = Path(temp)
        source = root / "benchmark.csv"
        with source.open("w", encoding="utf-8") as file:
            file.write("id,segmento,importe\n")
            file.writelines(f"{i},G{i % 50},{i % 1000}.50\n" for i in range(args.rows))
        catalog = Catalog(root / "library")
        project = catalog.save_project("Benchmark", "")
        start = perf_counter()
        dataset = import_dataset(catalog, project, source, ImportOptions(preserve_text=False))
        imported = perf_counter()
        path = catalog.parquet(dataset)
        page = query_page(path, 0, 250)
        page_done = perf_counter()
        print(
            f"{args.rows:,} filas | importación {imported - start:.3f} s | "
            f"primera página ({len(page)} filas) {page_done - imported:.3f} s | "
            f"Parquet {path.stat().st_size:,} bytes"
        )


if __name__ == "__main__":
    main()
