// CQ3 in the incident network: the same question as cq3.sparql, answered with Cypher.
MATCH (c:EnforcementCase)-[:NAMES]->(:Incident)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $corrosion})
WITH DISTINCT c
MATCH (c)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
RETURN s.number AS number, s.title AS title, count(DISTINCT v) AS count
ORDER BY count DESC, number
