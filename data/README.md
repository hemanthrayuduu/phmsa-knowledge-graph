# Data

The project is built from snapshots of public data. The snapshot files are not stored in git: they are published as a zip file on the repository's [GitHub releases](https://github.com/hemanthrayuduu/phmsa-knowledge-graph/releases), and [`SHA256SUMS`](SHA256SUMS) lists the checksum of every file so a download can be verified.

## Getting the snapshot

From the repository root:

```bash
gh release download data-2026-10 --repo hemanthrayuduu/phmsa-knowledge-graph --dir data
unzip data/phmsa-kg-data-2026-10.zip -d data
(cd data && shasum -a 256 -c SHA256SUMS)
```

This creates `data/raw/` with the files below. Each folder keeps the publisher's file names.

## What is in the snapshot

| Folder or file | What it is | Publisher | Data as of |
|---|---|---|---|
| `raw/PHMSA_Pipeline_Safety_Flagged_Incidents/` | Incident reports since 2010 with PHMSA's significant and serious flags: `hl2010toPresent.xlsx` (hazardous liquid, 6,009 incidents) and `gtggungs2010toPresent.xlsx` (gas transmission, gathering and underground storage, 2,053), plus field definitions and cause-mapping notes | [PHMSA flagged incident files](https://www.phmsa.dot.gov/data-and-statistics/pipeline/pipeline-incident-flagged-files) | 2026-08-31 |
| `raw/annual_hazardous_liquid_2010_present/` | Annual reports 2010–2025, one workbook per year: miles of pipe by state and installation decade, by material, and more; with field definitions | [PHMSA annual report data](https://www.phmsa.dot.gov/data-and-statistics/pipeline/distribution-transmission-gathering-lng-and-liquid-annual-data) | downloaded 2026-10-05 |
| `raw/annual_gas_transmission_gathering_2010_present/` | The same for gas transmission and gathering | same | downloaded 2026-10-05 |
| `raw/PHMSA Pipeline Enforcement Raw Data.txt` and `raw/Enforcement Data Dictionary.pdf` | 5,089 enforcement cases opened 2002–2026, with cited regulations and penalties (tab-separated) | [PHMSA enforcement data](https://primis.phmsa.dot.gov/enforcement-data/) | 2026-10-02 |
| `raw/ecfr_title49_parts_192_195_2026-10-01/` | 49 CFR Parts 192 and 195: full text (`part-*.xml`) and each section's change history since 2017 (`versions-*.json`) | [eCFR API](https://www.ecfr.gov/developers/documentation/api/v1) | edition 2026-10-01 |
| `raw/ecfr_title49_structure_2026-10-01/` | Table of contents of Title 49, with every section heading | eCFR API | 2026-10-01 |

Left out of the snapshot because they are outside the project's scope or duplicate other files: gas distribution annual reports, incident files before 2010 and for gas distribution and LNG, the incident files without PHMSA's flags, and the per-part `.csv` copies of the annual reports.

## Contact details removed

PHMSA's incident and annual-report files include the names, job titles, e-mail addresses and phone numbers of the people who filed each report. Before publishing:

- **Incident files:** the `PREPARER_*`, `LOCAL_CONTACT_*` and `AUTHORIZER_*` columns (12 in all) were emptied.
- **Annual reports, sheet "Part N to O":** the preparer's and senior executive's name, title, e-mail, phone, fax and signature columns were emptied.
- **Incident narratives:** e-mail addresses and phone numbers written inside 20 narratives were replaced with `[email removed]` and `[phone removed]`.

Everything else is exactly as published. The edit touched only those cells and the matching entries in each file's shared-string table, and a check confirmed that every other cell is unchanged. Narratives can still contain people's names as the operators wrote them; the project scans narratives before indexing them. The original files are available from the publishers above.

## Refreshing from the publishers

PHMSA's website blocks scripted downloads, so its files are downloaded in a browser from the pages above. The eCFR files can be fetched with (repeat the first two for `part=195`):

```bash
curl --compressed -o part-192.xml "https://www.ecfr.gov/api/versioner/v1/full/2026-10-01/title-49.xml?part=192"
curl --compressed -o versions-192.json "https://www.ecfr.gov/api/versioner/v1/versions/title-49.json?part=192&issue_date%5Blte%5D=2026-10-01"
curl --compressed -o title-49-structure.json "https://www.ecfr.gov/api/versioner/v1/structure/2026-10-01/title-49.json"
```

A new snapshot gets a new release and a new `SHA256SUMS`, so every build can say exactly which data it used.

## Terms of use

This is open data published by U.S. federal agencies. It is not covered by the repository's license.
