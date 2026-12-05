MATCH (:RadarComparison {id: $comparison_id})-[:INCLUDES]->(boundary:RadarBoundary)-[:CHANGED]->(:RadarChange)
MATCH (boundary)-[observation:OBSERVED_AT]->(finish:RadarSpan)
MATCH path = (start:RadarSpan)-[:TRACE_NEXT*0..12]->(finish)
WHERE start.kind IN ['http-client', 'http-server']
  AND NOT EXISTS { MATCH (:RadarSpan {kind: 'http-client'})-[:TRACE_NEXT]->(start) }
RETURN DISTINCT boundary.key AS boundary, observation.consumer AS consumer,
       [span IN nodes(path) | trim(span.service + ' ' + span.kind + ' ' + span.operation)] AS steps,
       [span IN nodes(path) | span.span_key] AS span_ids,
       [link IN relationships(path) | link.evidence] AS correlation
ORDER BY boundary, consumer, span_ids
