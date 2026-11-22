// CQ3: the $k rule sections cited most often in the alleged violations of enforcement cases that name incidents whose
// cause is $cause or one of its sub-causes. A case counts once however many incidents of that cause it names. item is
// the section number, most cited first; ties by number. Only incidents and cases dated up to $as_of (an ISO date)
// count, as in cited_sections, whose as_of defaults to the analysis date; null counts every date.
MATCH (c:EnforcementCase)-[:NAMES]->(i:Incident)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $cause})
WHERE $as_of IS NULL OR (i.date <= date($as_of) AND c.opened <= date($as_of))
WITH DISTINCT c
MATCH (c)-[:ALLEGES]->(v:AllegedViolation)-[:CITES]->(s:Section)
RETURN s.number AS item, count(DISTINCT v) AS count
ORDER BY count DESC, item
LIMIT $k
