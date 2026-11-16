// CQ2: is an incident significant by the project's rules (the SHACL rules over PHMSA's definition)? The incident is
// found by its system and report number. value is true or false.
MATCH (i:Incident {system: $system, report_number: $report})
RETURN i.significant AS value
