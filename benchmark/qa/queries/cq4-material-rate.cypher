// CQ4 by material, for one material group: line-pipe incidents per 1,000 mile-years. $material is steel, plastic or
// other. The rules are those of queries/cq4-material.cypher. value is the rate.
WITH {steel: ['onshore_miles_steel_cp_bare', 'onshore_miles_steel_cp_coated', 'onshore_miles_steel_unprotected_bare',
              'onshore_miles_steel_unprotected_coated'],
      plastic: ['onshore_miles_plastic'],
      other: ['onshore_miles_cast_iron', 'onshore_miles_wrought_iron', 'onshore_miles_composite',
              'onshore_miles_other_material'],
      unknown: []} AS properties
UNWIND ['steel', 'plastic', 'other', 'unknown'] AS material
CALL (material, properties) {
  MATCH (m:MaterialMileage {system: $system})
  WHERE $first_year <= m.year <= $last_year
  RETURN sum(reduce(total = 0.0, property IN properties[material] | total + coalesce(m[property], 0.0))) AS mile_years
}
CALL (material) {
  MATCH (i:Incident {system: $system, line_pipe: true})
  WHERE $first_year <= i.date.year <= $last_year
    AND ($as_of IS NULL OR i.date <= $as_of)
    AND ($cause IS NULL OR EXISTS {
      MATCH (i)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(k:Cause)
      WHERE NOT (k)-[:BROADER]->() AND toUpper(k.label) = toUpper($cause)
    })
    AND CASE i.material
          WHEN 'CARBON STEEL' THEN 'steel'
          WHEN 'PLASTIC' THEN 'plastic'
          WHEN 'MATERIAL OTHER THAN CARBON STEEL' THEN 'other'
          WHEN 'MATERIAL OTHER THAN CARBON STEEL OR PLASTIC' THEN 'other'
          ELSE 'unknown' END = material
  RETURN count(i) AS incidents
}
WITH material, incidents, mile_years
WHERE material = $material AND mile_years > 0
RETURN 1000.0 * incidents / mile_years AS value
