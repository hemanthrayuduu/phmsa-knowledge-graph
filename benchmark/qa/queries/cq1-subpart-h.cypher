// CQ1: the sections of Part 195 Subpart H, corrosion control. One row for each section: item is the section number.
MATCH (s:Section {part: 195, subpart: 'H'})
RETURN s.number AS item
ORDER BY item
