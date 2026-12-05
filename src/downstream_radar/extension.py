import json
import sys

from .transport import RelateClient, stdio_client


def main() -> int:
    client = stdio_client()
    try:
        envelope = client.start()
        mode = envelope.get("report")
        if mode not in ("text", "json"):
            raise ValueError("--report must be text or json")
        return run(client, envelope.get("BUNDLE"), mode)
    except ModuleNotFoundError as error:
        print(
            f"downstream-radar: missing dependency {error.name}; install downstream-radar",
            file=sys.stderr,
        )
    except (OSError, ValueError, RuntimeError) as error:
        print(f"downstream-radar: {error}", file=sys.stderr)
    return 1


def run(client: RelateClient, directory: object, mode: str) -> int:
    from .analysis import analyze
    from .documents import Bundle, string_value
    from .graph import persist_analysis
    from .report import render_report, validate_report

    analysis = analyze(Bundle(string_value(directory, "bundle directory")))
    report = persist_analysis(client, analysis)
    summary = validate_report(report)
    comparison = report["comparison_id"]
    if mode == "json":
        text = json.dumps(report, sort_keys=True, separators=(",", ":"))
        starters = []
    else:
        text = render_report(report, summary)
        starters = [
            f"MATCH (r:RadarComparison {{id: '{comparison}'}})-[:INCLUDES]->(b)-[:CHANGED]->(c) "
            "RETURN b.key, c.field, c.kind",
        ]
    client.call("report_output", {"text": text, "starters": starters})
    return 0
