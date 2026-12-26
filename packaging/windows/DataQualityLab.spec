# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs, copy_metadata

root = Path(SPECPATH).resolve().parents[1]
analysis = Analysis(
    [str(root / "dataqualitylab" / "windows_entry.py")],
    pathex=[str(root)],
    binaries=collect_dynamic_libs("psycopg_binary"),
    datas=copy_metadata("dataqualitylab"),
    hiddenimports=[
        "matplotlib.backends.backend_qtagg",
        "psycopg_binary.pq",
        "psycopg_binary._psycopg",
        "sqlglot.dialects.postgres",
        "sklearn.utils._cython_blas",
    ],
    module_collection_mode={"dataqualitylab.engine": "pyz+py"},
    hooksconfig={"matplotlib": {"backends": ["QtAgg"]}},
    excludes=["tkinter", "PyQt5", "PyQt6", "IPython", "pytest", "pytestqt"],
    noarchive=False,
)
archive = PYZ(analysis.pure)
version = str(root / "packaging" / "windows" / "version.txt")
gui = EXE(archive, analysis.scripts, [], name="DataQualityLab", exclude_binaries=True,
          debug=False, strip=False, upx=False, console=False, version=version)
cli = EXE(archive, analysis.scripts, [], name="DataQualityLabCLI", exclude_binaries=True,
          debug=False, strip=False, upx=False, console=True, version=version)
distribution = COLLECT(gui, cli, analysis.binaries, analysis.datas,
                       strip=False, upx=False, name="DataQualityLab")
