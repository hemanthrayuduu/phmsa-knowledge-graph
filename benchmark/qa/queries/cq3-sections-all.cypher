// CQ3, for drafting only: every section cited for a cause with its count, so a question's k can avoid a tie at its
// edge. Not a gold query: no question names it.
MATCH (c:EnforcementCase)-[:NAMES]->(:Incident)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $cause})
WITH DISTINCT c
MATCH (c)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
RETURN s.number AS item, count(DISTINCT v) AS count
ORDER BY count DESC, item
LIMIT 12
