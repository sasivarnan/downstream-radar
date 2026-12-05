from __future__ import annotations

import shutil
from contextlib import closing
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import urlsplit

from .check import check_bundle
from .documents import Bundle, InputError, JsonObject


@dataclass(frozen=True)
class S3Location:
    bucket: str
    key: str

    @classmethod
    def parse(cls, uri: str) -> S3Location:
        parts = urlsplit(uri)
        if (
            parts.scheme != "s3"
            or not parts.netloc
            or any(char in parts.netloc for char in ":@%")
            or not parts.path[1:].endswith(".rl")
            or parts.query
            or parts.fragment
            or any(char.isspace() for char in uri)
        ):
            raise InputError("shared history must be an s3://bucket/key.rl URI")
        return cls(parts.netloc, parts.path[1:])

    @property
    def url(self) -> str:
        return f"s3://{self.bucket}/{self.key}"


class S3History:
    def __init__(self, location: S3Location) -> None:
        self.location = location
        try:
            boto3 = import_module("boto3")
            config = import_module("botocore.config")
            exceptions = import_module("botocore.exceptions")
        except ModuleNotFoundError as error:
            raise InputError("install downstream-radar[s3] to use shared history") from error
        self.client_error = exceptions.ClientError
        self.transport_error = exceptions.BotoCoreError
        try:
            self.client = boto3.client(
                "s3",
                config=config.Config(
                    connect_timeout=5, read_timeout=60, retries={"total_max_attempts": 3}
                ),
            )
        except (self.client_error, self.transport_error) as error:
            raise InputError(f"could not configure S3 for {location.url}: {error}") from error

    def restore(self, database: Path, *, initialize: bool) -> str | None:
        location = self.location
        try:
            response = self.client.get_object(
                Bucket=location.bucket, Key=location.key, ChecksumMode="ENABLED"
            )
            with closing(response["Body"]) as source, database.open("xb") as destination:
                shutil.copyfileobj(source, destination)
        except self.client_error as error:
            if initialize and self.error_code(error) in ("NoSuchKey", "404"):
                return None
            raise InputError(f"could not restore {location.url}: {error}") from error
        except self.transport_error as error:
            raise InputError(f"could not restore {location.url}: {error}") from error
        etag = response.get("ETag")
        if not isinstance(etag, str) or not etag or database.stat().st_size == 0:
            raise InputError(f"shared history at {location.url} has no ETag or is empty")
        return etag

    def publish(self, database: Path, previous_etag: str | None) -> None:
        location = self.location
        condition = {"IfMatch": previous_etag} if previous_etag else {"IfNoneMatch": "*"}
        try:
            with database.open("rb") as source:
                self.client.put_object(
                    Bucket=location.bucket,
                    Key=location.key,
                    Body=source,
                    ChecksumAlgorithm="SHA256",
                    **condition,
                )
        except self.client_error as error:
            if self.error_code(error) in (
                "PreconditionFailed",
                "ConditionalRequestConflict",
                "412",
                "409",
            ):
                raise InputError(
                    f"shared history at {location.url} changed during the check; rerun the check"
                ) from error
            raise InputError(f"could not publish {location.url}: {error}") from error
        except self.transport_error as error:
            raise InputError(f"could not publish {location.url}: {error}") from error

    @staticmethod
    def error_code(error: Any) -> str:
        return str(error.response.get("Error", {}).get("Code", ""))


def check_shared_history(
    bundle: Path,
    database: Path,
    report: Path,
    uri: str,
    *,
    publish: bool,
    initialize: bool,
) -> JsonObject:
    if initialize and not publish:
        raise InputError("--initialize-history requires --publish-history")
    if database.resolve() == report.resolve() or database.suffix != ".rl":
        raise InputError("shared history needs a local .rl path separate from the report")
    if "catalog" not in Bundle(bundle).manifest:
        raise InputError("shared history requires catalog metadata in radar.json")
    store = S3History(S3Location.parse(uri))
    database.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    with (
        TemporaryDirectory(dir=database.parent) as graph_directory,
        TemporaryDirectory(dir=report.parent) as report_directory,
    ):
        working_graph = Path(graph_directory) / "history.rl"
        working_report = Path(report_directory) / "report.json"
        etag = store.restore(working_graph, initialize=initialize)
        result = check_bundle(bundle, working_graph, working_report)
        if publish:
            store.publish(working_graph, etag)
        working_graph.replace(database)
        working_report.replace(report)
    return result
