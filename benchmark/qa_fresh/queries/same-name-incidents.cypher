// Ambiguous: every operator whose current name is exactly $name, dots and commas aside, with the number of
// incidents (of every system) each reported in the years given. item is the operator ID.
MATCH (o:Operator)
WHERE replace(replace(toUpper(o.name), '.', ''), ',', '') = $name
RETURN o.operator_id AS item, COUNT {
  MATCH (o)<-[:REPORTED_BY]-(i:Incident) WHERE $first_year <= i.date.year <= $last_year } AS count
ORDER BY item
