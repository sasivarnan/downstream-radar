from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal, cast

from .catalog import Catalog, read_catalog
from .contracts import Comparison, compare
from .documents import Bundle, InputError, fingerprint, string_value
from .evidence import ConsumerTest, read_consumer_tests
from .telemetry import Observation, Span, TraceWarning, observe, read_traces

GRAPH_VERSION = 3


@dataclass(frozen=True)
class Analysis:
    name: str
    comparison: Comparison
    tests: tuple[ConsumerTest, ...]
    spans: dict[str, Span]
    trace_snapshot: Literal["baseline", "candidate"]
    observations: tuple[Observation, ...]
    warnings: tuple[TraceWarning, ...]
    catalog: Catalog | None = None

    @property
    def id(self) -> str:
        data = asdict(self)
        if self.catalog is None:
            del data["catalog"]
            for span in data["spans"].values():
                del span["end_unix_nano"]
        return fingerprint({"graph_version": GRAPH_VERSION, **data})


def analyze(bundle: Bundle) -> Analysis:
    comparison = compare(bundle)
    name = string_value(bundle.manifest.get("name", "comparison"), "radar.json.name")
    trace_snapshot = bundle.manifest.get("trace_snapshot", "baseline")
    if trace_snapshot not in ("baseline", "candidate"):
        raise InputError("radar.json.trace_snapshot: expected baseline or candidate")
    spans = read_traces(bundle)
    trace_boundary = comparison.baseline if trace_snapshot == "baseline" else comparison.candidate
    observations, warnings = observe(trace_boundary, spans)
    tests = read_consumer_tests(bundle, comparison)
    return Analysis(
        name,
        comparison,
        tests,
        spans,
        cast(Literal["baseline", "candidate"], trace_snapshot),
        observations,
        warnings,
        read_catalog(bundle, set(comparison.boundaries)),
    )
