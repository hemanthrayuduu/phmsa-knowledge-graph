// Not answerable: the incidents on gas distribution systems. The data has hazardous liquid (hl), gas transmission (gt),
// gas gathering (gg) and underground gas storage (ungs) incidents only, so a value of 0 confirms it covers none.
MATCH (i:Incident) WHERE NOT i.system IN ['hl', 'gt', 'gg', 'ungs']
RETURN count(i) AS value
