// CQ6: is operator $b among the $k operators most like operator $a, by the latest saved look-alike links? value is
// true or false.
MATCH (a:Operator {operator_id: $a})-[any:SIMILAR_TO]->(:Operator)
WITH a, max(any.as_of) AS latest
OPTIONAL MATCH (a)-[r:SIMILAR_TO {as_of: latest}]->(:Operator {operator_id: $b})
WHERE r.rank <= $k
RETURN count(r) > 0 AS value
