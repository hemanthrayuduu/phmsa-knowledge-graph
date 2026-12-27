// Three sources (annual reports, incident reports, enforcement cases): among the operators with at least $miles onshore
// miles of a system in 2025, all states together, and at least $cases enforcement cases opened in the years given, the
// $k with the most line-pipe incidents of cause $cause per 1,000 mile-years in those years. item is the operator ID.
MATCH (m:Mileage {system: $system})-[:FOR_OPERATOR]->(o:Operator)
WHERE $first_year <= m.year <= $last_year OR m.year = 2025
WITH o, sum(CASE WHEN m.year = 2025 THEN m.onshore_miles ELSE 0.0 END) AS now,
     sum(CASE WHEN $first_year <= m.year <= $last_year THEN m.onshore_miles ELSE 0.0 END) AS mile_years
WHERE now >= $miles AND mile_years > 0
  AND COUNT { MATCH (o)<-[:AGAINST]-(c:EnforcementCase) WHERE $first_year <= c.opened.year <= $last_year } >= $cases
WITH o, mile_years, COUNT {
  MATCH (o)<-[:REPORTED_BY]-(i:Incident {system: $system, line_pipe: true})
        -[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $cause})
  WHERE $first_year <= i.date.year <= $last_year } AS incidents
RETURN o.operator_id AS item, 1000.0 * incidents / mile_years AS rate
ORDER BY rate DESC, item
LIMIT $k
