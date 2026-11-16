// CQ5: are two operators in the same failure-cause community, as of the latest saved communities? value is true or false.
MATCH (any:Community {system: $system})
WITH max(any.as_of) AS latest
OPTIONAL MATCH (:Operator {operator_id: $a})-[:IN_COMMUNITY]->(c:Community {system: $system, as_of: latest})
                <-[:IN_COMMUNITY]-(:Operator {operator_id: $b})
RETURN count(c) > 0 AS value
