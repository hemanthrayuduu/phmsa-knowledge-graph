# Plan 2d: The Open Items

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish what plans 2a, 2b and 2c left open:
- the snapshot's privacy gaps
- operator names
- Part 191
- material mileage and manufacturers
- rule paragraphs, defined terms and section versions
- named graphs with provenance
- link checks and a build report
- GraphDB
- independent verification with CI fixtures

**Architecture:** Every task extends the code on `graph-analytics` (plans 2b and 2c). Where plan 2a already designed a piece in detail, the task points to that section of [`plan-02a-full-data.md`](plan-02a-full-data.md) and states only what changes for this codebase. The implementer reads the section it names.

**Tech Stack:** what `graph-analytics` uses (Python 3.12, pandas, openpyxl, rdflib, pyshacl, Pydantic v2, the neo4j driver with GDS, PyYAML, defusedxml, pytest, ruff, mypy), plus GraphDB 11.5 in Task 11.

**Spec:** [`design-spec.md`](design-spec.md), approved 2026-10-25. Its sections 5.1–5.4 and the "Core complete" milestone (section 10).

**Branch:** `open-items`, cut from `graph-analytics` at ce1a5b1 in the worktree `.claude/worktrees/full-data`. `graph-analytics` stays unchanged, as `full-data` did for plan 2c.

## Global Constraints

- **The answer key:** `SIGNIFICANT` is an answer key only (D20). No rule or feature reads it, except the significance agreement check and the independent verification.
- **IRIs:** the IRI base and patterns stay as they are (D19). New entities follow the architecture's IRI table:
  - paragraphs: `id/cfr/49/195.402/c/3`
  - versions: `id/cfr/49/195.402/version/2023-08-01`
  - terms: `id/term/192.903/high-consequence-area`
  - manufacturers: `id/manufacturer/us-steel`
  - material mileage: `id/mileage/{system}/{operator}/{year}`
- **The build:** no LLM calls and no web reads. Nothing writes to `data/raw/` except `phmsa-kg snapshot install`.
- **Privacy (spec 5.6, D45):** names and contact details never reach the facts, the stores, the repository or a release.
  - Don't run `snapshot scrub`, `release` or `install` before Task 1 lands.
  - Never quote a reviewed name.
- **Numbers:** mileage keeps the float representation `graph-analytics` uses.
- **The shared database:** Neo4j tests clear the one local database every checkout uses.
  - Before running them, check that no other session is running pytest or phmsa-kg.
  - After them, run `make demo-db`.
- **Secrets:** never committed: `.env` and `secrets/graphdb.license`. Services bind to `127.0.0.1`.
- **Tests:** markers `data`, `neo4j`, `graphdb` and `llm`. CI runs `-m "not data and not neo4j and not graphdb and not llm"`.
- **Working lean:**
  - Implementers stick to the brief.
  - They run focused tests while working and the full suite once, before the last commit of a task.
  - They skip extra verification.
  - Small, related tasks share one agent.
- **Commits:** local on `open-items`, stage only the task's files by path, and never push.
- **Committed files present the project as a standalone open-source project.**

## Review Focus

1. **Privacy paths in the scrub and the release gate:**
   - an e-mail address with a name inside it
   - a shared string used by two rewritten narratives
   - `Mr. O'Brien`, a non-ASCII capital, or two candidates that overlap
   - a scrub row that matches nothing

   None of these may reach a release unnoticed. Pinned in Task 1.
2. **Operators named differently by different sources:** case variants, a renamed company, or a name only in the annual reports. Each operator gets one name, the latest dated, with its other names as aliases. Pinned in Task 2.
3. **Material columns absent or blank:** Type C gathering before 2022, or an incident with no material. These are read as 0 or counted under unknown, never a crash. Pinned in Task 4.
4. **Loosely written citations and nonexistent paragraphs:** they link as deep as the rule text allows, and are never wrong. Pinned in Task 7 (`test_loose_citations`).
5. **Cases out of step with the rule history:** opened before 2017, after a removal, or before the section existed. These get no version link and `wordingMayDiffer`. Pinned in Task 8 (`test_version_edges`).

---

### Task 1: Close the scrub's privacy gaps, and take the real name out of the repository

**Files:**
- Modify: `src/phmsa_kg/snapshot/scrub.py`
- Modify: `src/phmsa_kg/ingest/mileage.py` (the annual-report contact check)
- Modify: `src/phmsa_kg/cli.py`
- Test: `tests/test_snapshot_scrub.py`, `tests/test_mileage.py`, `tests/test_cli.py`
- Modify: `docs/design/design-spec.md:144`, `docs/design/plan-02a-full-data.md` (Task 5's test text) and `tests/test_snapshot_scrub.py`. Each uses one real narrative name as an example. Replace it with an invented `MR. DOE` everywhere.

**Interfaces:**
- `scrub_text(text, spans)` replaces e-mail addresses and phone numbers first, then names.
- `scrub_workbook` decides rewrite or append per shared-string entry:
  - rewrite in place when every cell using the entry is a narrative being rewritten to the same text
  - otherwise append, and empty the original once no cell uses it
- `HONORIFIC`:
  - accepts `(?:\.\s*|\s+)` after the honorific, so `MR.SMITH` matches
  - takes names with an apostrophe or a Latin capital in `À-ÖØ-Þ`
  - never takes an honorific as the name word
  - keeps every match the current pattern makes, so the reviewed keeps still line up
- `check_privacy` also refuses when a `scrub` row's `(source, key)` matches no staged record, or when its stripped `replace` still appears in its record. The message names the review row number, never the span.
- `read_review` reads the list as `utf-8-sig` and strips `replace`.
- `read_decade_mileage` checks each workbook's `… Part N to O` sheet: every column starting `PARTNPREP` or `PARTOPREPSE` must be empty, or it raises the existing `ContactDetailsPresent`.
- The CLI catches `ContactDetailsPresent`, as it catches `SnapshotMismatch`: it prints to stderr and returns 1.

- [ ] **Step 1: Write failing tests:**
  - `test_email_containing_a_name_is_removed`: `scrub_text("write Jane.Roe@example.com, Ms. Roe", ["Ms. Roe", "Roe"])` contains no `@` and no `Roe`.
  - `test_shared_string_used_by_two_narratives_leaves_no_remnant`: no `<si>` in `sharedStrings.xml` still holds the original text.
  - `test_finder_shapes`: candidates for `Mr. O'Brien`, `Ms. Élise Roe`, `MR.SMITH` and `OAK DR MR JONES` (yielding `MR JONES`), while the current test cases are unchanged.
  - `test_gate_refuses_an_unapplied_scrub_row`
  - `test_annual_report_contact_columns_must_be_empty`
  - `test_cli_reports_contact_details`
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_snapshot_scrub.py tests/test_mileage.py tests/test_cli.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement**, and replace the real name in the three files.
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS. `git grep -n -i "<the old name>"` finds nothing. Search case-insensitively for the surname taken from your private notes, and don't print it.
- [ ] **Step 5: Commit:** "Close four ways a name could slip past the scrub, and replace a real name used as an example".

---

### Task 2: Every operator named, with aliases

**Files:**
- Modify: `src/phmsa_kg/ingest/mileage.py` (record `PARTA2NAMEOFCOMP` from the Part I and Part J rows it already reads)
- Modify: `src/phmsa_kg/facts/models.py` (`Operator.aliases: list[str] = []`)
- Create: `src/phmsa_kg/ingest/operators.py`
- Modify: `src/phmsa_kg/build.py:48-85`, `src/phmsa_kg/facts/rdf.py` (`skos:altLabel`), `src/phmsa_kg/load/neo4j_loader.py` (`to_rows`: an `aliases` property)
- Test: `tests/test_operators.py`

**Interfaces:**
- `collect_operators(observations: Iterable[tuple[int, date, str | None]], referenced: Iterable[int]) -> list[Operator]`:
  - one operator for every referenced ID
  - the name is the latest dated observation's name
  - aliases are every other distinct name, compared ignoring case and whitespace, sorted
- Observations come from:
  - incidents: `NAME` with the incident date
  - cases: `Operator_Name` with the opened date
  - annual reports: `PARTA2NAMEOFCOMP` with December 31 of the report year
- The build uses `collect_operators` in place of its current naming code.

- [ ] **Step 1: Write failing tests:**
  - `test_latest_name_wins_and_others_become_aliases`: the example from plan 2a Task 11, with ConocoPhillips in 2010, Phillips 66 in 2015, and a case variant dropped.
  - `test_every_referenced_operator_has_one_node`
  - `@data test_no_operator_without_a_name`: across the full facts, no operator has a `None` name. Today 1,915 do.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_operators.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS. `rank --state TX --system hl` shows a name on every row.
- [ ] **Step 5: Commit:** "Name every operator from its latest filing, and keep its other names as aliases".

---

### Task 3: Part 191 in the build

**Files:**
- Modify: `src/phmsa_kg/config.py` (`ECFR_191_FILE = RAW_DIR / "ecfr_title49_part_191_2026-10-01" / "part-191.xml"`)
- Modify: `src/phmsa_kg/build.py:78-83` (parse Part 191 beside 192 and 195)
- Modify: `src/phmsa_kg/cli.py:439` (`central-rules --part` accepts 191)
- Modify: `queries/browser/central-rules.cypher`
- Modify: `README.md` (the counts and link rates that change)
- Test: `tests/test_cfr.py`, `tests/test_build_all.py`

- [ ] **Step 1: Write failing tests:**
  - `@data test_part_191_is_parsed`: 14 live Part 191 sections.
  - `@data test_full_build_counts_part_191`: `counts["sections"] == 419`, and no alleged violation citing a Part 191 section points at a stub. 271 alleged violations cite Part 191.
- [ ] **Step 2: Run** them. Expected: FAIL. Today sections are 405, and the 13 cited Part 191 sections are stubs.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS.
- [ ] **Step 5: Commit:** "Read Part 191, so the 271 citations of the gas reporting rules link to real sections".

---

### Task 4: Material mileage, and CQ4 by material

**Files:**
- Modify: `src/phmsa_kg/ingest/mileage.py` (`read_material_mileage`)
- Modify: `src/phmsa_kg/facts/models.py` (`MaterialMileage`)
- Modify: `src/phmsa_kg/ids.py` (`material_mileage_iri`)
- Modify: `src/phmsa_kg/facts/rdf.py`, `to_rows`, `ontology/mapping/neo4j.yaml`, `ontology/phmsa-kg.ttl`, `ontology/shapes/core.ttl`
- Modify: `src/phmsa_kg/analytics/rates.py`, `queries/cq4.cypher`, `src/phmsa_kg/ask.py` (`ask cq4 --by material`)
- Modify: `tests/conftest.py` (`write_annual` also writes the Part A to E or Part A to D sheet)
- Test: `tests/test_mileage.py`, `tests/test_rates.py`

**Interfaces:**
- `MaterialMileage(iri, system, operator_iri, year, miles: float, onshore_miles: float, by_material: dict[str, float], reports: list[str])`
- `read_material_mileage(operator_ids=None, years=range(2010, 2026), quarantine=None, dirs=…) -> list[MaterialMileage]`:
  - the column table and the Type C rule come from plan 2a Task 10, the "material" rows
  - `MATERIALS` are the nine buckets listed there
  - `PARTDGONTC…` and `PARTDGONCTOTAL` may be absent before 2022
  - only records with miles above zero are kept
- CQ4 by material compares incident materials with mileage in three groups:
  - `steel` (the four steel buckets) for `CARBON STEEL`
  - `plastic` for `PLASTIC`
  - `other` (cast iron, wrought iron, composite, other) for both "material other than carbon steel" values
  - a blank incident material counts under `unknown`, with no rate
- The rates use onshore line-pipe incidents only (D21), on the same terms as the decade view of CQ4.
- The answer carries the caveat plan 2c found for the installation year: `MATERIAL_INVOLVED` describes the item involved, which isn't always the pipe.

- [ ] **Step 1: Write failing tests:**
  - `test_material_rows_that_dont_fit`: Type C absent in 2021 is fine; absent in 2022 raises.
  - `@data test_read_all_material_mileage`: by system, `{"gt": 16536, "hl": 7817, "gg-a": 3914, "gg-b": 2723, "gg-c": 1424, "gg-offshore": 800}` (33,214 in all).
  - `test_cq4_by_material_groups`: on tiny facts, the three groups and `unknown` are counted as above.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS. `make ask CQ="cq4 --by material"` prints the groups with the caveat.
- [ ] **Step 5: Commit:** "Read pipe mileage by material, and answer CQ4 by material".

---

### Task 5: Manufacturers

**Files:**
- Modify: `src/phmsa_kg/ingest/incidents.py:17-21` (read `PIPE_MANUFACTURER`)
- Create: `src/phmsa_kg/ingest/manufacturers.py`
- Create: `data/lookups/manufacturers.csv` (generated draft)
- Modify: `src/phmsa_kg/facts/models.py`, `src/phmsa_kg/ids.py`, `src/phmsa_kg/facts/rdf.py`, `to_rows`, the mapping, ontology and shapes (`kg:Manufacturer`, `kg:manufacturedBy`, Neo4j `MANUFACTURED_BY`)
- Modify: `src/phmsa_kg/cli.py` (`phmsa-kg lookups manufacturers --draft`), `src/phmsa_kg/ask.py` (`cq4 --by manufacturer`: counts and shares, no rates, per the data profile)
- Test: `tests/test_manufacturers.py`

**Interfaces:** `normalize_manufacturer`, `draft_lookup` and `read_lookup` as in plan 2a Task 11, and the file's header comment says the draft is reviewed by the maintainer at release. A spelling missing from the table is listed in the build's quarantine output and doesn't fail the build.

- [ ] **Step 1: Write failing tests:**
  - `test_manufacturer_spellings_normalize`: as in plan 2a Task 11.
  - `@data test_lookup_covers_every_spelling`: 339 distinct stripped spellings, all present in the CSV.
  - `test_cq4_by_manufacturer_counts_and_shares`
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement**, then run `.venv/bin/phmsa-kg lookups manufacturers --draft`.
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS.
- [ ] **Step 5: Commit:** "Name each incident's pipe manufacturer through a draft lookup, and answer CQ4's manufacturer part".

---

### Task 6: Named graphs, provenance, the ontology contract, and a faster rule step

**Files:**
- Modify: `src/phmsa_kg/facts/rdf.py` (routing and writing)
- Create: `src/phmsa_kg/facts/provenance.py`
- Modify: `src/phmsa_kg/build.py:133-146` (`graphs/*.nt` and `graphs.json` instead of `facts.ttl`; `facts.json` is unchanged)
- Modify: `src/phmsa_kg/ask.py:15` and `cli.py:543` (`latest_graph(names=…)`)
- Modify: `src/phmsa_kg/validate/gate.py` (`apply_rules`, once per rule)
- Modify: `ontology/phmsa-kg.ttl` (0.2.0, `kg:Build`, the organization alignment, `kg:SignificantIncident`)
- Modify: `ontology/mapping/neo4j.yaml` (a `source` property)
- Test: `tests/test_graphs.py`, `tests/test_ontology.py`, `tests/test_rdf_gate.py`

**Interfaces:** take them from plan 2a Task 6 (`graph_name`, `graph_iri`, `provenance`, `write_graphs`, `latest_graph(build_dir=None, names=None)`) and Task 7 (the once-per-rule `apply_rules`, the OWL class), with three adaptations:
- The routing table's subjects include those of Tasks 2–5 (`id/manufacturer/`, material `id/mileage/…`), and Tasks 7–8 add `id/cfr/…` paragraphs and versions and `id/term/`.
- `significance_agreement` stays where it is (`build.py:88`).
- The pyshacl equivalence test uses `tiny_facts` with a gas incident from `graph-analytics`' model.

- [ ] **Step 1: Write the failing tests** of plan 2a Tasks 6 and 7: every triple in one graph, unknown subjects refused, provenance for each graph, the ontology declaring every term used, rules matching pyshacl, an unsupported rule refused, and the OWL thresholds.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run:**
  1. The focused tests, then the full suite, then `make demo-db`. Expected: PASS.
  2. `build.json`'s duration drops from about 4 m 53 s, because the rule step no longer takes about 3 minutes.
  3. The `phmsa-annual-reports` graph is marked not for GraphDB.
- [ ] **Step 5: Commit:** "One named graph per source with PROV-O provenance, an ontology contract, and one query per significance rule".

---

### Task 7: Rule paragraphs, and citations to the exact paragraph

**Files:** follow plan 2a Task 12. Here `cfr/parse.py:51-61` must also hand each section's element to `parse_paragraphs`. The paragraph text comes from the element, not from `_plain`.

**Interfaces:** follow plan 2a Task 12 (`Paragraph`, `paragraph_iri`, `parse_paragraphs`, the label rules, `resolve_citation`, `paragraph_iri` and `paragraph_exact` on `AllegedViolation`). Two notes for this codebase:
- `AllegedViolation.paragraph` already holds strings like `(h)(2)` on 15,423 of 17,852 citations.
- The 200 citations without a section hold no section-like number, so normalizing loose forms rescues none of them. `test_loose_citations` still pins the rules.

- [ ] **Steps 1–5:** as in plan 2a Task 12, including `test_paragraph_levels_and_ambiguous_labels`, `test_italic_levels`, `test_real_paragraphs` (Part 191's 14 sections, `195.402/c/3`'s parent, `/A-iii` in §195.12, no duplicate IRIs) and `test_loose_citations`. Commit: "Parse rule paragraphs, and link each citation to its exact paragraph".

---

### Task 8: Defined terms and dated section versions

**Files:** follow plan 2a Tasks 13 and 14. `cfr/parse.py` also records each section's amendment dates from `CITA` and `SOURCE`, and `config.py` gains `ECFR_VERSIONS_DIR`.

**Interfaces:** follow plan 2a Tasks 13 and 14 (`DefinedTerm`, `term_iri`, `parse_terms`, `SectionVersion`, `version_iri`, `read_versions`, `amendment_dates`, `version_in_force`, and `version_iri` and `wording_may_differ` on alleged violations). Each `2016-12-19.xml` holds the eCFR's 2017-01-01 text, because the eCFR serves nothing earlier and no part changed in between.

- [ ] **Steps 1–5:** as in plan 2a Tasks 13 and 14. The tests pin:
  - 169 term-place pairs (154 in Parts 192 and 195, 15 in §191.3)
  - the two "high consequence area" concepts and their scopes
  - versions per part `{"191": 91, "192": 730, "195": 342}`, with 11 versions for 195.452
  - `test_version_edges` and `test_amendment_dates`

  Commit: "Defined terms with their scope, dated section versions, and the version in force when each case opened".

---

### Task 9: Link checks, the build report, and a build that reports its failures

**Files:**
- Create: `src/phmsa_kg/validate/links.py`, `src/phmsa_kg/report.py`
- Create: `data/link-baselines.json`, written by `phmsa-kg links accept` after the maintainer reads the first report
- Modify: `src/phmsa_kg/build.py` (after the gates at :138), `src/phmsa_kg/cli.py`
- Test: `tests/test_links.py`, `tests/test_build_all.py`

**Interfaces:**
- The eight rates, `Rate`, `link_rates`, `check_links` (0.5-point tolerance), `PROFILE_RATES`, `accept_links` and the report's sections all follow plan 2a Task 15.
- `build_slice` stays the entry point.
- A failed gate now writes `gate-report.txt`, `quarantine.txt` and `build-report.md` into the build directory before raising. `latest.txt` stays on the last good build.

Expected rates on today's data, for the first report to set beside the profile:

| Rate | Today | Profile |
|---|---|---|
| Incident to mileage | 99.0% | 99.1% |
| Incident to reporting operator | 99.1% | 99.9% |
| Case to reporting operator | 90.5% | 91.0% |
| Citation to section | 98.8% | 98.8% |
| Citation to category | 95.7% | 99.5% |
| Case to named incident | 65.2% (290 of 445) | none |

The report explains each difference from the profile in a sentence.

- [ ] **Step 1: Write failing tests:**
  - `test_link_gate_allows_half_a_point`
  - `test_link_rates_on_tiny_facts`
  - `test_failed_build_keeps_latest`: as in plan 2a Task 15, patching `build_facts` and `verify_snapshot` in `phmsa_kg.build`, and also checking that the failed build directory holds `build-report.md`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement**, then run `make build` and read `build-report.md`. Don't accept the baselines: the maintainer does that.
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS.
- [ ] **Step 5: Commit:** "Measure eight join rates against baselines, and write a build report even when a gate fails".

---

### Task 10: Neo4j keeps investigations, and reconciles relationships

**Files:**
- Modify: `src/phmsa_kg/load/neo4j_loader.py:22-33, 115, 148`, `src/phmsa_kg/build.py:111-117`
- Test: `tests/test_neo4j_loader.py`

**Interfaces:**
- `clear_database` deletes everything except `Investigation` nodes, in the same batched form.
- `load` returns both node counts per label and relationship counts per type, read back from the database.
- `reconcile` compares both. A relationship row whose endpoint is missing now shows up as a mismatch, where before it was dropped silently.
- `ask_neo4j_cq3` runs through `session.execute_read`. Read-only query paths use read transactions (D41).

- [ ] **Step 1: Write failing tests:**
  - `test_clear_keeps_investigations`: as in plan 2a Task 16.
  - `test_missing_endpoint_is_a_mismatch`: a relationship row naming an IRI with no node is reported.
  - `test_cq3_query_runs_read_only`: as in plan 2a Task 16.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS, with no mismatches on the full load.
- [ ] **Step 5: Commit:** "Keep saved investigations through a rebuild, and reconcile relationship counts too".

---

### Task 11: GraphDB, the rules graph

Follow plan 2a Task 17 in full, using its files, interfaces and tests, with three adaptations:
- The Compose file already has a fixed project name (`graph_course`) and Neo4j with GDS. Add the `graphdb` service under its own profile, beside them.
- `load_graphdb(build_dir)` reads Task 6's `graphs.json`, and loads every graph flagged for GraphDB.
- The command that loads GraphDB is `phmsa-kg build --all`, through its Neo4j load step, or a new `phmsa-kg load-graphdb`. Pick the smaller change and say which in the report.

Until `secrets/graphdb.license` exists, the `graphdb` tests skip, the build prints `GraphDB skipped: no license key at secrets/graphdb.license`, and rdflib answers every SPARQL question.

Commit: "Load the rules graph into GraphDB, with a read-only user, when its license key is present".

---

### Task 12: Independent verification and CI fixtures

Follow plan 2a Task 18, with four adaptations:
- `verify_build(build_dir, raw_dir, neo4j_driver=None)` reads this codebase's outputs: `graphs/` from Task 6, and `facts.json`.
- The CQ3 check compares the full-data answer. Its top five are `[("195.452", 13), ("195.402", 9), ("195.446", 8), ("191.5", 6), ("195.583", 5)]`, which needs Task 3. The significance check covers every incident in both files.
- The fixtures cover operators 11169 (Enbridge) and 31604 (Equitrans Midstream, gas transmission and gathering), including each workbook's Part D sheet for Task 4. CI runs the fixture tests.
- `cq1.sparql` orders section numbers numerically.

Commit: "Independent verification of every answer, and CI fixtures that keep the joins intact".

---

## The maintainer's steps

1. **After Task 1:** approve publishing `data-2026-11`, and confirm the name review. The review scrubbed officials named with an honorific, added 25 rows, and kept a law-firm name and a vessel name.
2. **After Task 5:** review `data/lookups/manufacturers.csv` (about 1 hour, spec 6.4). This can wait until release.
3. **After Task 9:** read the first build report's link table, then run `phmsa-kg links accept`.
4. **For Task 11:** put the GraphDB license key at `secrets/graphdb.license`.
5. **Before the repository goes public:** decide whether to purge the real name from git history (commit c316c25 onward). Doing so rewrites history.

## Not in this plan

- the narrative pilot (test 2) and narrative chunks
- the domain MCP server, and the supervisor with its specialists
- the final-order outcomes (test 5) and the release work
- the minor findings plan 2a's reviews deferred, listed here so they aren't lost:
  - **Config and CI:**
    - `_dotenv`'s docstring understates its differences from Compose (`$` interpolation)
    - the lock test compares names only, so a `pip check` in CI would catch floor drift
    - the README doesn't mention `make lock`, `typecheck` or `test-fast`
  - **Untested code:** `infer_category`'s early return; which sources `build_slice` verifies
  - **Snapshot verify and staging:**
    - `code_commit` lives in `snapshot/verify.py`
    - `stage` imports a private helper and copies entries it doesn't verify
    - `fetch-ecfr` run before `stage` ends in a bare error
    - `staged_cases` repeats the enforcement reader's `read_csv` arguments
  - **Snapshot fetching:**
    - `http_get` doesn't retry transport errors, and has no tests
    - `order_links` aborts on a malformed date field
    - `ecfr._save` doesn't write atomically
  - **Release:**
    - `next_sources` hard-codes this release's paths and dates
    - the release zip takes every file under `raw/`, including files the gate never reads
    - `PHONE` misses extensions and line-broken numbers
    - `data/README.md` says each folder keeps the publisher's file names
    - `scrub.py` holds the xlsx editor (324 lines)
  - **Test gaps:** two-region seat replacement, manifest columns, `stage` on a checksum mismatch, `apply_review`, `install`, and `uniqueCount`
