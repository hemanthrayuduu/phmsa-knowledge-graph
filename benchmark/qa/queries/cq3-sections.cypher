// CQ3: the $k rule sections cited most often in the alleged violations of enforcement cases that name incidents whose
// cause is $cause or one of its sub-causes. A case counts once however many incidents of that cause it names. item is
// the section number, most cited first; ties by number.
MATCH (c:EnforcementCase)-[:NAMES]->(:Incident)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $cause})
WITH DISTINCT c
MATCH (c)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
RETURN s.number AS item, count(DISTINCT v) AS count
ORDER BY count DESC, item
LIMIT $k
