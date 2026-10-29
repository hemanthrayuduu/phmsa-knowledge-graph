// The ten most central rule sections, and the cross-references among them, drawn as a graph in Neo4j Browser. The list
// is the output of `phmsa-kg central-rules -k 10`: PageRank over the sections' cross-references, with §192.7 and §195.3
// left out because nearly every section refers to them. A section with no cross-reference to another in the list is
// still drawn, alone. Run `central-rules` again after a rebuild, and paste its section numbers in place of these.
WITH ['192.105', '195.50', '192.18', '195.52', '195.402', '192.3', '192.241', '192.243', '192.712', '195.452'] AS top
MATCH (section:Section) WHERE section.number IN top
OPTIONAL MATCH reference = (section)-[:REFERS_TO]->(other:Section) WHERE other.number IN top
RETURN section, reference;
