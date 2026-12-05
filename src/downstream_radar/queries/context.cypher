MATCH (comparison:RadarComparison {id: $comparison_id})
OPTIONAL MATCH (comparison)-[:HAS_WARNING]->(warning:RadarTraceWarning)
RETURN comparison.id AS comparison_id, comparison.name AS name,
       comparison.trace_snapshot AS trace_snapshot,
       comparison.baseline_revision AS baseline_revision,
       comparison.candidate_revision AS candidate_revision,
       collect(CASE WHEN warning IS NOT NULL THEN {
         span: warning.span, reason: warning.reason,
         choices: warning.choices, affects_change: warning.affects_change
       } END) AS warnings
