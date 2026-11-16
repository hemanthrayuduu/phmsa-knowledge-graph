// CQ4 by manufacturer: how many line-pipe incidents name one pipe manufacturer. value is the count.
MATCH (i:Incident {system: $system, line_pipe: true})-[:MANUFACTURED_BY]->(:Manufacturer {name: $manufacturer})
WHERE $first_year <= i.date.year <= $last_year AND ($state IS NULL OR i.state = $state)
RETURN count(i) AS value
