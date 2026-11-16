// CQ4 by manufacturer: the $k pipe manufacturers named in the most line-pipe incidents, most first. A manufacturer is the
// lookup's one name for the spellings the incident files write. $state null means national. item is the name.
MATCH (i:Incident {system: $system, line_pipe: true})-[:MANUFACTURED_BY]->(m:Manufacturer)
WHERE $first_year <= i.date.year <= $last_year AND ($state IS NULL OR i.state = $state)
WITH m.name AS manufacturer, count(i) AS incidents
RETURN manufacturer AS item, incidents
ORDER BY incidents DESC, item
LIMIT $k
