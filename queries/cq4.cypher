// CQ4 in the incident network: line-pipe incidents per 1,000 mile-years, by the decade the item involved was installed.
// That item is often a valve, pig trap, flange or fitting, not the pipe, but the miles are pipe only, in the decade
// the pipe was installed, so the rate for a newer decade is not the rate of the pipe laid then. $state null means
// national. $as_of and $cause may be null: with them, only incidents dated on or before $as_of, and only those whose
// cause is in the top-level category $cause, count. A mile-year is an onshore mile in one report year; the miles
// with no known decade are left out. The same rules as decade_rates in analytics/rates.py.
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
RETURN decade, incidents, mile_years, CASE WHEN mile_years > 0 THEN 1000.0 * incidents / mile_years END AS rate
ORDER BY position
