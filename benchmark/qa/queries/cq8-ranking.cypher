// CQ8: the top $k units of a state and system by the saved risk ranking, as of its latest date, the highest risk first.
// item is each unit's operator ID.
MATCH (any:RiskAssessment {state: $state, system: $system})
WITH max(any.as_of) AS latest
MATCH (a:RiskAssessment {state: $state, system: $system, as_of: latest})-[:ASSESSES]->(o:Operator)
WHERE a.rank <= $k
RETURN o.operator_id AS item
ORDER BY a.rank
