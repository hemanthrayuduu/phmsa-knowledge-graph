// Three sources (annual reports, incident reports, enforcement cases): the operators with at least $miles onshore miles
// of a system in a state in 2025, a line-pipe incident of cause $cause there in the years given, and an enforcement
// case opened against them in those years. item is the operator ID.
MATCH (m:Mileage {system: $system, state: $state, year: 2025})-[:FOR_OPERATOR]->(o:Operator)
WHERE m.onshore_miles >= $miles
  AND EXISTS {
    MATCH (o)<-[:REPORTED_BY]-(i:Incident {system: $system, state: $state, line_pipe: true})
          -[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $cause})
    WHERE $first_year <= i.date.year <= $last_year }
  AND EXISTS { MATCH (o)<-[:AGAINST]-(c:EnforcementCase) WHERE $first_year <= c.opened.year <= $last_year }
RETURN o.operator_id AS item
ORDER BY item
