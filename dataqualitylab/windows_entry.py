"""Windows graphical and console entry points for the frozen distribution."""

import argparse
import sys
from pathlib import Path


def bundle_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    console = Path(sys.executable).stem.casefold() == "dataqualitylabcli"
    if args[:1] == ["--verify-launch"]:
        from dataqualitylab.release_check import verify_launch

        parser = argparse.ArgumentParser()
        parser.add_argument("report", type=Path)
        return verify_launch(parser.parse_args(args[1:]).report, bundle_root())
    if console or args[:1] in (["--self-test"], ["--version"], ["automation"], ["monitoring"]):
        from dataqualitylab import __version__

        if args[:1] == ["automation"]:
            from dataqualitylab.automation import main as automation

            return automation(args[1:])
        if args[:1] == ["monitoring"]:
            from dataqualitylab.monitoring import main as monitoring

            return monitoring(args[1:])
        parser = argparse.ArgumentParser(description="Data Quality Lab · Ejecutable de consola")
        parser.add_argument(
            "--version", action="version", version=f"Data Quality Lab {__version__}"
        )
        parser.add_argument(
            "--self-test", action="store_true", help="Verifica las dependencias empaquetadas"
        )
        options = parser.parse_args(args)
        if options.self_test:
            from dataqualitylab.release_check import smoke

            return smoke(bundle_root())
        parser.print_help()
        print("Subcomandos: automation y monitoring (aceptan --help).")
        return 0
    import multiprocessing

    from dataqualitylab.main import main as gui

    multiprocessing.freeze_support()
    return gui()


if __name__ == "__main__":
    raise SystemExit(main())
