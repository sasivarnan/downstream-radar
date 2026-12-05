MATCH (:RadarContract {id: $contract_id})-[:HAS_SNAPSHOT]->(boundary:RadarBoundary)
      <-[:INCLUDES]-(comparison:RadarComparison)
WHERE $through = '' OR comparison.recorded_at <= $through
OPTIONAL MATCH (boundary)-[:DECLARES_FIELD]->(field:RadarField)
RETURN comparison.id AS comparison_id, comparison.name AS name,
       comparison.recorded_at AS recorded_at, comparison.trace_snapshot AS trace_snapshot,
       comparison.baseline_revision AS baseline_revision, comparison.candidate_revision AS candidate_revision,
       boundary.baseline_sha256 AS baseline_sha256, boundary.candidate_sha256 AS candidate_sha256,
       boundary.owner AS owner, boundary.repository AS repository,
       collect(CASE WHEN field.baseline THEN field.path END) AS baseline_fields,
       collect(CASE WHEN field.candidate THEN field.path END) AS candidate_fields
ORDER BY recorded_at DESC, comparison_id
