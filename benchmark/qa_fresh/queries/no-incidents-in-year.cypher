// Not answerable: the incidents of any operator dated in $year. A value of 0 confirms the data doesn't cover the year.
MATCH (i:Incident) WHERE i.date.year = $year
RETURN count(i) AS value
