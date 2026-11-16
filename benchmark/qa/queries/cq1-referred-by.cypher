// CQ1: the Part 195 Subpart H sections that refer to a section. $section is the target's number; item is each
// referring section's number.
MATCH (s:Section {part: 195, subpart: 'H'})-[:REFERS_TO]->(:Section {number: $section})
RETURN DISTINCT s.number AS item
ORDER BY item
