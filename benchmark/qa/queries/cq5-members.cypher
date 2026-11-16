// CQ5: the other operators in an operator's failure-cause community, as of the latest saved communities. item is each
// member's operator ID.
MATCH (o:Operator {operator_id: $operator})-[:IN_COMMUNITY]->(c:Community {system: $system})
WITH c ORDER BY c.as_of DESC LIMIT 1
MATCH (m:Operator)-[:IN_COMMUNITY]->(c)
WHERE m.operator_id <> $operator
RETURN m.operator_id AS item
ORDER BY item
