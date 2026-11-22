// CQ3, for drafting only: every section cited for a cause with its count, so a question's k can avoid a tie at its
// edge. Not a gold query: no question names it.
MATCH (c:EnforcementCase)-[:NAMES]->(i:Incident)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $cause})
WHERE $as_of IS NULL OR (i.date <= date($as_of) AND c.opened <= date($as_of))
WITH DISTINCT c
MATCH (c)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
RETURN s.number AS item, count(DISTINCT v) AS count
ORDER BY count DESC, item
LIMIT 12
