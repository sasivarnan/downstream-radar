MATCH (comparison:RadarComparison {workspace: $workspace})-[:HAS_OWNER]->(owner:RadarServiceOwner)
WHERE $through = '' OR comparison.recorded_at <= $through
RETURN owner.service AS service, owner.owner AS owner, owner.repository AS repository
ORDER BY comparison.recorded_at DESC, comparison.id, service
