// CQ4 by decade, for one decade: the rate of line-pipe incidents per 1,000 mile-years, from cq4.cypher in the project's
// queries folder. $decade is one of pre-1940, 1940s, ... 2020s; $state null means national; $as_of and $cause null mean
// no limit. value is the rate.
WITH ['pre-1940', '1940s', '1950s', '1960s', '1970s', '1980s', '1990s', '2000s', '2010s', '2020s'] AS decades
UNWIND range(0, size(decades) - 1) AS position
WITH position, decades[position] AS decade, 'onshore_miles_' + replace(decades[position], '-', '_') AS property
CALL (property) {
  MATCH (m:Mileage {system: $system})
  WHERE $first_year <= m.year <= $last_year AND ($state IS NULL OR m.state = $state)
  RETURN sum(coalesce(m[property], 0.0)) AS mile_years
}
CALL (decade) {
  MATCH (i:Incident {system: $system, line_pipe: true})
  WHERE i.installation_year IS NOT NULL
    AND $first_year <= i.date.year <= $last_year
    AND ($as_of IS NULL OR i.date <= $as_of)
    AND ($cause IS NULL OR EXISTS {
      MATCH (i)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(k:Cause)
      WHERE NOT (k)-[:BROADER]->() AND toUpper(k.label) = toUpper($cause)
    })
    AND ($state IS NULL OR i.state = $state)
    AND CASE WHEN i.installation_year < 1940 THEN 'pre-1940' ELSE toString(i.installation_year / 10 * 10) + 's' END = decade
  RETURN count(i) AS incidents
}
WITH decade, incidents, mile_years
WHERE decade = $decade AND mile_years > 0
RETURN 1000.0 * incidents / mile_years AS value
