// CQ1: the sections a Part 195 Subpart H section refers to. $section is a section number; item is each target's number.
MATCH (:Section {number: $section})-[:REFERS_TO]->(t:Section)
RETURN DISTINCT t.number AS item
ORDER BY item
