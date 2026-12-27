// Ambiguous: every operator whose current name is exactly $name, dots and commas aside, with the number of
// enforcement cases opened against each in the years given. item is the operator ID.
MATCH (o:Operator)
WHERE replace(replace(toUpper(o.name), '.', ''), ',', '') = $name
RETURN o.operator_id AS item, COUNT {
  MATCH (o)<-[:AGAINST]-(c:EnforcementCase) WHERE $first_year <= c.opened.year <= $last_year } AS count
ORDER BY item
