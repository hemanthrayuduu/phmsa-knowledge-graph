// CQ6: the $k operators most like an operator by the saved look-alike links, as of the latest saved date, the most
// similar first. item is each look-alike's operator ID.
MATCH (a:Operator {operator_id: $operator})-[any:SIMILAR_TO]->(:Operator)
WITH a, max(any.as_of) AS latest
MATCH (a)-[r:SIMILAR_TO {as_of: latest}]->(b:Operator)
WHERE r.rank <= $k
RETURN b.operator_id AS item
ORDER BY r.rank
