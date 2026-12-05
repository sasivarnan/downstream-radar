from __future__ import annotations

import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml

JsonObject = dict[str, Any]
INVALID_POINTER_ESCAPE = re.compile(r"~(?![01])")
ARRAY_INDEX = re.compile(r"0|[1-9][0-9]*")


class InputError(ValueError):
    pass


def fingerprint(value: object) -> str:
    serialized = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def object_value(value: object, source: str) -> JsonObject:
    if not isinstance(value, dict):
        raise InputError(f"{source}: expected an object")
    return value


def array_value(value: object, source: str) -> list[Any]:
    if not isinstance(value, list):
        raise InputError(f"{source}: expected an array")
    return value


def string_value(value: object, source: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{source}: expected a nonempty string")
    return value


def check_version(document: JsonObject, source: str) -> None:
    if type(document.get("version")) is not int or document["version"] != 1:
        raise InputError(f"{source}.version: expected 1")


def pointer_escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def pointer_tokens(pointer: str) -> tuple[str, ...]:
    if not pointer:
        return ()
    if not pointer.startswith("/") or INVALID_POINTER_ESCAPE.search(pointer):
        raise InputError(f"invalid JSON Pointer {pointer!r}")
    return tuple(token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/"))


def pointer_value(document: Any, pointer: str) -> Any:
    for token in pointer_tokens(pointer):
        if isinstance(document, list) and ARRAY_INDEX.fullmatch(token):
            document = document[int(token)]
        elif isinstance(document, dict):
            document = document[token]
        else:
            raise KeyError(token)
    return document


def unique_keys(pairs: list[tuple[str, Any]]) -> JsonObject:
    document: JsonObject = {}
    for key, value in pairs:
        if key in document:
            raise InputError(f"duplicate object key {key!r}")
        document[key] = value
    return document


def reject_constant(value: str) -> None:
    raise InputError(f"invalid JSON constant {value}")


def parse_json(source: str) -> Any:
    return json.loads(source, object_pairs_hook=unique_keys, parse_constant=reject_constant)


def write_json(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        pending = Path(directory) / path.name
        pending.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        pending.replace(path)


class OpenApiLoader(yaml.SafeLoader):
    yaml_implicit_resolvers = {
        key: [
            (tag, pattern)
            for tag, pattern in values
            if tag not in {"tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:bool"}
        ]
        for key, values in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


OpenApiLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$", re.I), list("tTfF")
)


def yaml_mapping(loader: OpenApiLoader, node: yaml.MappingNode) -> JsonObject:
    pairs = loader.construct_pairs(node, deep=True)
    if any(not isinstance(key, str) for key, _ in pairs):
        raise InputError("YAML mapping keys must be strings; quote numeric response codes")
    return unique_keys(pairs)


OpenApiLoader.add_constructor("tag:yaml.org,2002:map", yaml_mapping)


class Bundle:
    def __init__(self, directory: str | Path):
        try:
            self.root = Path(directory).resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise InputError(f"{directory}: {error}") from error
        if not self.root.is_dir():
            raise InputError(f"{directory}: expected a bundle directory")
        self._documents: dict[Path, Any] = {}
        self.manifest = object_value(self.read("radar.json"), "radar.json")
        check_version(self.manifest, "radar.json")

    def read(self, name: str) -> Any:
        relative = Path(string_value(name, "bundle file path"))
        try:
            path = (self.root / relative).resolve()
            if relative.is_absolute() or not path.is_relative_to(self.root):
                raise InputError("file must be inside the bundle")
            if path not in self._documents:
                self._documents[path] = self._load(path)
            return self._documents[path]
        except (OSError, ValueError, RuntimeError, yaml.YAMLError) as error:
            raise InputError(f"{name}: {error}") from error

    @staticmethod
    def _load(path: Path) -> Any:
        if path.suffix.lower() == ".jsonl":
            with path.open(encoding="utf-8") as stream:
                records = []
                for line_number, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    try:
                        records.append(parse_json(line))
                    except ValueError as error:
                        raise InputError(f"line {line_number}: {error}") from error
                return records

        source = path.read_text(encoding="utf-8")
        if path.suffix.lower() in {".yaml", ".yml"}:
            loader = OpenApiLoader(source)
            try:
                return loader.get_single_data()
            finally:
                loader.dispose()
        return parse_json(source)
