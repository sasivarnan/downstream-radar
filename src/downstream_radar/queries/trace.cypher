MATCH (:RadarComparison {id: $comparison_id})-[:INCLUDES]->(boundary:RadarBoundary)-[:CHANGED]->(:RadarChange)
MATCH (boundary)-[observation:OBSERVED_AT]->(finish:RadarSpan)
MATCH path = (start:RadarSpan)-[:TRACE_NEXT*0..12]->(finish)
WHERE (start.kind IN ['http-client', 'http-server', 'kafka-send', 'kafka-create'] OR start = finish)
  AND NOT EXISTS {
    MATCH upstream = (earlier:RadarSpan)-[:TRACE_NEXT*1..12]->(start)
    WHERE earlier.kind IN ['http-client', 'http-server', 'kafka-send', 'kafka-create']
      AND length(upstream) + length(path) <= 12
  }
RETURN DISTINCT boundary.key AS boundary, observation.consumer AS consumer,
       [span IN nodes(path) | trim(span.service + ' ' + span.kind + ' ' + span.operation)] AS steps,
       [span IN nodes(path) | span.span_key] AS span_ids,
       [link IN relationships(path) | link.evidence] AS correlation,
       CASE WHEN start.kind IN ['http-client', 'http-server'] THEN 'http'
            WHEN start.kind IN ['kafka-send', 'kafka-create'] THEN 'kafka'
            ELSE 'partial' END AS origin,
       coalesce(start.missing_parent, false) OR start.kind = 'kafka-process' AS partial
ORDER BY boundary, consumer, span_ids
