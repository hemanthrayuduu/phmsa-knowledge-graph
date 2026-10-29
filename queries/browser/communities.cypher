// One community of companies with similar failure causes, drawn as a graph in Neo4j Browser: the community, its member
// companies, their incidents, and the causes of those incidents (the cause and, where it has one, its broader category).
// Needs `phmsa-kg communities --system hl --save` (make demo-db runs it). This is the smallest hazardous liquid
// community (3 companies). Change `/5` for another number of the same system, and `hl` for `gt`: the larger ones have
// dozens of companies and hundreds of incidents, too many to read as a graph.
MATCH (community:Community {system: 'hl', as_of: date('2026-08-31')})
WHERE community.iri ENDS WITH '/community/hl/2026-08-31/5'
MATCH joined = (community)<-[:IN_COMMUNITY]-(operator:Operator)
OPTIONAL MATCH caused = (operator)<-[:REPORTED_BY]-(:Incident {system: 'hl'})-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..1]->(:Cause)
RETURN joined, caused;
