// CQ5: how many operators are in an operator's failure-cause community, itself included, as of the latest saved
// communities. value is the size.
MATCH (o:Operator {operator_id: $operator})-[:IN_COMMUNITY]->(c:Community {system: $system})
WITH c ORDER BY c.as_of DESC LIMIT 1
MATCH (m:Operator)-[:IN_COMMUNITY]->(c)
RETURN count(m) AS value
