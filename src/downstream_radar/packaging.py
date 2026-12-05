from __future__ import annotations

import gzip
import io
import json
import tarfile
import tempfile
import zipfile
from importlib.metadata import distribution
from importlib.resources import files
from pathlib import Path

from . import __version__

ENTRY_POINT = "from downstream_radar.extension import main\nraise SystemExit(main())\n"
LICENSE_NAMES = ("LICENSE", "NOTICE")


def license_bytes(name: str) -> bytes:
    checkout = Path(__file__).resolve().parents[2]
    source = checkout / name
    if (checkout / "pyproject.toml").is_file() and source.is_file():
        return source.read_bytes()
    package = distribution("downstream-radar")
    for entry in package.files or ():
        if entry.name == name:
            source = Path(str(package.locate_file(entry)))
            if source.is_file():
                return source.read_bytes()
    raise OSError(f"installed distribution is missing {name}")


def build_extension(destination: Path, archive_path: Path | None = None) -> None:
    resource = files("downstream_radar")
    manifest = json.loads(resource.joinpath("extension.json").read_text(encoding="utf-8"))
    manifest["version"] = __version__
    executable_name = manifest["executable"]
    destination.mkdir(parents=True, exist_ok=True)
    if archive_path and archive_path.resolve() in {
        (destination / name).resolve() for name in [executable_name, "extension.json"]
    }:
        raise ValueError("archive path must differ from the extension files")

    python_sources = {
        entry.name: entry.read_bytes()
        for entry in resource.iterdir()
        if entry.name.endswith(".py") and entry.is_file()
    }
    query_sources = {
        f"queries/{entry.name}": entry.read_bytes()
        for entry in resource.joinpath("queries").iterdir()
        if entry.name.endswith(".cypher") and entry.is_file()
    }
    with tempfile.TemporaryDirectory(dir=destination) as directory:
        staging = Path(directory)
        manifest_file = staging / "extension.json"
        manifest_file.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        executable = staging / executable_name
        build_executable(executable, python_sources | query_sources)
        package_files = {
            "extension.json": (manifest_file, 0o644),
            executable_name: (executable, 0o755),
        }
        if archive_path:
            build_archive(archive_path, package_files)
        for name, (path, mode) in package_files.items():
            path.chmod(mode)
            path.replace(destination / name)


def build_executable(path: Path, sources: dict[str, bytes]) -> None:
    with path.open("wb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(stream, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            entries = {
                "__main__.py": ENTRY_POINT.encode(),
                **{f"downstream_radar/{name}": content for name, content in sources.items()},
                **{name: license_bytes(name) for name in LICENSE_NAMES},
            }
            for name, content in sorted(entries.items()):
                archive.writestr(zipfile.ZipInfo(name), content, compress_type=zipfile.ZIP_DEFLATED)


def build_archive(destination: Path, sources: dict[str, tuple[Path, int]]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        temporary = Path(directory) / "extension.tar.gz"
        with (
            temporary.open("wb") as stream,
            gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as compressed,
        ):
            with tarfile.open(fileobj=compressed, mode="w") as archive:
                for name, (path, mode) in sources.items():
                    data = path.read_bytes()
                    entry = tarfile.TarInfo(name)
                    entry.mode = mode
                    entry.size = len(data)
                    archive.addfile(entry, io.BytesIO(data))
        temporary.replace(destination)
