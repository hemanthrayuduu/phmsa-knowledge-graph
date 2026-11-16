// CQ7 evidence: the incident's narrative chunks, by IRI, in order. Kept in the gold as evidence and never scored: the
// IRI can be built from the incident's report number. No chunk text is read.
MATCH (i:Incident {system: $system, report_number: $report})-[:HAS_NARRATIVE]->(n:NarrativeChunk)
RETURN n.iri AS item
ORDER BY n.n
