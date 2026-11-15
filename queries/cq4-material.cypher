// CQ4 by material: line-pipe incidents per 1,000 mile-years, by the material group of the item involved. The groups
// are steel (carbon steel; the four steel buckets of miles), plastic, and other (the incident's two "material other
// than carbon steel" values; cast iron, wrought iron, composite and other in the miles). An incident with no material
// is counted under unknown, which has no miles and no rate. The item involved is often a valve, fitting or other
// equipment, not the pipe, which is all the miles count. The hazardous liquid file has no separate plastic value, so
// for that system plastic has miles and no incidents. Part D has no state. $as_of and $cause may be null: with them,
// only incidents dated on or before $as_of, and only those whose cause is in the top-level category $cause, count.
// A mile-year is an onshore mile in one report year. The same rules as material_rates in analytics/rates.py.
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
RETURN material, incidents, mile_years, CASE WHEN mile_years > 0 THEN 1000.0 * incidents / mile_years END AS rate
