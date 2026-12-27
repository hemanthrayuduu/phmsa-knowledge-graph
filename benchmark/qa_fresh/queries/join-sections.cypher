// Three sources (the regulation, enforcement cases, incident reports): of the sections that $section refers to, the ones
// cited in an enforcement case that names an incident in $state. item is the section number.
MATCH (:Section {number: $section})-[:REFERS_TO]->(t:Section)
WHERE EXISTS {
  MATCH (t)<-[:CITES]-(:AllegedViolation)<-[:ALLEGES]-(:EnforcementCase)-[:NAMES]->(:Incident {state: $state}) }
RETURN DISTINCT t.number AS item
ORDER BY item
