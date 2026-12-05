MATCH (:RadarComparison {id: $comparison_id})-[:INCLUDES]->(boundary:RadarBoundary)
MATCH (boundary)-[:CHANGED]->(change:RadarChange)
OPTIONAL MATCH (boundary)-[:HAS_CONSUMER]->(consumer:RadarService)
OPTIONAL MATCH (boundary)-[observation:OBSERVED_CONSUMER]->(consumer)
OPTIONAL MATCH (boundary)-[:HAS_TEST]->(test:RadarTest)-[:TESTS_CONSUMER]->(consumer)
OPTIONAL MATCH (test)-[proof:REPRODUCES]->(change)
WITH boundary, change, consumer,
     count(DISTINCT observation) > 0 AS observed,
     collect(DISTINCT CASE WHEN proof IS NOT NULL THEN test.name END) AS failing_tests,
     collect(DISTINCT CASE WHEN test.current AND test.baseline = 'passed' AND test.candidate = 'passed' THEN test.name END) AS passing_tests,
     collect(DISTINCT CASE WHEN test IS NOT NULL THEN {
       name: test.name, source: test.source, baseline: test.baseline, candidate: test.candidate,
       baseline_sha256: test.baseline_sha256, candidate_sha256: test.candidate_sha256,
       baseline_revision: test.baseline_revision, candidate_revision: test.candidate_revision,
       baseline_run_id: test.baseline_run_id, candidate_run_id: test.candidate_run_id,
       current: test.current, reproduces: proof IS NOT NULL, failure_paths: test.failure_paths
     } END) AS test_evidence,
     count(DISTINCT test) AS test_count,
     count(DISTINCT CASE WHEN test.current THEN test END) AS current_tests
WITH *,
     CASE WHEN size(failing_tests) > 0 THEN 'verified_break'
          WHEN change.kind = 'out_of_scope' THEN 'out_of_scope'
          WHEN change.kind = 'boundary_removed' THEN 'boundary_removed'
          WHEN consumer IS NULL THEN 'no_known_consumer'
          WHEN test_count = 0 THEN 'missing_tests'
          WHEN current_tests < test_count THEN 'stale_evidence'
          WHEN size(passing_tests) = test_count THEN 'passing_tests'
          ELSE 'inconclusive_tests' END AS reason
RETURN boundary.key AS boundary, change.field AS field, change.kind AS change,
       consumer.name AS consumer, observed,
       CASE reason WHEN 'verified_break' THEN 'breaks'
                   WHEN 'passing_tests' THEN 'passes'
                   ELSE 'unknown' END AS verdict,
       reason, failing_tests, passing_tests, test_count, test_evidence,
       coalesce(change.details, []) AS details
ORDER BY boundary, field, consumer
