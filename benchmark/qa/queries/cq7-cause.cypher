// CQ7: an incident's coded cause. item is the cause's label. The narrative chunks behind it are in cq7-chunks.cypher
// and are kept as evidence, not scored. No chunk text is read.
MATCH (i:Incident {system: $system, report_number: $report})-[:HAS_CAUSE]->(c:Cause)
RETURN DISTINCT c.label AS item
