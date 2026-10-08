# Data profile

What the four public sources contain, how they join, and the data findings that shape the design. Every number below was computed from the snapshots described in [data/README.md](../../data/README.md) and cross-checked by two independent calculations.

## Sources

| Source | Coverage | Size | As of |
|---|---|---|---|
| PHMSA incident reports (flagged files) | Hazardous liquid and gas transmission & gathering, 2010–2026 | 8,062 incidents (6,009 liquid, 2,053 gas) | 2026-08-31 |
| PHMSA annual reports | Miles of pipe per company, 2010–2025 | 2,790 companies; 44,636 company-year-state mileage records | 2025 reports |
| PHMSA enforcement cases | Cases opened 2002–2026 | 5,089 cases; 17,852 cited rules | 2026-10-02 |
| eCFR, 49 CFR Parts 192 and 195 | Gas and hazardous liquid pipeline safety rules | 405 sections; 3,629 paragraphs; 1,730 cross-references; 141 defined terms; 1,251 versions since 2017 | edition 2026-10-01 |

## How the sources connect

![How the four data sources connect](data-connections-map.png)

| Link | Join key | Match rate |
|---|---|---|
| Incident to the company's pipe mileage that year | system + company + year + state | 99.1% of onshore line-pipe incidents (2,713 of 2,738) |
| Incident to a company that files annual reports | operator ID | 99.9% |
| Enforcement case to the incident it names | system + report number | 290 links to 257 incidents (3.2% of all incidents, 6.0% of significant ones) |
| Incident to the company's enforcement history | operator ID + dates | 80.2% had a case against the same company in the 5 years before |
| Enforcement case to a company that files annual reports | operator ID | 91.0% |
| Cited rule to a section of today's 49 CFR | citation text | 98.8% |
| Cited rule (Parts 192 and 195) to an exact paragraph | citation text | 86.9%; 12.3% cite a whole section |
| Company in all three company-level sources | operator ID | 342 of 2,948 companies |

## Findings that shape the design

**Identity**
- **Incident report numbers are unique only within a file.** Both incident files number reports from 20100001, and 1,957 numbers occur in both. An incident's ID is the system plus the report number.
- **Companies join on operator ID, never on name.** Names change (operator 31684 reported as ConocoPhillips in 2010 and Phillips 66 Pipeline later) and vary in spelling. An ID can also change when a pipeline is sold: 5 of 290 incidents named by a case carry a different ID from the case.

**Rates and denominators**
- **Per-mile rates apply to line pipe only.** 30.6% of liquid and 47.8% of gas incidents are on onshore line pipe; the rest happen at stations, terminals and tanks and are compared per company.
- **Mileage has one dimension at a time.** Annual reports give miles by installation decade per state, or by material per company, never both together, and never by manufacturer. Pipe manufacturer is named in only 15.8% of incidents (337 spellings).
- **Gas gathering changes in 2022.** A 2021 rule brought rural Type C gathering lines into reporting: gathering mileage goes from 17,151 to 112,393 miles, and Type C lines account for 25% of onshore line-pipe gas incidents from 2022 on. Gathering has to be compared by type.

**Enforcement and rules**
- **Cited rules are alleged, not proven.** PHMSA's own dictionary calls them proposed; which ones a final order upheld is only in the order documents (1,608 cases have a final or consent order).
- **Violation categories are listed once per case.** Matching them to individual citations works for 99.5% of citations and reproduces PHMSA's list exactly for every case where all citations match (4,793 cases).
- **Most citations predate today's wording.** 44.9% of citations come from cases opened after the cited section's last amendment. For another 12.8% the older wording is available from the eCFR (cases since 2017); for the remaining 42.3% it is not.
- **Rules move during the test window.** 120 live sections changed in 2022 or later, the years the ranking is tested on.
- **Defined terms are local.** 64 of 141 terms are defined in more than one place with different wording, for example "high consequence area" for gas (§192.903) and for liquids (§195.450).

**Labels and privacy**
- **PHMSA's significant-incident flag is fully reproducible** from its published definition (a death or in-patient injury, a cost of at least $50,000 in 1984 dollars, and for liquids also a fire, an explosion, or a release of at least 5 barrels of highly volatile liquid or 50 barrels of other liquid), matching all 8,062 incidents. It is used only as an answer key.
- **The raw files contain personal contact details** of the people who filed each report, in the incident and annual-report files and in 20 incident narratives. They are removed from the published snapshots.
- **The official rule text has a numbering typo:** §195.12(c)(3) prints "(A)(iii)". Paragraph labels are kept as published.
