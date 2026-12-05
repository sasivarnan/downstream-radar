from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from importlib.resources import files
from typing import Protocol

from .analysis import GRAPH_VERSION, Analysis
from .contracts import Change, HttpResponse
from .documents import JsonObject, fingerprint
from .telemetry import predecessors

QUERY_NAMES = (
    "context",
    "impact",
    "trace",
    "verify",
    "history",
    "history_consumers",
    "history_owners",
)


class GraphError(RuntimeError):
    pass


class GraphClient(Protocol):
    caps: JsonObject

    def call(self, tool: str, arguments: JsonObject) -> JsonObject: ...


def query_text(name: str) -> str:
    if name not in QUERY_NAMES:
        raise ValueError(f"unknown graph query {name!r}")
    queries = files("downstream_radar").joinpath("queries")
    return queries.joinpath(f"{name}.cypher").read_text(encoding="utf-8")


class GraphBatch:
    def __init__(self, comparison_id: str):
        self.comparison_id = comparison_id
        self.nodes: dict[str, list[JsonObject]] = defaultdict(list)
        self.edges: dict[tuple[str, str, str], list[JsonObject]] = defaultdict(list)

    def scoped_id(self, entity: str, *parts: str) -> str:
        return fingerprint([self.comparison_id, entity, *parts])

    def node(self, label: str, node_id: str, **properties: object) -> None:
        self.nodes[label].append({"id": node_id, **properties})

    def edge(
        self,
        left: str,
        relationship: str,
        right: str,
        source: str,
        target: str,
        **properties: object,
    ) -> None:
        self.edges[left, relationship, right].append(
            {
                "source": source,
                "target": target,
                "properties": properties,
            }
        )

    def change_id(self, change: Change) -> str:
        return self.scoped_id("change", change.boundary, change.field, change.kind)


class Graph:
    def __init__(self, client: GraphClient):
        self.client = client
        self.batch_size = client.caps.get("maxRowsPerStatement", 1000)
        if type(self.batch_size) is not int or self.batch_size < 1:
            raise GraphError("Relate advertised an invalid write batch size")

    def write(self, statement: str, rows: list[JsonObject]) -> None:
        for start in range(0, len(rows), self.batch_size):
            self.client.call(
                "write_cypher",
                {
                    "statement": statement,
                    "parameters": {"rows": rows[start : start + self.batch_size]},
                },
            )

    def persist(self, batch: GraphBatch) -> None:
        for label, rows in sorted(batch.nodes.items()):
            constraint = f"CREATE CONSTRAINT downstream_radar_{label}_id IF NOT EXISTS "
            self.client.call(
                "update_schema",
                {
                    "statement": f"{constraint}FOR (node:{label}) REQUIRE node.id IS UNIQUE",
                },
            )
            self.write(
                f"""UNWIND $rows AS row
MERGE (node:{label} {{id: row.id}})
SET node += row""",
                rows,
            )

        for (left, relationship, right), rows in sorted(batch.edges.items()):
            self.write(
                f"""UNWIND $rows AS row
MATCH (source:{left} {{id: row.source}}), (target:{right} {{id: row.target}})
MERGE (source)-[edge:{relationship}]->(target)
SET edge += row.properties""",
                rows,
            )

    def read(self, name: str, comparison_id: str) -> list[JsonObject]:
        result = self.client.call(
            "read_cypher",
            {
                "statement": query_text(name),
                "parameters": {"comparison_id": comparison_id},
            },
        )
        if (
            result.get("truncated")
            or result.get("hasMore")
            or result.get("has_more")
            or result.get("rowCap")
        ):
            raise GraphError(
                "Relate truncated the result. Split the bundle and rerun the analysis."
            )
        rows = result.get("rows")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise GraphError(f"Relate returned an invalid result for {name}")
        return rows


def add_contracts(batch: GraphBatch, analysis: Analysis) -> None:
    comparison = analysis.comparison
    for key, boundary in sorted(comparison.boundaries.items()):
        boundary_id = batch.scoped_id("boundary", key)
        before = comparison.baseline.get(key)
        after = comparison.candidate.get(key)
        ownership = analysis.catalog.contracts.get(key) if analysis.catalog else None
        protocol = "http" if isinstance(boundary.contract, HttpResponse) else "kafka"
        batch.node(
            "RadarBoundary",
            boundary_id,
            key=key,
            protocol=protocol,
            file=boundary.source,
            digest=boundary.fingerprint,
            fields=list(boundary.fields),
            baseline_file=before.source if before else "",
            candidate_file=after.source if after else "",
            baseline_sha256=before.fingerprint if before else "",
            candidate_sha256=after.fingerprint if after else "",
            **asdict(boundary.contract),
            **(asdict(ownership) if ownership else {}),
        )
        batch.edge("RadarComparison", "INCLUDES", "RadarBoundary", batch.comparison_id, boundary_id)
        before_fields = set(before.fields) if before else set()
        after_fields = set(after.fields) if after else set()
        for field in sorted(before_fields | after_fields):
            field_id = batch.scoped_id("field", key, field)
            batch.node(
                "RadarField",
                field_id,
                path=field,
                baseline=field in before_fields,
                candidate=field in after_fields,
            )
            batch.edge("RadarBoundary", "DECLARES_FIELD", "RadarField", boundary_id, field_id)

    for change in comparison.changes:
        boundary_id = batch.scoped_id("boundary", change.boundary)
        change_id = batch.change_id(change)
        batch.node(
            "RadarChange",
            change_id,
            field=change.field,
            kind=change.kind,
            details=list(change.details),
        )
        batch.edge("RadarBoundary", "CHANGED", "RadarChange", boundary_id, change_id)
        if change.field and any(
            change.field in snapshot[change.boundary].fields
            for snapshot in (comparison.baseline, comparison.candidate)
            if change.boundary in snapshot
        ):
            field_id = batch.scoped_id("field", change.boundary, change.field)
            batch.edge("RadarChange", "TARGETS_FIELD", "RadarField", change_id, field_id)


def add_telemetry(batch: GraphBatch, analysis: Analysis) -> None:
    for key, span in sorted(analysis.spans.items()):
        span_id = batch.scoped_id("span", key)
        batch.node(
            "RadarSpan",
            span_id,
            span_key=key,
            service=span.service,
            kind=span.kind,
            operation=span.operation,
            consumer_group=span.consumer_group,
            outcome=span.outcome,
            end_unix_nano=span.end_unix_nano,
            http_status=span.status,
            topic=span.topic,
            cluster=span.cluster,
            event=span.event,
            missing_parent=bool(span.parent and span.parent not in analysis.spans),
        )
        batch.edge("RadarComparison", "CAPTURED", "RadarSpan", batch.comparison_id, span_id)
        batch.edge("RadarSpan", "RAN_ON", "RadarService", span_id, span.service)
        for upstream, evidence in predecessors(span, analysis.spans):
            batch.edge(
                "RadarSpan",
                "TRACE_NEXT",
                "RadarSpan",
                batch.scoped_id("span", upstream),
                span_id,
                evidence=evidence,
            )

    observed = {(item.boundary, item.consumer) for item in analysis.observations}
    declared = {(test.boundary, test.consumer) for test in analysis.tests}
    for boundary, consumer in sorted(observed | declared):
        boundary_id = batch.scoped_id("boundary", boundary)
        batch.edge("RadarBoundary", "HAS_CONSUMER", "RadarService", boundary_id, consumer)
        if (boundary, consumer) in observed:
            batch.edge("RadarBoundary", "OBSERVED_CONSUMER", "RadarService", boundary_id, consumer)
    for item in analysis.observations:
        batch.edge(
            "RadarBoundary",
            "OBSERVED_AT",
            "RadarSpan",
            batch.scoped_id("boundary", item.boundary),
            batch.scoped_id("span", item.span),
            consumer=item.consumer,
        )


def add_tests(batch: GraphBatch, analysis: Analysis) -> None:
    changes: dict[str, list[Change]] = defaultdict(list)
    for change in analysis.comparison.changes:
        changes[change.boundary].append(change)
    for test in analysis.tests:
        test_id = batch.scoped_id("test", test.boundary, test.consumer, test.name)
        batch.node(
            "RadarTest",
            test_id,
            name=test.name,
            source=test.source,
            current=test.current,
            baseline=test.baseline.status,
            candidate=test.candidate.status,
            baseline_sha256=test.baseline.schema_sha256 or "",
            candidate_sha256=test.candidate.schema_sha256 or "",
            baseline_revision=test.baseline.revision or "",
            candidate_revision=test.candidate.revision or "",
            baseline_run_id=test.baseline.run_id or "",
            candidate_run_id=test.candidate.run_id or "",
            failure_codes=[failure.code for failure in test.candidate.failures],
            failure_paths=[failure.path for failure in test.candidate.failures],
        )
        boundary_id = batch.scoped_id("boundary", test.boundary)
        batch.edge("RadarBoundary", "HAS_TEST", "RadarTest", boundary_id, test_id)
        batch.edge("RadarTest", "TESTS_CONSUMER", "RadarService", test_id, test.consumer)
        for change in changes[test.boundary]:
            if test.reproduces(change):
                batch.edge(
                    "RadarTest", "REPRODUCES", "RadarChange", test_id, batch.change_id(change)
                )


def add_catalog(batch: GraphBatch, analysis: Analysis) -> None:
    catalog = analysis.catalog
    if catalog is None:
        return
    for boundary in sorted(analysis.comparison.boundaries):
        contract_id = fingerprint([catalog.workspace, boundary])
        batch.node("RadarContract", contract_id, workspace=catalog.workspace, key=boundary)
        batch.edge(
            "RadarContract",
            "HAS_SNAPSHOT",
            "RadarBoundary",
            contract_id,
            batch.scoped_id("boundary", boundary),
        )
    for service, owner in sorted(catalog.services.items()):
        owner_id = batch.scoped_id("service-owner", service)
        batch.node("RadarServiceOwner", owner_id, service=service, **asdict(owner))
        batch.edge(
            "RadarComparison", "HAS_OWNER", "RadarServiceOwner", batch.comparison_id, owner_id
        )


def persist_analysis(client: GraphClient, analysis: Analysis) -> JsonObject:
    comparison_id = analysis.id
    batch = GraphBatch(comparison_id)
    batch.node(
        "RadarComparison",
        comparison_id,
        name=analysis.name,
        graph_version=GRAPH_VERSION,
        trace_snapshot=analysis.trace_snapshot,
        baseline_revision=analysis.comparison.baseline_revision or "",
        candidate_revision=analysis.comparison.candidate_revision or "",
        **(
            {"workspace": analysis.catalog.workspace, "recorded_at": analysis.catalog.recorded_at}
            if analysis.catalog
            else {}
        ),
    )
    services = {span.service for span in analysis.spans.values()}
    services.update(test.consumer for test in analysis.tests)
    services.update(
        boundary.contract.service
        for boundary in analysis.comparison.boundaries.values()
        if isinstance(boundary.contract, HttpResponse)
    )
    for service in sorted(services):
        batch.node("RadarService", service, name=service)
    add_contracts(batch, analysis)
    add_telemetry(batch, analysis)
    add_tests(batch, analysis)
    add_catalog(batch, analysis)
    changed = {change.boundary for change in analysis.comparison.changes}
    warnings: list[JsonObject] = [
        {
            "span": warning.span,
            "reason": warning.reason,
            "choices": list(warning.choices),
            "affects_change": bool(changed.intersection(warning.choices)),
        }
        for warning in analysis.warnings
    ]
    for warning in warnings:
        warning_id = batch.scoped_id("trace-warning", warning["span"], warning["reason"])
        batch.node("RadarTraceWarning", warning_id, **warning)
        batch.edge("RadarComparison", "HAS_WARNING", "RadarTraceWarning", comparison_id, warning_id)

    graph = Graph(client)
    graph.persist(batch)
    impacts = graph.read("impact", comparison_id)
    for row in impacts:
        row["failing_tests"].sort()
        row["passing_tests"].sort()
        row["test_evidence"].sort(key=lambda test: test["name"])
    return {
        "version": 1,
        "comparison_id": comparison_id,
        "trace_snapshot": analysis.trace_snapshot,
        "span_count": len(analysis.spans),
        "change_count": len(analysis.comparison.changes),
        "impacts": impacts,
        "paths": graph.read("trace", comparison_id) if impacts and analysis.spans else [],
        "warnings": warnings,
    }
