# Data

The project is built from snapshots of public data. The snapshot files are not stored in git: they are published as a zip file on the repository's [GitHub releases](https://github.com/hemanthrayuduu/phmsa-knowledge-graph/releases), and [`SHA256SUMS`](SHA256SUMS) lists the checksum of every file so a download can be verified.

## Getting the snapshot

From the repository root:

```bash
gh release download data-2027-01 --repo hemanthrayuduu/phmsa-knowledge-graph --dir data
unzip data/phmsa-kg-data-2027-01.zip -d data
(cd data && shasum -a 256 -c SHA256SUMS)
```

This creates `data/raw/` with the files below. Most folders keep the publisher's file names. The exceptions are `raw/final_orders_sample/`, whose texts are named by case number (`<CPF>.txt`, with `manifest.csv` beside them), and `raw/ecfr_title49_versions/`, whose files are named by date. The eCFR folders hold files fetched by this project's own commands with names this project chose (`part-*.xml`, `versions-*.json`). [`snapshot.json`](snapshot.json) names the snapshot and says what each source's data is as of. Three earlier snapshots have been withdrawn: `data-2026-10`, published before names were removed from the incident narratives, `data-2026-11`, which still held some of the reviewed names, and `data-2026-12`, which still held names written without a title.

## What is in the snapshot

| Folder or file | What it is | Publisher | Data as of |
|---|---|---|---|
| `raw/PHMSA_Pipeline_Safety_Flagged_Incidents/` | Incident reports since 2010 with PHMSA's significant and serious flags: `hl2010toPresent.xlsx` (hazardous liquid, 6,009 incidents) and `gtggungs2010toPresent.xlsx` (gas transmission, gathering and underground storage, 2,053), plus field definitions and cause-mapping notes | [PHMSA flagged incident files](https://www.phmsa.dot.gov/data-and-statistics/pipeline/pipeline-incident-flagged-files) | 2026-08-31 |
| `raw/annual_hazardous_liquid_2010_present/` | Annual reports 2010–2025, one workbook per year: miles of pipe by state and installation decade, by material, and more; with field definitions | [PHMSA annual report data](https://www.phmsa.dot.gov/data-and-statistics/pipeline/distribution-transmission-gathering-lng-and-liquid-annual-data) | downloaded 2026-10-05 |
| `raw/annual_gas_transmission_gathering_2010_present/` | The same for gas transmission and gathering | same | downloaded 2026-10-05 |
| `raw/PHMSA Pipeline Enforcement Raw Data.txt` and `raw/Enforcement Data Dictionary.pdf` | 5,089 enforcement cases opened 2002–2026, with cited regulations and penalties (tab-separated) | [PHMSA enforcement data](https://primis.phmsa.dot.gov/enforcement-data/) | 2026-10-02 |
| `raw/ecfr_title49_parts_192_195_2026-10-01/` | 49 CFR Parts 192 and 195: full text (`part-*.xml`) and each section's change history since 2017 (`versions-*.json`) | [eCFR API](https://www.ecfr.gov/developers/documentation/api/v1) | edition 2026-10-01 |
| `raw/ecfr_title49_structure_2026-10-01/` | Table of contents of Title 49, with every section heading | eCFR API | 2026-10-01 |
| `raw/ecfr_title49_part_191_2026-10-01/` | 49 CFR Part 191 (annual, incident and other reports for gas pipelines): full text (`part-191.xml`) and each section's change history since 2017 (`versions-191.json`) | eCFR API | edition 2026-10-01 |
| `raw/ecfr_title49_versions/` | Every dated wording of Parts 191, 192 and 195: one file per date a section of the part changed, holding the whole part as of that date (`part-191/` 26 dates, `part-192/` 51, `part-195/` 32, from 2016-12-19 to 2026-08-03) | eCFR API | edition 2026-10-01 |
| `raw/final_orders_sample/` | A sample of 30 enforcement orders as text (`<CPF>.txt`), with `manifest.csv` listing each order's kind, date, source URL, the PDF's SHA-256 and the word count as extracted | [PHMSA enforcement documents](https://primis.phmsa.dot.gov/enforcement-data/) | fetched 2026-10-28 |

Left out of the snapshot because they are outside the project's scope or duplicate other files: gas distribution annual reports, incident files before 2010 and for gas distribution and LNG, the incident files without PHMSA's flags, and the per-part `.csv` copies of the annual reports.

## What is new in data-2027-01

The same files and figures as `data-2026-12`, with 639 more mentions of names replaced by `[NAME]`, in 228 incident narratives and 15 order texts. Almost all of them were written without a title such as "Mr.", which the first review looked for. A comparison confirmed that those narratives and order texts differ in nothing but the names, and that every other file and cell is unchanged.

## What was new in data-2026-12

The same files and figures as `data-2026-11`, with 85 more mentions of names replaced by `[NAME]`, in 43 incident narratives and 20 order texts. They name people whom the review had already removed where it found them, but who also stood in other records, or in the same order, without a title. The scrub tool now removes a reviewed full name from every record, and the check before a release fails if one is left. A comparison confirmed that those narratives and order texts differ in nothing but the names, and that every other file and cell is unchanged.

Release 1.0 and its test reports were made from `data-2026-11`. The reports were not run again, because the names play no part in the counts, the links or the rankings.

## What was new in data-2026-11

`data-2026-11` keeps every file of `data-2026-10` and adds:

- **Part 191**, the reporting rules for gas pipelines, from the same eCFR edition as Parts 192 and 195.
- **The earlier wording of Parts 191, 192 and 195**, one file for each date a section changed. The eCFR serves nothing dated before its first issue, 2017-01-01, while each part's oldest wording is dated 2016-12-19. So each `part-*/2016-12-19.xml` holds the text as of 2017-01-01. The wording is the same: no section of these parts changed in between, and the next dates are 2017-01-18 (Parts 191 and 192) and 2017-01-23 (Part 195).
- **A sample of 30 final and consent orders**: 27 final orders and 3 consent orders (each titled "Consent Agreement and Order"), dated 2005 to 2026. The cases are those with a final or consent order that cite a Part 192 or 195 section. Each PHMSA region gets seats in proportion to its share of those cases, and within a region the cases are taken in the order of the SHA-256 of their CPF number, so a rerun picks the same ones. Each text is extracted from PHMSA's `_text.pdf` copy of the order.
- **Names removed** from the incident narratives and the order texts, and e-mail addresses and phone numbers removed from the order texts, as described below.

Only the two incident workbooks changed among the files `data-2026-10` already had, and in them only narrative cells.

## Contact details and names removed

PHMSA's incident and annual-report files include the names, job titles, e-mail addresses and phone numbers of the people who filed each report. Before publishing:

- **Incident files:** the `PREPARER_*`, `LOCAL_CONTACT_*` and `AUTHORIZER_*` columns (12 in all) were emptied.
- **Annual reports, sheet "Part N to O":** the preparer's and senior executive's name, title, e-mail, phone, fax and signature columns were emptied.
- **Incident narratives:** e-mail addresses and phone numbers written inside 20 narratives were replaced with `[email removed]` and `[phone removed]`.

From `data-2026-11`:

- **Names in incident narratives and order texts:** each honorific (Mr, Mrs, Ms, Miss or Dr, in any case, with or without a period) followed by a capitalized name was listed and reviewed by hand once. Each real name was replaced with `[NAME]`: the person's full name where it continues past the match, and the person's other mentions in the same narrative or order. Two other people those narratives name were removed too. False hits, such as "MS" for Mississippi, "DR" for drive or a vessel named after a person, were kept. The review changed 31 narratives (18 hazardous liquid, 13 gas) and 28 of the 30 order texts. Since `data-2026-12`, a full name removed from one record is removed from all of them.
- **Names without a title, since `data-2027-01`:** every narrative and order text was searched for first names followed by another word, for names beside a job title or a phrase such as "spoke with", for the names of people already found, for the US Census lists of first names and surnames, and for what stands before a removed phone number or e-mail address. Each likely name was read in its sentence. Companies, places, vessels and storms named after people were kept.
- **Order texts:** the 29 e-mail addresses and 14 phone numbers they held were replaced with `[email removed]` and `[phone removed]`, as in the narratives. A check before release confirms that no narrative or order text holds an e-mail address or phone number, and that every name candidate left was reviewed and kept.

Everything else is exactly as published. In the workbooks, the edit touched only those cells and the matching entries in each file's shared-string table, and a check confirmed that every other cell is unchanged. The search was made by pattern and by reading the hits, not by reading all 8,000 narratives in full, so a few names can still remain, as they do in PHMSA's own files; the project scans narratives before indexing them. The original files are available from the publishers above.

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
