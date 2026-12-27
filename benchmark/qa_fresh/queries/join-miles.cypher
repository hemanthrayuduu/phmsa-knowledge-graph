// Three sources (the regulation, enforcement cases, annual reports): the onshore miles of a system in a state in 2025 run
// by operators with an enforcement case, opened in the years given, that cites a section of one subpart. value is the
// sum of the miles.
MATCH (m:Mileage {system: $system, state: $state, year: 2025})-[:FOR_OPERATOR]->(o:Operator)
WHERE EXISTS {
  MATCH (o)<-[:AGAINST]-(c:EnforcementCase)-[:ALLEGES]->(:AllegedViolation)
        -[:CITES]->(:Section {part: $part, subpart: $subpart})
  WHERE $first_year <= c.opened.year <= $last_year }
RETURN sum(m.onshore_miles) AS value
