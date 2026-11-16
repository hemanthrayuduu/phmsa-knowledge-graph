// CQ7: an incident's coded cause, and the narrative chunks behind it. item is the cause's label first, then each
// chunk's IRI in order. No chunk text is read.
MATCH (i:Incident {system: $system, report_number: $report})-[:HAS_CAUSE]->(c:Cause)
OPTIONAL MATCH (i)-[:HAS_NARRATIVE]->(n:NarrativeChunk)
WITH c, n ORDER BY n.n
WITH c, collect(n.iri) AS chunks
UNWIND [c.label] + chunks AS item
RETURN item
