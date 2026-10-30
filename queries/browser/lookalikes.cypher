// A company and its five most similar companies, drawn as a graph in Neo4j Browser. Each SIMILAR_TO link carries its
// score (cosine similarity of the two companies' embeddings, from -1 to 1) and its rank (1 is the most similar); click a
// link to read them. Needs `phmsa-kg lookalikes --save` (make demo-db runs it). Operator 11169 is Enbridge Energy,
// Limited Partnership; change the ID for another company. The scores can shift a little after a rebuild. They bunch
// near 1 (Enbridge's top 5 are 0.993 to 0.997): read the rank, not the score.
MATCH link = (:Operator {operator_id: 11169})-[:SIMILAR_TO {as_of: date('2026-08-31')}]->(:Operator)
RETURN link;
