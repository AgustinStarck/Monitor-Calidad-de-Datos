"""Build and stage the Windows x64 application, portable ZIP, and Inno installer."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from collections import deque
from html import escape
from importlib import metadata
from pathlib import Path

import markdown
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
BUNDLE = DIST / "DataQualityLab"
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
VERSION = PROJECT["version"]
RELEASE = f"DataQualityLab-{VERSION}-Windows-x64"
PYTHON = Path(sys.executable)


def invoke(*args, env=None):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True, env=env)


def freeze():
    from os import environ

    invoke(
        PYTHON,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--log-level=WARN",
        "--distpath",
        DIST,
        "--workpath",
        ROOT / "build" / "pyinstaller",
        ROOT / "packaging" / "windows" / "DataQualityLab.spec",
        env={**environ, "PYINSTALLER_CONFIG_DIR": str(ROOT / "build" / "pyinstaller-cache")},
    )


def dependencies():
    """Resolve the installed runtime dependency closure and its requested extras."""
    pending = deque(map(Requirement, [*PROJECT["dependencies"], "pyinstaller"]))
    found = {}
    seen = set()
    while pending:
        req = pending.popleft()
        name = canonicalize_name(req.name)
        for extra in {"", *req.extras}:
            if (name, extra) in seen:
                continue
            seen.add((name, extra))
            dist = metadata.distribution(name)
            found[name] = dist
            for child in map(Requirement, dist.requires or []):
                if child.marker is None or child.marker.evaluate({"extra": extra}):
                    pending.append(child)
    return found


def notices():
    directory = BUNDLE / "licencias"
    directory.mkdir(exist_ok=True)
    inventory = []
    for name, dist in sorted(dependencies().items()):
        selected = []
        matches = [
            entry
            for entry in dist.files or []
            if re.match(r"^(licen[cs]e|copying|notice)([._-]|$)", entry.name, flags=re.IGNORECASE)
            and not any(part.lower() in {"tests", "test"} for part in entry.parts)
        ]
        if matches:
            target = directory / name
            target.mkdir(exist_ok=True)
            for index, entry in enumerate(matches, 1):
                source = dist.locate_file(entry)
                if source.is_file():
                    saved = f"{index:02d}-{entry.name}"
                    shutil.copy2(source, target / saved)
                    selected.append(saved)
        license_name = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        inventory.append(
            {
                "distribution": dist.metadata["Name"],
                "version": dist.version,
                "license": license_name.splitlines()[0] if license_name.splitlines() else "",
                "home": dist.metadata.get("Home-page"),
                "files": selected,
            }
        )
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if python_license.is_file():
        shutil.copy2(python_license, directory / "Python-LICENSE.txt")
    (directory / "inventario.json").write_text(
        json.dumps(inventory, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def manuals():
    target = BUNDLE / "manuales"
    target.mkdir(exist_ok=True)
    pages = {
        ROOT / "README.md": "index",
        ROOT / "CHANGELOG.md": "CHANGELOG",
        **{path: path.stem for path in (ROOT / "docs").glob("*.md")},
        ROOT / "examples" / "README.md": "EJEMPLOS",
    }
    nav = (
        '<nav><a href="index.html">Inicio</a><a href="MANUAL_USUARIO.html">Manual de usuario</a>'
        '<a href="MANUAL_TECNICO.html">Manual técnico</a><a href="EJEMPLOS.html">Ejemplos</a>'
        '<a href="CHANGELOG.html">Cambios</a></nav>'
    )
    css = (
        "body{margin:0;background:#f1f3f6;color:#202937;font:16px/1.62 'Segoe UI',sans-serif}"
        "nav,main{max-width:960px;margin:auto;padding:18px}nav{display:flex;gap:1rem;flex-wrap:wrap}"
        "main{background:white;border-radius:6px;margin-bottom:2rem;overflow-wrap:anywhere}"
        "h1,h2,h3{line-height:1.25}a{color:#2853a3}pre{background:#eef1f5;padding:1rem;overflow:auto}"
        "table{border-collapse:collapse;display:block;overflow:auto}"
        "td,th{border:1px solid #cbd3df;padding:.45em;text-align:left}"
    )
    for source, name in pages.items():
        raw = source.read_text(encoding="utf-8")
        title = next((line[2:] for line in raw.splitlines() if line.startswith("# ")), name)

        def fix(match, source=source):
            target_path, fragment = match.groups()
            linked = (source.parent / target_path).resolve()
            if linked in pages:
                return f"]({pages[linked]}.html{fragment or ''})"
            if target_path:
                portable = (
                    linked.relative_to(ROOT).as_posix() if linked.is_relative_to(ROOT) else None
                )
                if portable and linked.is_file() and portable.startswith("examples/"):
                    return f"](../{portable}{fragment or ''})"
            return match.group(0)

        raw = re.sub(r"\]\((?![a-z]+:|#)([^)#]+)(#[^)]+)?\)", fix, raw)
        markup = markdown.markdown(raw, extensions=["fenced_code", "tables", "toc"])
        (target / f"{name}.html").write_text(
            '<!doctype html><html lang="es"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{escape(title)} · Data Quality Lab</title><style>{css}</style></head>"
            f"<body>{nav}<main>{markup}</main></body></html>",
            encoding="utf-8",
        )


def stage():
    for binary in ("DataQualityLab.exe", "DataQualityLabCLI.exe"):
        if not (BUNDLE / binary).is_file():
            raise FileNotFoundError(BUNDLE / binary)
    shutil.copytree(
        ROOT / "examples",
        BUNDLE / "examples",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copytree(ROOT / "docs", BUNDLE / "docs", dirs_exist_ok=True)
    shutil.copy2(ROOT / "README.md", BUNDLE / "README.md")
    shutil.copy2(ROOT / "CHANGELOG.md", BUNDLE / "CHANGELOG.md")
    manuals()
    notices()


def package(iscc):
    compiler_license = iscc.parent / "license.txt"
    if compiler_license.is_file():
        shutil.copy2(compiler_license, BUNDLE / "licencias" / "Inno-Setup.txt")
    invoke(
        iscc,
        f"/DBundleDir={BUNDLE}",
        f"/DReleaseDir={DIST}",
        ROOT / "packaging" / "windows" / "installer.iss",
    )
    portable = Path(
        shutil.make_archive(
            str(DIST / f"{RELEASE}-Portable"), "zip", root_dir=DIST, base_dir=BUNDLE.name
        )
    )
    setup = DIST / f"{RELEASE}-Setup.exe"
    digest = []
    for artifact in (setup, portable):
        with artifact.open("rb") as stream:
            digest.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {artifact.name}")
    (DIST / "SHA256SUMS.txt").write_text("\n".join(digest) + "\n", encoding="ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iscc", type=Path, help="Ruta a ISCC.exe, para generar instalador y ZIP")
    parser.add_argument(
        "--reuse-bundle", action="store_true", help="Usar los ejecutables ya congelados"
    )
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize < 2**32:
        parser.error("El build se ejecuta en Windows con Python de 64 bits.")
    if not args.reuse_bundle:
        freeze()
    stage()
    if args.iscc:
        package(args.iscc.resolve(strict=True))


if __name__ == "__main__":
    main()
