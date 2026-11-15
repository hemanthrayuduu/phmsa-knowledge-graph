// CQ4 by manufacturer: the line-pipe incidents that name a pipe manufacturer, counted by manufacturer, with each one's
// share of those incidents. There are no rates: the annual reports don't give miles by manufacturer. A manufacturer is
// the lookup's one name for the spellings the incident files write. $state null means national, and $as_of null
// means no date limit. The same rules as manufacturer_counts in analytics/rates.py.
MATCH (i:Incident {system: $system, line_pipe: true})-[:MANUFACTURED_BY]->(m:Manufacturer)
WHERE $first_year <= i.date.year <= $last_year AND ($state IS NULL OR i.state = $state)
  AND ($as_of IS NULL OR i.date <= $as_of)
WITH m.name AS manufacturer, count(i) AS incidents
WITH collect({manufacturer: manufacturer, incidents: incidents}) AS found, sum(incidents) AS total
UNWIND found AS row
RETURN row.manufacturer AS manufacturer, row.incidents AS incidents, 1.0 * row.incidents / total AS share
ORDER BY incidents DESC, manufacturer
