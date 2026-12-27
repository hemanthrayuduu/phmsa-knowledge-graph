// CQ1: the sections of 49 CFR Parts 191, 192 and 195 whose text refers to a section. $section is the target's number;
// item is each referring section's number. The same as cq1-referred-by.cypher of the 80, without its limit to Subpart H.
MATCH (s:Section)-[:REFERS_TO]->(:Section {number: $section})
WHERE s.part IN [191, 192, 195]
RETURN DISTINCT s.number AS item
ORDER BY item
