MATCH (:RadarContract {id: $contract_id})-[:HAS_SNAPSHOT]->(boundary:RadarBoundary)
      <-[:INCLUDES]-(comparison:RadarComparison)
WHERE $through = '' OR comparison.recorded_at <= $through
MATCH (boundary)-[:HAS_CONSUMER]->(consumer:RadarService)
OPTIONAL MATCH (boundary)-[observation:OBSERVED_AT]->(span:RadarSpan)
WHERE observation.consumer = consumer.name
WITH comparison, boundary, consumer, count(span) AS observed_spans,
     max(span.end_unix_nano) AS last_observed_ns
OPTIONAL MATCH (boundary)-[:HAS_TEST]->(test:RadarTest)-[:TESTS_CONSUMER]->(consumer)
RETURN comparison.id AS comparison_id, comparison.recorded_at AS recorded_at,
       consumer.name AS consumer, observed_spans, last_observed_ns,
       collect(CASE WHEN test IS NOT NULL THEN {
          name: test.name, source: test.source, current: test.current,
          baseline: test.baseline, candidate: test.candidate,
          baseline_revision: test.baseline_revision, candidate_revision: test.candidate_revision,
          baseline_run_id: test.baseline_run_id, candidate_run_id: test.candidate_run_id
       } END) AS tests
ORDER BY recorded_at DESC, comparison_id, consumer
