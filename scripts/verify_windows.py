"""Smoke-test the Windows distribution, including per-user install and uninstall."""

import argparse
import json
import os
import subprocess
import sys
import winreg
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent
APP_ID = r"{8DBAE1C7-57A9-43F3-A2F7-8B41C5D14E0E}_is1"
REGISTRY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + APP_ID


def registered_install():
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, REGISTRY, 0, winreg.KEY_READ | view):
                    return True
            except FileNotFoundError:
                continue
    return False


def environment():
    env = os.environ.copy()
    for key in (
        *[name for name in env if name.upper().startswith(("PYTHON", "QT_", "MPL"))],
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
    ):
        env.pop(key, None)
    windows = Path(os.environ["SystemRoot"])
    env["PATH"] = os.pathsep.join([str(windows / "System32"), str(windows)])
    return env


def run(*arguments, cwd, timeout=240):
    result = subprocess.run(
        list(map(str, arguments)),
        cwd=cwd,
        env=environment(),
        capture_output=True,
        timeout=timeout,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise RuntimeError(
            f"{Path(arguments[0]).name} terminó con código {result.returncode}.\n"
            f"{result.stdout}\n{result.stderr}"
        )
    return result.stdout.strip()


def check_bundle(bundle, workspace):
    result = json.loads(run(bundle / "DataQualityLabCLI.exe", "--self-test", cwd=workspace))
    if result["status"] != "ok":
        raise RuntimeError(f"Autodiagnóstico inesperado: {result}")
    status_file = workspace / "gui.json"
    run(bundle / "DataQualityLab.exe", "--verify-launch", status_file, cwd=workspace)
    gui = json.loads(status_file.read_text(encoding="utf-8"))
    if gui["status"] != "ok" or gui["platform"] != "windows" or gui["rows"] != 12:
        raise RuntimeError(f"Arranque gráfico inesperado: {gui}")
    for file in (
        "manuales/MANUAL_TECNICO.html",
        "examples/datasets/ventas.csv",
        "licencias/inventario.json",
    ):
        if not (bundle / file).is_file():
            raise FileNotFoundError(bundle / file)
    if "Data Quality Lab" not in run(bundle / "DataQualityLabCLI.exe", "--version", cwd=workspace):
        raise RuntimeError("El ejecutable de consola no informa la versión.")
    return {"cli": result, "gui": gui}


def verify_installer(installer, workspace):
    if registered_install():
        raise RuntimeError(
            "Ya existe una instalación con este ID. Usá un perfil de Windows de prueba."
        )
    location = workspace / "installed"
    uninstaller = location / "unins000.exe"
    log = workspace / "install.log"
    try:
        run(
            installer,
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/NOICONS",
            "/TASKS=",
            "/LANG=spanish",
            f"/DIR={location}",
            f"/LOG={log}",
            cwd=workspace,
        )
        if not uninstaller.is_file() or not registered_install():
            raise RuntimeError("No se encontró el desinstalador registrado.")
        installed = check_bundle(location, workspace)
        protected = location / "archivo-de-usuario.txt"
        protected.write_text("prueba de archivo creado después de la instalación", encoding="utf-8")
    finally:
        if uninstaller.is_file():
            run(uninstaller, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", cwd=workspace)
    if (
        registered_install()
        or (location / "DataQualityLab.exe").exists()
        or not protected.is_file()
    ):
        raise RuntimeError("La desinstalación no dejó el estado esperado.")
    return installed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist" / "DataQualityLab")
    parser.add_argument("--archive", type=Path, help="Verificar una copia extraída del ZIP portable")
    parser.add_argument("--installer", type=Path)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("La validación se ejecuta en Windows.")
    parent = ROOT / "build"
    parent.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="verify-windows-", dir=parent) as temporary:
        workspace = Path(temporary)
        bundle = args.bundle
        if args.archive:
            portable = workspace / "portable"
            with ZipFile(args.archive) as archive:
                archive.extractall(portable)
            bundle = portable / "DataQualityLab"
        results = {"portable": check_bundle(bundle.resolve(strict=True), workspace)}
        if args.installer:
            results["installed"] = verify_installer(args.installer.resolve(strict=True), workspace)
            results["uninstall"] = "ok"
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
