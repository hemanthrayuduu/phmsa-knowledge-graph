# Plan 2b: Full Scale First

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In one week, show the whole graph and what it is for: every incident, case, alleged violation and mileage record in both stores, a risk ranking scored by the backtest (test 1), and a first agent that writes a cited inspection brief.

**Architecture:**
- **The readers go to full scale.** Plan 2a's designs for Tasks 8 to 10 are reused, trimmed to what the ranking and the agent need.
- **`phmsa-kg build --all`** runs the existing pipeline over every operator. It writes `facts.json` beside `facts.ttl` for the analytics, stops on any disagreement with PHMSA's significance flag, and loads Neo4j in batches.
- **The analytics are plain Python over `facts.json`:** unit features, outcomes, the metrics, an interpretable risk score and the backtest. Rankings are saved to Neo4j as `RiskAssessment` nodes.
- **The agent** is one Claude Haiku 5.5 tool loop over read-only Neo4j tools. Every tool result enters the evidence ledger first. A second call writes the brief as structured output, and code checks its citations.

**Tech Stack:** Python 3.12, pandas, openpyxl, rdflib, pyshacl, Pydantic v2, the `neo4j` driver, and `anthropic` (the agent only). pytest, ruff and mypy.

**Spec:** [`design-spec.md`](design-spec.md): sections 5.4 (analytics), 5.5 (tools and agents) and 6.2 (the backtest). [Plan 2a](plan-02a-full-data.md) is the source for Tasks 1 to 3.

**Where this plan sits:**
- It replaces the order of plan 2a's remaining tasks.
- Plan 2a's Tasks 1 to 5 are done.
- Its Tasks 6, 11 to 15, 17 and 18 move after this plan: provenance, operator aliases and manufacturers, paragraphs, defined terms, versions, link checks, GraphDB and CI fixtures.
- The narrative pilot (test 2) moves too.

**Branch and timing:**
- Work happens on branch `full-data`, cut from `slice-1`. Nothing is pushed without the maintainer's OK.
- The target is the demo in the week of Nov 3: Tasks 1–3 on Oct 29–30, Task 4 on Oct 30, Tasks 5–6 on Oct 31–Nov 1, Tasks 7–8 on Nov 2–3 and Task 9 on Nov 4.

## Global Constraints

- **IRIs:** the base is `https://hemanthrayuduu.github.io/phmsa-knowledge-graph/`. Incident IRIs keep `hl` or `gt` for their file. Mileage IRIs carry the system: `hl`, `gt`, `gg-a`, `gg-b`, `gg-c` or `gg-offshore`.
- **`SIGNIFICANT` is an answer key only (D20).** It is stored as `kg:phmsaSignificantFlag` / `phmsa_significant_flag`. Only the agreement check (Task 4) reads it. No feature, score, tool or prompt reads it.
- **No LLM calls in the build (D35).** The agent (Task 8) is the only code that calls a model: `claude-haiku-5-5`.
- **The LLM budget is $30 for the whole project.** The agent logs every call's usage, and refuses to start once logged spend reaches $25.
- **Privacy:** a contact column with any value stops the build (Task 1).
- **Memory, on an 8 GB laptop:**
  - `phmsa-kg build` works without a database.
  - The full build must peak below 3 GB and finish within 15 minutes. Task 4 records both.
- **Neo4j tests clear the local database.** After a test run, rebuild with `make build`, and don't run them while another session is using the database.
- **Alleged, never proven (D22):** briefs and tools call cited rules *alleged* violations.
- **Committed files present a standalone open-source project.**
- **Lean execution:** each implementer sticks to its task, runs focused tests while working, and runs the full suite once before committing. No extra verification runs.

## Review Focus

1. **Gas incidents and the liquid-only rules.** A gas incident with a fire, or with no barrels, must not be flagged significant by the barrels or fire rules. Pinned in Task 1 by `test_gas_fire_alone_isnt_significant`.
2. **Tiny units.** A unit with a few miles and one incident gets an enormous per-mile rate. Units under 100 onshore miles are never scored, and the score shrinks small units toward their system's mean. Pinned in Task 5 by `test_small_units_arent_scored`.
3. **Incidents in 2026, before any 2026 annual report.** They use 2025 mileage, both for units and for outcomes. Pinned in Task 3 (`test_incidents_without_a_unit`) and Task 5 (`test_outcome_rate_uses_average_miles`).
4. **A brief that cites something it can't back.** Examples: a missing evidence ID, a number not in the cited evidence, a rule section not in the cited evidence. Each claim is retried once, then removed and listed. Pinned in Task 8 by `test_check_citations`.
5. **The full build on this laptop.** A gate or a load that runs out of memory or time is reported with its numbers, never left half done. If the build fails, `latest.txt` stays on the last good build. Pinned in Task 4 by `test_mismatch_keeps_latest`, with the measured time and memory recorded in Step 5.

---

### Task 1: Incidents from both files

**Files:**
- Modify:
  - `src/phmsa_kg/config.py`
  - `src/phmsa_kg/ingest/incidents.py`
  - `src/phmsa_kg/facts/models.py`
  - `src/phmsa_kg/facts/rdf.py`
  - `src/phmsa_kg/load/neo4j_loader.py` (the incident row)
  - `src/phmsa_kg/build.py`
  - `ontology/phmsa-kg.ttl`
  - `ontology/shapes/core.ttl`
- Test: `tests/test_incidents.py`, `tests/conftest.py` (sheet helpers), `tests/test_rdf_gate.py`

**Interfaces:**
- **Config:** `config.INCIDENT_FILES: dict[str, tuple[Path, str]] = {"hl": (…/hl2010toPresent.xlsx, "hl2010toPresent"), "gt": (…/gtggungs2010toPresent.xlsx, "gtggungs2010toPresent")}`. It replaces `INCIDENT_FILE` and `INCIDENT_SHEET`.
- **`Incident` changes:**
  - `file: Literal["hl", "gt"]`
  - `system: Literal["hl", "gt", "gg", "ungs"]`
  - `gathering_type: Literal["a", "b", "c", "offshore"] | None = None`
  - `offshore: bool = False`
  - `material: str | None = None`
  - `installation_year: int | None = None`
  - `barrels: float | None` (None for gas)
  - `mileage_unit_iri: str | None = None` (filled by Task 3)
- **`read_incidents(path: Path, file: Literal["hl", "gt"], operator_ids: Iterable[int] | None = None, quarantine: list[str] | None = None) -> tuple[list[Incident], list[Operator], list[Cause]]`.** `None` means every operator.
  - **Gas system:** `SYSTEM_TYPE` starting `GT` gives `gt`, `GG` gives `gg`, and `UNGS` gives `ungs`.
  - **Gathering type:** `PIPELINE_FUNCTION`'s `TYPE A GATHERING`, `TYPE B GATHERING`, `TYPE C GATHERING` and `OFFSHORE GATHERING` give `a`, `b`, `c` and `offshore`. Anything else gives None.
  - **`offshore`:** `ON_OFF_SHORE == "OFFSHORE"`.
  - **`installation_year`:** a 4-digit `INSTALLATION_YEAR`, or None.
  - **`material`:** `MATERIAL_INVOLVED`, stripped.
  - **`line_pipe`:** keeps its rule, `SYSTEM_PART_INVOLVED` starting `ONSHORE PIPELINE`, for both files.
- **`ContactDetailsPresent(Exception)`, with `.columns: list[str]`.** It is raised before anything else is read when any of these columns holds a non-blank value: `PREPARER_EMAIL`, `PREPARER_FAX`, `PREPARER_NAME`, `PREPARER_TELEPHONE`, `PREPARER_TITLE`, `LOCAL_CONTACT_EMAIL`, `LOCAL_CONTACT_NAME`, `LOCAL_CONTACT_TELEPHONE`, `AUTHORIZER_EMAIL`, `AUTHORIZER_NAME`, `AUTHORIZER_TELEPHONE` and `AUTHORIZER_TITLE`.
- **RDF:**
  - A gas incident is typed `kg:Incident` and `kg:GasIncident`, never `kg:HazardousLiquidIncident`.
  - New properties: `kg:gatheringType`, `kg:offshore`, `kg:installationYear` (`xsd:integer`) and `kg:pipeMaterial`.
  - `kg:barrelsReleased` is written only when barrels isn't None.
- **Ontology and shapes:**
  - `kg:GasIncident rdfs:subClassOf kg:Incident`.
  - `kg:system` takes `sh:in ("hl" "gt" "gg" "ungs")`, and `kg:gatheringType` takes `sh:in ("a" "b" "c" "offshore")`.
- **Neo4j:** the incident row adds `system`, `gathering_type`, `offshore`, `installation_year` and `material`.
- **Build:** `build_facts` reads both files.

- [ ] **Step 1: Write the tests.**
  - `write_incident_sheet(dir, sheet, rows) -> Path`, `hl_row(report, **cells)` and `gas_row(report, **cells)` are conftest helpers. They write every column the reader needs plus the 12 contact columns, which stay blank unless set.

```python
def test_gas_fields(tmp_path):
    path = write_incident_sheet(tmp_path, "gtggungs2010toPresent", [
        gas_row("20990010", SYSTEM_TYPE="GG (Gas Gathering)", PIPELINE_FUNCTION="TYPE C GATHERING",
                INSTALLATION_YEAR="UNKNOWN", TOTAL_COST_IN84="1,234.5"),
        gas_row("20990011", SYSTEM_TYPE="UNGS (Underground Natural Gas Storage)",
                PIPELINE_FUNCTION="TRANSMISSION IN STORAGE FIELD")])
    (gathering, storage), _, _ = read_incidents(path, "gt")
    assert (gathering.system, gathering.gathering_type, gathering.installation_year, gathering.cost_1984) == ("gg", "c", None, 1234.5)
    assert (storage.system, storage.gathering_type, storage.barrels, storage.iri) == ("ungs", None, None, incident_iri("gt", "20990011"))

def test_contact_details_stop_the_build(tmp_path):
    path = write_incident_sheet(tmp_path, "hl2010toPresent", [hl_row("20990012", PREPARER_EMAIL="someone@example.com")])
    with pytest.raises(ContactDetailsPresent) as failure:
        read_incidents(path, "hl")
    assert failure.value.columns == ["PREPARER_EMAIL"]

@pytest.mark.data
def test_read_every_incident(raw_dir):
    hl = read_incidents(config.INCIDENT_FILES["hl"][0], "hl")[0]
    gas = read_incidents(config.INCIDENT_FILES["gt"][0], "gt")[0]
    assert (len(hl), len(gas)) == (6009, 2053)
    assert Counter(i.system for i in gas) == {"gt": 1804, "gg": 218, "ungs": 31}
    assert Counter(i.gathering_type for i in gas if i.system == "gg") == {"c": 109, "offshore": 79, "a": 23, "b": 7}
    assert sum(i.line_pipe for i in hl + gas) == 2822
    san_bruno = next(i for i in gas if i.report_number == "20100070")
    assert (san_bruno.fatalities, san_bruno.injuries, round(san_bruno.cost_1984, 2)) == (8, 51, 305540288.61)
```

  - In `tests/test_rdf_gate.py`, add `test_gas_fire_alone_isnt_significant`. It builds a gas incident with `fire=True`, `explosion=True`, `barrels=None`, cost 1,000 and no deaths or injuries. After `apply_rules(to_graph(facts), config.RULES_FILE)`, `significance(graph)` doesn't contain it.
  - Update the existing slice test to `read_incidents(config.INCIDENT_FILES["hl"][0], "hl", config.SLICE_OPERATORS)`.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_incidents.py tests/test_rdf_gate.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Keep the slice working: `build_facts` reads both files and filters by operator.
- [ ] **Step 4: Run** `.venv/bin/pytest -q -m "not neo4j"`. Expected: PASS. The slice still has 803 incidents, because its operators have no gas incidents.
- [ ] **Step 5: Commit:** "Read every incident from both PHMSA files, with system, gathering type and pipe details".

---

### Task 2: Every enforcement case

**Files:**
- Modify:
  - `src/phmsa_kg/ingest/enforcement.py`
  - `src/phmsa_kg/facts/models.py`
  - `src/phmsa_kg/facts/rdf.py`
  - `src/phmsa_kg/load/neo4j_loader.py`
  - `src/phmsa_kg/build.py`
  - `ontology/phmsa-kg.ttl`
- Test: `tests/test_enforcement.py`, `tests/conftest.py` (`write_cases`, `case_row`)

**Interfaces:**
- **`read_cases(path: Path, operator_ids: Iterable[int] | None, incident_iris: set[str], quarantine: list[str] | None = None)`.** `None` means every operator. `Gas Transmission and Gathering - N` already resolves to `gt/N` once gas incidents are in `incident_iris`.
- **New `Case` fields:**
  - `region: str | None`
  - `status: Literal["open", "closed"] | None`
  - `closed: date | None`
  - `proposed_penalty: float | None`
  - `assessed_penalty: float | None`
  - `final_order: date | None`
  - Dates use `%m/%d/%y`, like `Opened_Date`.
  - A penalty drops `$` and `,`, and a blank penalty gives None.
- **RDF:** `kg:region`, `kg:caseStatus`, `kg:closed`, `kg:proposedPenalty`, `kg:assessedPenalty` (both `xsd:decimal`) and `kg:finalOrderDate`.
- **Neo4j:** the case node adds `region`, `status`, `closed`, `proposed_penalty`, `assessed_penalty` and `final_order`.

- [ ] **Step 1: Write the tests:**

```python
def test_case_fields(tmp_path):
    path = write_cases(tmp_path, [case_row("12345", Operator_ID="15007",
                                           Report_Number="Gas Transmission and Gathering - 20100070, LNG - 20200001",
                                           Case_Status="CLOSED", Closed_Date="3/2/12", Proposed_Penalties="1,234.50",
                                           Final_Order_Date="1/5/12", Region="Western")])
    (case,), _ = read_cases(path, None, {incident_iri("gt", "20100070")})
    assert case.names == [incident_iri("gt", "20100070")]
    assert (case.status, case.closed, case.proposed_penalty, case.final_order, case.region) == \
        ("closed", date(2012, 3, 2), 1234.5, date(2012, 1, 5), "Western")

@pytest.mark.data
def test_read_every_case(raw_dir):
    iris = {i.iri for f in ("hl", "gt") for i in read_incidents(config.INCIDENT_FILES[f][0], f)[0]}
    cases, _ = read_cases(config.ENFORCEMENT_FILE, None, iris)
    assert len(cases) == 5089 and sum(len(c.violations) for c in cases) == 17852
    links = [(c.iri, i) for c in cases for i in c.names]
    assert (len(links), len({i for _, i in links})) == (290, 257)
    assert Counter(c.region for c in cases) == {"Western": 1319, "Southwest": 1171, "Eastern": 1055, "Central": 965,
                                                "Southern": 527, "Headquarters": 52}
    assert Counter(c.status for c in cases) == {"closed": 4964, "open": 125}
    assert round(sum(c.proposed_penalty or 0 for c in cases)) == 151502570
    assert round(sum(c.assessed_penalty or 0 for c in cases)) == 102416074
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_enforcement.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q -m "not neo4j"`. Expected: PASS.
- [ ] **Step 5: Commit:** "Read every enforcement case, with region, status, penalties and links to gas incidents".

---

### Task 3: Mileage for every system, and each incident's mileage unit

Plan 2a's Task 10, decade measure only. The material measure moves to a later plan. The Neo4j label stays `Mileage`.

**Files:**
- Modify:
  - `src/phmsa_kg/ingest/mileage.py` (a rewrite)
  - `src/phmsa_kg/facts/models.py` (`DecadeMileage` replaces `MileageRecord`)
  - `src/phmsa_kg/config.py` (`ANNUAL_GT_DIR`)
  - `src/phmsa_kg/facts/rdf.py`
  - `src/phmsa_kg/load/neo4j_loader.py`
  - `src/phmsa_kg/build.py`
  - `ontology/phmsa-kg.ttl`
  - `ontology/mapping/neo4j.yaml`
- Test: `tests/test_mileage.py`, `tests/conftest.py` (`write_annual`, `i_row`, `j_row`, `make_incident`), `tests/test_slice.py`

**Interfaces:**
- **Constants:**
  - `SYSTEMS = ("hl", "gt", "gg-a", "gg-b", "gg-c", "gg-offshore")`
  - `DECADES = ("unknown", "pre-1940", "1940s", "1950s", "1960s", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s")`
- **`DecadeMileage(BaseModel)`:** `iri, system, operator_iri, year, state, miles: float, onshore_miles: float, by_decade: dict[str, float], reports: list[str]`. Zero buckets are left out.
- **`read_decade_mileage(operator_ids: Iterable[int] | None = None, years: range = range(2010, 2026), quarantine: list[str] | None = None, dirs: tuple[Path, Path] = (config.ANNUAL_HL_DIR, config.ANNUAL_GT_DIR)) -> list[DecadeMileage]`.** Where the values come from:

  | Record | Sheet | Miles | Onshore miles | Onshore buckets |
  |---|---|---|---|---|
  | `hl` | `HL AR Part I` | `PARTITOTAL` | the same, except 0 for `OCS` | `PARTIUNKWN`; pre-1940 sums `PARTIPRE20`, `PARTI192029` and `PARTI193039`; then `PARTI194049` … `PARTI202029` |
  | `gt` | `GT AR Part J` | `PARTJTTOTAL` | `PARTJTONTOTAL` | `PARTJTON{UNKWN, PRE1940, 194049 … 202029}` |
  | `gg-a`, `gg-b`, `gg-c` | `GT AR Part J` | `PARTJGON{A,B,C}TOTAL` | the same | `PARTJGON{A,B,C}{UNKWN, PRE1940, 194049 … 202029}` |
  | `gg-offshore` | `GT AR Part J` | `PARTJGOFFTOTAL` | 0 | none |

  - Rows are summed per `(system, operator, year, state)`, and only records with miles above zero are kept.
  - An unmapped state name is quarantined.
  - A `REPORT_NUMBER` repeated within one year's sheet keeps the row with the highest `SUPPLEMENTAL_NUMBER`, and quarantines the other.
  - The Type C columns may be missing before 2022, and read as 0.
- **`mileage_unit(incident: Incident, units: set[str], latest_year: int = 2025) -> str | None`.** It returns `mileage_iri(system, operator, min(year, latest_year), state)` if that IRI is in `units`, and applies only to line-pipe incidents. The system is `hl` or `gt`, or `gg-{type}` for gathering types a, b and c. The build sets `incident.mileage_unit_iri`.
- **RDF:**
  - `kg:onshoreMiles`
  - one property per bucket: `kg:onshoreMilesUnknownDecade`, `kg:onshoreMilesPre1940`, `kg:onshoreMiles1940s` … `kg:onshoreMiles2020s`
  - `kg:inMileageUnit`, from an incident to a `kg:DecadeMileage`
- **Neo4j:**
  - Mileage nodes gain `onshore_miles` and `onshore_miles_<bucket>`, with the bucket in snake case, for example `onshore_miles_pre_1940`.
  - The mapping adds `inMileageUnit: IN_UNIT`, with endpoints `[Incident, Mileage]`.

- [ ] **Step 1: Write the tests** (plan 2a's, without the material measure):

```python
def test_mileage_rows_that_dont_fit(tmp_path):
    write_annual(tmp_path, 2021, hl=[i_row(1, "Texas", PARTITOTAL=5, REPORT_NUMBER="A", SUPPLEMENTAL_NUMBER=1),
                                     i_row(1, "Texas", PARTITOTAL=5, REPORT_NUMBER="A", SUPPLEMENTAL_NUMBER=2),
                                     i_row(1, "Atlantis", PARTITOTAL=7, REPORT_NUMBER="B")])
    quarantine: list[str] = []
    (rec,) = read_decade_mileage(years=range(2021, 2022), quarantine=quarantine, dirs=(tmp_path, tmp_path))
    assert rec.miles == 5 and len(quarantine) == 2
    assert any("Atlantis" in q for q in quarantine) and any("repeated report A" in q for q in quarantine)

def test_buckets_fold_and_sum_exactly(tmp_path):
    write_annual(tmp_path, 2020, hl=[i_row(1, "Texas", PARTIPRE20=1.1, PARTI192029=2.2, PARTI193039=3.3, PARTITOTAL=6.6),
                                     i_row(1, "Texas", PARTI195059=0.1, PARTITOTAL=0.1, REPORT_NUMBER="C")])
    (rec,) = read_decade_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))
    assert rec.by_decade == {"pre-1940": pytest.approx(6.6), "1950s": pytest.approx(0.1)} and rec.miles == pytest.approx(6.7)

def test_gathering_types_are_separate_systems(tmp_path):
    write_annual(tmp_path, 2022, gt=[j_row(2, "Texas", PARTJTTOTAL=10, PARTJTONTOTAL=8, PARTJGONCTOTAL=4, PARTJGOFFTOTAL=3)])
    records = {r.system: r for r in read_decade_mileage(years=range(2022, 2023), dirs=(tmp_path, tmp_path))}
    assert set(records) == {"gt", "gg-c", "gg-offshore"}
    assert (records["gt"].miles, records["gt"].onshore_miles, records["gg-offshore"].onshore_miles) == (10, 8, 0)

def test_incidents_without_a_unit():
    units = {mileage_iri("hl", 1, 2025, "TX"), mileage_iri("gg-c", 1, 2024, "TX")}
    assert mileage_unit(make_incident("hl", line_pipe=True, year=2026, state="TX"), units) == mileage_iri("hl", 1, 2025, "TX")
    assert mileage_unit(make_incident("ungs", line_pipe=True, year=2024, state="TX"), units) is None
    assert mileage_unit(make_incident("gg", gathering_type=None, line_pipe=True, year=2024, state="TX"), units) is None
    assert mileage_unit(make_incident("gg", gathering_type="c", line_pipe=True, year=2024, state="TX"), units) == mileage_iri("gg-c", 1, 2024, "TX")
    assert mileage_unit(make_incident("hl", line_pipe=False, year=2025, state="TX"), units) is None

@pytest.mark.data
def test_read_all_mileage(raw_dir):
    decade = read_decade_mileage()
    assert Counter(r.system for r in decade) == {"gt": 24145, "hl": 15429, "gg-a": 5001, "gg-b": 3271, "gg-c": 2034, "gg-offshore": 1057}
    by_key = {r.iri: r for r in decade}
    assert by_key[mileage_iri("hl", 30829, 2021, "TX")].miles == pytest.approx(3305.58)
    assert by_key[mileage_iri("hl", 11169, 2010, "MI")].miles == pytest.approx(839)
    incidents = read_incidents(config.INCIDENT_FILES["hl"][0], "hl")[0] + read_incidents(config.INCIDENT_FILES["gt"][0], "gt")[0]
    assert sum(mileage_unit(i, set(by_key)) is not None for i in incidents if i.line_pipe) == 2794
```

  - In `test_slice.py`, the slice keeps `mileage` 554.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_mileage.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q -m "not neo4j"`. Expected: PASS.
- [ ] **Step 5: Commit:** "Read decade mileage for every system and gathering type, and link each line-pipe incident to its unit".

---

### Task 4: Build everything, check significance, load at full scale

**Files:**
- Modify:
  - `src/phmsa_kg/build.py`
  - `src/phmsa_kg/cli.py`
  - `Makefile`
  - `src/phmsa_kg/load/neo4j_loader.py`
- Test: `tests/test_slice.py`, `tests/test_neo4j_loader.py`, `tests/test_build_all.py` (new)

**Interfaces:**
- **`build_slice(…, operators: Iterable[int] | None = config.SLICE_OPERATORS, …)`.** `None` builds every operator, with build IDs starting `all-` instead of `slice-`. `build_facts(raw_dir, operators: Iterable[int] | None, quarantine)` passes `None` on to every reader.
- **Each build writes `facts.json`** (`FactSet.model_dump_json()`) beside `facts.ttl`.
- **`significance_agreement(facts: FactSet, reasons: dict[str, list[str]]) -> tuple[int, list[str]]`.** It returns the number of incidents checked, and the IRIs where the rule and PHMSA's flag disagree.
  - `counts.json` records `"significance_agreement": "<agree>/<checked>"`.
  - Any disagreement raises `SignificanceMismatch(iris)` before anything is written, so `latest.txt` keeps the last good build.
- **`clear_database`** deletes in batches: `MATCH (n) CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS`, in an auto-commit `session.run`. A failed clear is reported, not swallowed.
- **`EXTRA_LABELS = {"Build", "Investigation", "RiskAssessment"}`.**
- **Section nodes gain `text`** (the section's text, used by Task 7).
- **`reconcile(expected: dict[str, int], actual: dict[str, int], store: str) -> list[str]`** returns lines such as `"Incident: 2 in the build, 1 in Neo4j"`. The load reports them, and counts as failed if there are any.
- **CLI:** `phmsa-kg build [--all] [--no-neo4j]`. `phmsa-kg slice` stays as an alias for `build` without `--all`. Add a Makefile target: `build: .venv/bin/phmsa-kg build --all`.

- [ ] **Step 1: Write the tests:**

```python
def test_agreement_lists_each_disagreement(tiny_facts):
    marshall, leak = tiny_facts.incidents
    assert significance_agreement(tiny_facts, {marshall.iri: ["cost of at least $50,000 in 1984 dollars"]}) == (2, [])
    assert significance_agreement(tiny_facts, {}) == (2, [marshall.iri])

def test_mismatch_keeps_latest(tmp_path, monkeypatch):
    (tmp_path / "latest.txt").write_text("slice-previous")
    monkeypatch.setattr(build, "significance", lambda graph: {})       # the rule finds nothing: Marshall disagrees
    with pytest.raises(SignificanceMismatch):
        build.build_slice(build_dir=tmp_path, load_neo4j=False)         # data marker: needs data/raw
    assert (tmp_path / "latest.txt").read_text() == "slice-previous"

def test_reconcile_names_each_mismatch():
    assert reconcile({"Incident": 2, "Section": 1}, {"Incident": 1, "Section": 1}, "Neo4j") == ["Incident: 2 in the build, 1 in Neo4j"]

@pytest.mark.data
def test_build_everything(tmp_path):
    result = build.build_slice(build_dir=tmp_path, operators=None, load_neo4j=False)
    c = result.counts
    assert (c["incidents"], c["cases"], c["alleged_violations"], c["mileage"]) == (8062, 5089, 17852, 50937)
    assert c["significance_agreement"] == "8062/8062"
    assert result.build_id.startswith("all-") and (result.out_dir / "facts.json").exists()
    assert all(line.startswith("mileage ") for line in (result.out_dir / "quarantine.txt").read_text().splitlines())
```

  `test_mismatch_keeps_latest` is marked `data`.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_build_all.py tests/test_neo4j_loader.py -q -k "not everything"`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q -m "not neo4j"`, then `.venv/bin/pytest tests/test_build_all.py::test_build_everything -q`. Expected: PASS.
- [ ] **Step 5: Run the full build into Neo4j.**
  1. Confirm that no other session is running tests against Neo4j.
  2. Run `/usr/bin/time -l make build`. Expected: "loaded N nodes", with no reconcile lines.
  3. Record the wall time, the peak memory and the node and relationship counts in the commit message. If it goes over 15 minutes or 3 GB, stop and report the numbers.
  4. Spot-check: `make ask CQ="cq3 --store neo4j"` returns rows, and `MATCH (i:Incident) RETURN count(i)` gives 8062.
- [ ] **Step 6: Commit:** "Build and load every operator, with significance agreement, batched clears and count reconciliation".

---

### Task 5: Unit features, outcomes and ranking metrics

**Files:**
- Create: `src/phmsa_kg/analytics/__init__.py`, `src/phmsa_kg/analytics/units.py`, `src/phmsa_kg/analytics/metrics.py`
- Test: `tests/test_analytics.py`

**Interfaces:**
- **`load_facts(build_dir: Path | None = None) -> FactSet`** reads the latest build's `facts.json`.
- **A unit** is `(system, operator_id, state)`. The system is `hl`, `gt` or `gg-a`/`gg-b`/`gg-c`, so gathering never mixes with transmission. Only `hl` and `gt` are scored (D38).
- **`unit_features(facts: FactSet, as_of: date) -> pd.DataFrame`**, indexed by unit. It covers every unit with a mileage record whose onshore miles are above 0 in year `Y = min(as_of.year, 2025)`. Columns:
  - `miles`: onshore miles in year Y
  - `exposure`: the sum of onshore miles over 2010 to Y, divided by 1,000 (in 1,000 mile-years)
  - `incident_count` and `sig_count`: line-pipe incidents linked to the unit (`mileage_unit_iri`, matched on system, operator and state), dated on or before `as_of`
  - `corrosion_count`: those incidents whose cause sits under `CORROSION FAILURE`
  - `sig_rate`: `sig_count / exposure`
  - `incident_rate`: `incident_count / exposure`
  - `enforcement_rate`: the operator's cases opened in the 5 years up to `as_of`, per 1,000 of the operator's onshore miles in that system and year Y, across states
  - `old_pipe_share`: the share of year Y's onshore miles in the pre-1940, 1940s, 1950s and 1960s buckets, among buckets with a known decade. It is 0 when no decade is known
- **`outcome_rates(facts: FactSet, start: date, end: date) -> pd.Series`**, by unit: significant line-pipe incidents per 1,000 miles per year, dated within `[start, end]`.
  - The miles are the mean onshore miles over the window's report years, capped at 2025.
  - The years are `(end - start).days / 365.25`.
- **`positives(rates: pd.Series, systems: pd.Series) -> set`.** Within each system nationally, it takes the top `ceil(0.10 * n)` units by rate, among units whose rate is above 0.
- **Metrics:**
  - `precision_at_k(ranked: list, relevant: set, k: int = 10) -> float`
  - `ndcg_at_k(ranked: list, gains: dict, k: int = 10) -> float`, where `DCG = Σ gain_i / log2(i + 1)` for ranks i from 1, normalized by the ideal ordering. It is 0.0 when the ideal DCG is 0.
- **`evaluate(scores: pd.Series, features: pd.DataFrame, rates: pd.Series, min_miles: float = 100, min_units: int = 10) -> dict`.**
  - It scores only units with `miles >= min_miles`.
  - It ranks within each `(state, system)` pair that has at least `min_units` scored units and at least one positive.
  - It returns `{"pairs": n, "precision_at_10": mean, "ndcg_at_10": mean}`.

- [ ] **Step 1: Write the tests.** `facts_with(...)` is a small builder in the test file. It holds one operator, mileage records and incidents.
  - `test_features_count_only_line_pipe_before_as_of`:
    - Setup: two line-pipe incidents before `as_of`, one of them significant; one line-pipe incident after `as_of`; one incident that isn't on line pipe.
    - Expected: `incident_count == 2` and `sig_count == 1`.
  - `test_outcome_rate_uses_average_miles`:
    - Setup: onshore miles 100 in 2022 and 300 in 2023, with one significant incident in the window 2022-01-01 to 2023-12-31.
    - Expected: the rate is `1 / (0.2 * 2) ≈ 2.5`, within 0.01, because the window lasts 2 years.
    - A second case: an incident dated 2026-03-01, with a window ending 2026-08-31, uses the 2025 miles.
  - `test_small_units_arent_scored`:
    - Setup: a pair of 12 units, where the only unit under 100 miles has the highest score and the highest rate.
    - Expected: `evaluate` never ranks that unit, and drops a pair that has fewer than 10 units left.
  - `test_metrics_by_hand`:
    - `precision_at_k(["a", "b", "c"], {"a", "c"}, k=2) == 0.5`
    - `ndcg_at_k(["b", "a"], {"a": 3, "b": 1}, k=2) == pytest.approx((1 + 3 / math.log2(3)) / (3 + 1 / math.log2(3)))`
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_analytics.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q -m "not neo4j"`. Expected: PASS.
- [ ] **Step 5: Commit:** "Unit features, outcome rates and ranking metrics for the backtest".

---

### Task 6: The risk score, the backtest (test 1) and saved rankings

**Files:**
- Create: `src/phmsa_kg/analytics/score.py`, `src/phmsa_kg/analytics/backtest.py`, `docs/evaluation/test-1-backtest.md` (generated, then committed)
- Modify: `src/phmsa_kg/cli.py`, `src/phmsa_kg/load/neo4j_loader.py` (`save_assessments`)
- Test: `tests/test_score.py`

**Interfaces:**
- **Model:** `MODEL_VERSION = "risk-v0.1"`, and `FEATURES = ("shrunk_sig_rate", "shrunk_incident_rate", "enforcement_rate", "old_pipe_share")`.
- **`score_units(features: pd.DataFrame, weights: dict[str, float], prior: float) -> pd.DataFrame`.** It adds `shrunk_sig_rate`, `shrunk_incident_rate`, `score` and `top_factors` to `features`:
  - `shrunk_sig_rate = (sig_count + prior * m) / (exposure + prior)`, where `m` is the system's national `sum(sig_count) / sum(exposure)`. `shrunk_incident_rate` is built the same way from incident counts.
  - Each feature is z-scored within its system. `score = Σ weights[f] * z_f`.
  - `top_factors` names the two features with the largest positive `weights[f] * z_f`.
- **`fit(features: pd.DataFrame, rates: pd.Series) -> tuple[dict[str, float], float]`.**
  - It searches `prior ∈ {1, 5, 20}`, with `shrunk_sig_rate`'s weight fixed at 1 and each other weight in `{0, 0.5, 1}`.
  - It keeps the setting with the highest `evaluate(...)["ndcg_at_10"]`. Ties go to the smaller weights, then the smaller prior.
- **`run_backtest(facts: FactSet) -> dict`.** It runs two windows:
  - **Training:** as of 2017-12-31, with outcomes from 2018-01-01 to 2021-12-31.
  - **Testing:** as of 2021-12-31, with outcomes from 2022-01-01 to 2026-08-31.
  - **Fitting:** the model is fitted on the training window only.
  - **Rankers on the test window:** `"model"`, `"pipe miles"` (`miles`), `"past significant count"` (`sig_count`) and `"past per-mile rate"` (`sig_rate`). Each ranker is evaluated per system (`hl`, `gt`) and overall.
  - **Sanity check:** a ranker's precision@10 against "had any significant incident in the window".
  - **Returned:** `{"build_id", "model_version", "weights", "prior", "results": {system: {ranker: {pairs, precision_at_10, ndcg_at_10, any_incident_precision_at_10}}}}`.
- **`render_report(result: dict) -> str`** returns the Markdown for `docs/evaluation/test-1-backtest.md`: what the test measures (spec 6.2, in plain words), the windows, a results table per system and the chosen weights.
- **`rank(facts: FactSet, state: str, system: str, as_of: date, k: int, weights, prior) -> pd.DataFrame`** gives the top k scored units in that state and system, with operator names.
- **`save_assessments(driver, rows: list[dict]) -> int`** MERGEs `(:RiskAssessment {iri})-[:ASSESSES]->(:Operator)`.
  - IRI: `id/risk/{model_version}/{as_of}/{system}/{operator_id}/{state}`.
  - Properties: `system`, `state`, `operator_id`, `as_of`, `rank`, `score`, `top_factors`, `model_version`, `miles`, `sig_count`, `sig_rate` and `enforcement_rate`.
- **CLI:**
  - `phmsa-kg backtest` writes `backtest.json` to the build folder and the report to `docs/evaluation/test-1-backtest.md`.
  - `phmsa-kg rank --state TX --system hl [--as-of 2026-08-31] [-k 10] [--save]` prints the table, and `--save` saves every scored state and system as of that date.

- [ ] **Step 1: Write the tests:**
  - `test_shrinkage_pulls_small_units_toward_the_mean`: a unit with 1 significant incident over 0.5 thousand mile-years, scored with prior 5, gets `shrunk_sig_rate` well below its raw rate of 2.0, and closer to `m`.
  - `test_top_factors_name_the_biggest_contributions`: with weights `{"shrunk_sig_rate": 1, "enforcement_rate": 1, "old_pipe_share": 0, "shrunk_incident_rate": 0}`, a unit that is high on enforcement only gets `top_factors[0] == "enforcement_rate"`.
  - `test_fit_finds_the_informative_feature`: on synthetic units whose outcome rate equals their enforcement rate, `fit` returns a weight above 0 for `enforcement_rate`.
  - `@pytest.mark.data test_backtest_runs_on_the_build`: `run_backtest(load_facts())` has results for `hl` and `gt` with `pairs > 0` for every ranker, and running it twice gives the same result.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_score.py -q -m "not data"`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q -m "not neo4j"`. Then run:
  1. `.venv/bin/phmsa-kg backtest`
  2. `.venv/bin/phmsa-kg rank --state TX --system hl --save`
  3. `.venv/bin/phmsa-kg rank --state TX --system gt`

  Expected: the report is written, and both rankings print 10 rows with top factors. Report the model's test-window numbers next to the past per-mile rate's, whichever way they come out.
- [ ] **Step 5: Commit:** "Score units with an interpretable risk model, backtest it against three baselines, and save rankings to Neo4j" (with `docs/evaluation/test-1-backtest.md`).

---

### Task 7: Domain tools with the evidence ledger

**Files:**
- Create: `src/phmsa_kg/agents/__init__.py`, `src/phmsa_kg/agents/ledger.py`, `src/phmsa_kg/agents/tools.py`
- Test: `tests/test_ledger.py`, `tests/test_tools.py` (`neo4j`)

**Interfaces:**
- **`EvidenceItem(BaseModel)`:** `evidence_id: str, tool: str, arguments: dict, build_id: str, values: dict | list, sources: list[str], retrieved_at: str`.
- **`EvidenceLedger(build_id: str)`:**
  - `.record(tool, arguments, values, sources) -> EvidenceItem` numbers items `E1`, `E2` … in call order.
  - `.get(evidence_id) -> EvidenceItem | None`
  - `.items: list[EvidenceItem]`
- **`DomainTools(driver, ledger)`.** Each method runs one read transaction (`session.execute_read`, with a 10-second timeout and at most 50 rows), records the result and returns the evidence item as a dict.
  - `rank_operators(state: str, system: str, k: int = 10)`, from the latest `RiskAssessment` nodes.
  - `operator_profile(operator_id: int, state: str, system: str)`. It covers line-pipe and other incidents since 2010 in that state and system:
    - counts, and the significant count
    - the top 5 cause categories
    - the 5 latest significant incidents, with IRI, date, cause and cost in 1984 dollars
    - the latest year's onshore miles
  - `enforcement_history(operator_id: int, since_year: int = 2016)`: case counts by type, the proposed and assessed penalty totals, and the 5 most-cited sections with counts. Every citation is labelled `alleged`.
  - `cited_sections(cause_category: str, system: str)`: CQ3, for any cause category.
  - `section_text(section: str)`: the number, title, subpart title and the first 2,000 characters of the text.
  - **What no method returns:** `phmsa_significant_flag`.
  - **Sources:** IRIs only, at most 20 per item.

- [ ] **Step 1: Write the tests:**
  - `test_ledger_numbers_items_in_order`: two records give `E1` then `E2`, and `.get("E2").tool` is the second tool.
  - `@pytest.mark.neo4j test_tools_return_evidence`:
    - Setup: load `tiny_facts`, plus one section and one case citing it, with the loader.
    - Expected: `operator_profile(11169, "MI", "hl")` lists Marshall's IRI in its sources, and the JSON of its values doesn't contain `phmsa_significant_flag`.
    - Expected: `section_text("195.452")["values"]["title"]` is the section's title.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_ledger.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q`, then `make build` and `phmsa-kg rank --state TX --system hl --save`, because the Neo4j tests clear the database. Expected: PASS.
- [ ] **Step 5: Commit:** "Read-only domain tools that record every result in an evidence ledger".

---

### Task 8: The single agent, its brief and the citation check

**Files:**
- Create: `src/phmsa_kg/agents/brief.py`, `src/phmsa_kg/agents/single.py`
- Modify:
  - `src/phmsa_kg/cli.py`
  - `pyproject.toml` (an `agents` extra: `anthropic>=1.1`)
  - `requirements.lock` (`make lock`)
  - `.gitignore` (`data/cache/` is already ignored)
- Test: `tests/test_brief.py`

**Interfaces:**
- **Pydantic models, all with `extra="forbid"`:**
  - `Reason(text: str, evidence: list[str])`
  - `RuleToCheck(section: str, why: str, evidence: list[str])`
  - `RankedUnit(rank: int, operator: str, operator_name: str, reasons: list[Reason], rules_to_check: list[RuleToCheck])`
  - `BriefDraft(question: str, ranking: list[RankedUnit], caveats: list[str])`
  - `Brief(BriefDraft)`, adding `as_of: str`, `build_id: str` and `removed_claims: list[str]`
- **`check_citations(brief: BriefDraft, ledger: EvidenceLedger) -> list[str]`.** One line per failing claim, naming its rank and reason or rule. A claim fails when:
  - it cites no evidence, or cites an ID the ledger doesn't hold
  - a number in its text (`\d[\d,]*(?:\.\d+)?`, commas removed) matches no number in the cited items' values, where a match means the evidence value rounded to the same number of decimal places. Numbers that are part of a section number such as `195.452` are skipped
  - its rule section (an IRI or a number) appears in neither the sources nor the values of the cited items
- **`strip_failing(draft: BriefDraft, failures: list[str], **meta) -> Brief`** moves the failing reasons and rules into `removed_claims`.
- **`render_markdown(brief: Brief) -> str`:** one section per ranked unit, with its reasons and rules, each followed by its evidence IDs, then an evidence appendix listing every cited item's tool, arguments and sources.
- **Credentials:** `config.anthropic_key() -> str | None`. The environment's `ANTHROPIC_API_KEY` wins over the one in `.env`, as for the Neo4j password. With neither, `anthropic.Anthropic()` falls back to its own credential lookup.
- **`single.py`:**
  - `MODEL = "claude-haiku-5-5"`
  - **`investigate(question, state, system, tools: DomainTools, client, max_iterations: int = 12) -> str`:**
    - It wraps each `DomainTools` method in an `anthropic.beta_tool` function that returns `json.dumps(item)`.
    - It runs `client.beta.messages.tool_runner(model=MODEL, max_tokens=16000, output_config={"effort": "medium"}, system=INVESTIGATOR_PROMPT, tools=[…], messages=[…], max_iterations=max_iterations).until_done()`, and returns the final text.
  - **`write_brief(question, ledger, notes, client, failures: list[str] | None = None) -> BriefDraft`:**
    - It calls `client.messages.parse(model=MODEL, max_tokens=16000, system=WRITER_PROMPT, messages=[…], output_format=BriefDraft).parsed_output`.
    - The user message holds the question, the investigator's notes, the ledger items as JSON and, on a retry, the failing claims to fix or drop.
  - **`run_brief(question, state, system, client=None) -> Brief`:** investigate, then write and check. If anything fails, it writes once more with the failures, checks again and strips what still fails.
  - **The usage log:** every response's usage is appended to `data/cache/llm-usage.jsonl` with its cost at $0.10 per million input tokens and $0.50 per million output tokens. `run_brief` raises `BudgetExceeded` before any call once the logged total reaches $25.
- **The prompts, as module constants:**
  - `INVESTIGATOR_PROMPT`:
    - Call `rank_operators` first.
    - For each of the top 5 units, call `operator_profile` and `enforcement_history`.
    - Call `section_text` for rules worth checking.
    - Use only what the tools returned.
    - Cited rules are alleged violations.
  - `WRITER_PROMPT`:
    - Every reason and rule cites evidence IDs from the ledger.
    - Copy numbers exactly as they appear in the evidence.
    - Say "alleged" for cited rules.
    - Put mileage and data gaps under caveats.
- **CLI:** `phmsa-kg brief --state TX --system hl` prints the Markdown, and writes the brief and its ledger as JSON to `data/build/<id>/briefs/<timestamp>.json`.

- [ ] **Step 1: Write the tests:**
  - **`test_check_citations`**, against a ledger with `E1` = `{"values": {"sig_rate": 2.4137, "incidents": 31}, "sources": ["…/cfr/49/195.573"]}`:
    - A reason "2.41 significant incidents per 1,000 mile-years" citing `E1` passes.
    - "2.5 significant incidents" citing `E1` fails on its number.
    - A reason citing `E9` fails on the missing ID.
    - A rule `195.452` citing `E1` fails on its section.
    - A rule `195.573` citing `E1` passes.
  - **`test_strip_failing_moves_claims`:** the failing reason leaves `ranking` and appears in `removed_claims`.
  - **`test_budget_guard`:** a usage log summing to $25.01 makes `run_brief` raise `BudgetExceeded` without creating a client.
  - **`@pytest.mark.llm test_brief_end_to_end`** (a new marker, skipped without credentials). The Texas liquid brief has at least 3 ranked units, every remaining claim passes `check_citations`, and the logged cost of the run is below $0.10.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_brief.py -q -m "not llm"`. Expected: an ImportError.
- [ ] **Step 3: Implement**, then `make lock`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q -m "not llm"`, then `make build` and `phmsa-kg rank … --save`. Then, with credentials, run `.venv/bin/phmsa-kg brief --state TX --system hl`. Expected: a brief with cited reasons, and its cost printed. Report the cost and any removed claims.
- [ ] **Step 5: Commit:** "A single agent that writes cited inspection briefs, with the evidence ledger, the citation check and a spend guard".

---

### Task 9: Show the results

**Files:**
- Modify: `README.md` (status and a "Results so far" section), `ROADMAP.md`
- No code.

- [ ] **Step 1: README.**
  - Replace the status line: the full graph is built, the risk ranking is backtested, and a first agent writes cited briefs.
  - Add "Results so far":
    - the full-build counts from Task 4
    - the test-window table from `docs/evaluation/test-1-backtest.md`
    - one short excerpt of a real brief
    - the commands `make build`, `phmsa-kg rank …`, `phmsa-kg backtest` and `phmsa-kg brief …`
- [ ] **Step 2: ROADMAP.** Tick what this plan delivered, and move the deferred items under "Core complete" and "Second build" so they stay visible.
- [ ] **Step 3: Commit:** "Report the full build, the backtest and the first agent".
