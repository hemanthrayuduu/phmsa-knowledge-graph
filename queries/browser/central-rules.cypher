// The ten most central rule sections, and the cross-references among them, drawn as a graph in Neo4j Browser. The list
// is the output of `phmsa-kg central-rules -k 10`: PageRank over the sections' cross-references, with §192.7 and §195.3
// left out because many sections refer to them. A section with no cross-reference to another in the list is
// still drawn, alone. Run `central-rules` again after a rebuild, and paste its section numbers in place of these.
WITH ['192.105', '192.18', '195.50', '195.52', '192.3', '195.402', '192.241', '192.243', '192.619', '192.107'] AS top
MATCH (section:Section) WHERE section.number IN top
OPTIONAL MATCH reference = (section)-[:REFERS_TO]->(other:Section) WHERE other.number IN top
RETURN section, reference;
