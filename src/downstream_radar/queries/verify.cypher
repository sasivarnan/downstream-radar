MATCH (:RadarComparison {id: $comparison_id})-[:INCLUDES]->(boundary:RadarBoundary)
MATCH (boundary)-[:CHANGED]->(change:RadarChange)-[:TARGETS_FIELD]->(field:RadarField)
MATCH (boundary)-[:HAS_TEST]->(test:RadarTest)-[:REPRODUCES]->(change)
MATCH (test)-[:TESTS_CONSUMER]->(consumer:RadarService)
RETURN boundary.key AS boundary, field.path AS field, consumer.name AS consumer,
       test.name AS test, test.source AS source, test.baseline AS baseline, test.candidate AS candidate,
       boundary.baseline_sha256 AS baseline_sha256, boundary.candidate_sha256 AS candidate_sha256
ORDER BY boundary, field, consumer, test
