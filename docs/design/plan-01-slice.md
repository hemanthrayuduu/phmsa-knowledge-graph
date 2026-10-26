# Milestone 1: The Mini Slice Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a thin, working slice of the knowledge graph for four real hazardous liquid operators. It is validated by SHACL, loaded into Neo4j, and answers CQ1 to CQ3 end to end.

**Architecture:**
- **One command** (`phmsa-kg slice`) reads `data-2026-10` and builds typed facts (Pydantic).
- **Those facts become an RDF graph:** the ontology plus SKOS vocabularies. The graph gets the SHACL-AF significance rule, passes the SHACL gate, and is written to `data/build/<build-id>/`.
- **The same facts are loaded into Neo4j,** which runs in Docker.
- **`phmsa-kg ask`** answers CQ1 to CQ3 with SPARQL over the built graph, and CQ3 also with Cypher over Neo4j.
- **GraphDB comes in milestone 3,** once its license key exists (spec R9).

**Tech Stack:** Python 3.12 (Homebrew), pandas and openpyxl, rdflib, pyshacl, Pydantic v2, the `neo4j` driver, PyYAML, pytest, Docker Compose with `neo4j:5.26-community`.

**Spec:** [`docs/design/design-spec.md`](design-spec.md) (approved 2026-10-25). The milestone is "First build: a mini slice" in section 10.

## Global Constraints

- **The slice's operators** are `11169` (Enbridge), `30829` (Enterprise Crude), `1845` (Buckeye) and `12470` (Mid-Valley). It covers hazardous liquid only, and **never reads the `NARRATIVE` column** (spec D42).
- **IRI base:** `https://hemanthrayuduu.github.io/phmsa-knowledge-graph/`. Ontology terms are `…/ontology#`, and instances are `…/id/` (D19).
- **`data/raw/` is read-only input.** Every output goes to `data/build/<build-id>/`. Nothing writes to `data/raw/`.
- **`SIGNIFICANT` is an answer key only (D20).** It is stored as `kg:phmsaSignificantFlag` for comparison, and **no rule or feature reads it**.
- **Neo4j** runs as `neo4j:5.26-community` in Docker, with heap 1G and page cache 512M (D41). The password comes from `.env` (`NEO4J_PASSWORD`), which is never committed. `.env.example` is committed.
- **Tests:**
  - those that need `data/raw/` carry the marker `data` and skip when it's absent
  - those that need Neo4j carry the marker `neo4j` and skip when it can't be reached
- **Commits:** none happen without the maintainer's go-ahead. Work goes on a local branch `slice-1`, and nothing is pushed.
- **Committed files present the project as a standalone open-source project.**

## Review Focus

1. **Blank or text-typed cells in the raw files.** Examples are a blank `OPERATOR_ID`, a number stored as text, or a state written `OCS-…`. The readers skip or convert them, never crash. Pinned in Task 5 by `test_state_code_and_blank_rows`.
2. **Citations that aren't a section.** Examples are `49 U.S.C. 60118`, `Part 195`, or a removed section. They still become alleged violations, keeping the text as written, but have no `kg:cites` link. Pinned in Task 4 by `test_unparseable_citation_kept`.
3. **Loading twice.** A second load must not duplicate nodes, because MERGE is keyed by IRI. Pinned in Task 8 by `test_load_is_idempotent`.
4. **Neo4j not running.** The slice still writes `facts.ttl` and the gate report, and says Neo4j was skipped. Pinned in Task 9 by `test_build_without_neo4j`.
5. **Leakage.** Changing PHMSA's flag must not change the rule's answer. Pinned in Task 7 by `test_rule_ignores_answer_key`.

---

### Task 1: Project setup

**Files:**
- Create: `pyproject.toml`, `Makefile`, `docker-compose.yml`, `.env.example`, `requirements.lock`, and `.github/workflows/ci.yml` (Python 3.12: `pip install -e '.[dev]'`, `ruff check src tests`, `pytest -m "not data and not neo4j"`)
- Create: `src/phmsa_kg/__init__.py` and `src/phmsa_kg/config.py`
- Create: `tests/conftest.py` and `tests/test_config.py`
- Modify: `.gitignore`, appending `.pytest_cache/`, `.ruff_cache/`, `*.egg-info/` and `secrets/`

**Interfaces:**
- Produces, in `phmsa_kg.config`:
  - `BASE`, `ONT` and `ID` (strings)
  - `RAW_DIR` and `BUILD_DIR` (`Path`)
  - `SLICE_OPERATORS: tuple[int, ...] = (11169, 30829, 1845, 12470)`
  - the input paths: `INCIDENT_FILE` (sheet `hl2010toPresent`), `ENFORCEMENT_FILE`, `ANNUAL_HL_DIR`, `ECFR_DIR` and `TOC_FILE`
  - `neo4j_settings() -> tuple[str, str, str]`, returning the URI, user and password (`bolt://localhost:7687`, `neo4j`, and `NEO4J_PASSWORD`). The environment variable wins over `.env`.
- Produces, in `tests/conftest.py`: the fixture `raw_dir` (skips if `data/raw` is missing) and the fixture `neo4j_driver` (skips if it can't connect).

- [ ] **Step 1: Write `tests/test_config.py`:**

```python
from phmsa_kg import config

def test_iri_base_and_slice():
    assert config.ONT == "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/ontology#"
    assert config.ID == "https://hemanthrayuduu.github.io/phmsa-knowledge-graph/id/"
    assert config.SLICE_OPERATORS == (11169, 30829, 1845, 12470)
```

- [ ] **Step 2: Write `pyproject.toml`:**
  - project `phmsa-kg` 0.1.0, `requires-python = ">=3.12"`
  - dependencies: `pandas>=2.2`, `openpyxl>=3.1`, `rdflib>=7.1`, `pyshacl>=0.30`, `pydantic>=2.7`, `neo4j>=5.20`, `pyyaml>=6`
  - the extra `dev`: `pytest>=8` and `ruff>=0.6`
  - the script `phmsa-kg = "phmsa_kg.cli:main"`
  - setuptools, with packages found under `src`
  - pytest markers `data` and `neo4j`

- [ ] **Step 3: Write the `Makefile`:**
  - `setup`: `python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/pip freeze --exclude-editable > requirements.lock`
  - `test`: `.venv/bin/pytest -q`
  - `up`: `docker compose up -d neo4j`
  - `down`: `docker compose down`
  - `slice`: `.venv/bin/phmsa-kg slice`
  - `ask`: `.venv/bin/phmsa-kg ask $(CQ)`

- [ ] **Step 4: Write `docker-compose.yml`.** It has one service, `neo4j`:
  - image `neo4j:5.26-community`, with ports 7474 and 7687
  - `NEO4J_AUTH=neo4j/${NEO4J_PASSWORD}`
  - `NEO4J_server_memory_heap_initial__size=1G`, `NEO4J_server_memory_heap_max__size=1G` and `NEO4J_server_memory_pagecache_size=512M`
  - a named volume `neo4j-data`

  Write `.env.example` containing `NEO4J_PASSWORD=change-me`.

- [ ] **Step 5: Write `config.py` and `conftest.py`** to the Interfaces above.

- [ ] **Step 6: Run** `make setup && make test`. Expected: `1 passed`.

- [ ] **Step 7: Commit (after the go-ahead):** `git add -A && git commit -m "Set up the package, tests and local Neo4j"`

---

### Task 2: IRIs

**Files:**
- Create: `src/phmsa_kg/ids.py`
- Test: `tests/test_ids.py`

**Interfaces:**
- Produces:
  - `slug(text: str) -> str`
  - `operator_iri(operator_id: int) -> str`
  - `incident_iri(system: str, report_number: str) -> str`
  - `case_iri(cpf: str) -> str`
  - `violation_iri(cpf: str, citation: str) -> str`
  - `section_iri(number: str) -> str`
  - `cause_iri(category: str, detail: str | None = None) -> str`
  - `category_iri(name: str) -> str`
  - `mileage_iri(system: str, operator_id: int, year: int, state: str) -> str`
  - `scheme_iri(name: str) -> str`

- [ ] **Step 1: Write the tests** (`I = config.ID`):

```python
def test_iris():
    assert slug("Operation and/or Maintenance") == "operation-and-or-maintenance"
    assert operator_iri(11169) == I + "operator/11169"
    assert incident_iri("hl", "20100181") == I + "incident/hl/20100181"
    assert case_iri("320125013") == I + "case/320125013"
    assert violation_iri("42026020NOPV", "195.402(c)(3)") == I + "case/42026020NOPV/violation/195.402-c-3"
    assert violation_iri("1", "49 U.S.C. 60118") == I + "case/1/violation/49-u-s-c-60118"
    assert section_iri("195.452") == I + "cfr/49/195.452"
    assert cause_iri("CORROSION FAILURE") == I + "cause/corrosion-failure"
    assert cause_iri("CORROSION FAILURE", "EXTERNAL CORROSION") == I + "cause/corrosion-failure/external-corrosion"
    assert category_iri("Integrity Management") == I + "violation-category/integrity-management"
    assert mileage_iri("hl", 30829, 2021, "TX") == I + "mileage/hl/30829/2021/TX"
    assert scheme_iri("cause") == I + "scheme/cause"
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_ids.py -q`. Expected: it fails with an ImportError.

- [ ] **Step 3: Implement `ids.py`.**
  - `slug` lowercases, and turns every run of non-alphanumeric characters into one `-`, stripped at the ends.
  - `violation_iri` keeps the section number's dot: it turns `(x)` groups into `-x`, and slugs anything that doesn't start with a section number.

- [ ] **Step 4: Run** the test again. Expected: PASS.

- [ ] **Step 5: Commit (after the go-ahead).**

---

### Task 3: Facts model and incident ingest

**Files:**
- Create: `src/phmsa_kg/facts/__init__.py`, `src/phmsa_kg/facts/models.py` and `src/phmsa_kg/ingest/incidents.py`
- Test: `tests/test_incidents.py`

**Interfaces:**
- Produces, in `facts.models` (Pydantic `BaseModel`s; every model has `iri: str`):
  - `Operator(operator_id: int, name: str | None)`
  - `Cause(label: str, broader_iri: str | None)`, where a category has `broader_iri=None` and a detail points to its category
  - `Category(label: str)`
  - `Incident(system: str, report_number: str, operator_iri: str, date: datetime.date, state: str | None, line_pipe: bool, cause_iri: str, fatalities: int, injuries: int, cost_1984: float, barrels: float, hvl: bool, fire: bool, explosion: bool, phmsa_significant_flag: bool)`
  - `AllegedViolation(case_iri: str, citation: str, section_number: str | None, paragraph: str | None, category_iri: str | None)`
  - `Case(cpf: str, operator_iri: str, case_type: str, opened: datetime.date, names: list[str], violations: list[AllegedViolation])`
  - `Section(number: str, part: int, title: str, subpart: str | None, subpart_title: str | None, text: str | None, stub: bool, refers_to: list[str])`, where `refers_to` holds section numbers
  - `MileageRecord(system: str, operator_iri: str, year: int, state: str, miles: float)`
  - `FactSet(operators, causes, categories, incidents, cases, sections, mileage)`, all lists with default `[]`
- Produces, in `ingest.incidents`:
  - `is_hvl(commodity: str | None) -> bool`
  - `total_barrels(unintentional: str | None, intentional: str | None) -> float`
  - `read_incidents(path: Path, operator_ids: Iterable[int]) -> tuple[list[Incident], list[Operator], list[Cause]]`

- [ ] **Step 1: Write the tests:**

```python
def test_helpers():
    assert is_hvl("HVL OR OTHER FLAMMABLE OR TOXIC FLUID WHICH IS A GAS AT AMBIENT CONDITIONS")
    assert not is_hvl("REFINED AND/OR PETROLEUM PRODUCT (NON-HVL) WHICH IS A LIQUID AT AMBIENT CONDITIONS")
    assert total_barrels("20082", None) == 20082.0 and total_barrels(None, None) == 0.0

@pytest.mark.data
def test_read_slice_incidents(raw_dir):
    incidents, operators, causes = read_incidents(config.INCIDENT_FILE, config.SLICE_OPERATORS)
    assert len(incidents) == 803 and len(operators) == 4
    assert sum(i.phmsa_significant_flag for i in incidents) == 263
    assert sum(i.line_pipe for i in incidents) == 158
    m = next(i for i in incidents if i.report_number == "20100181")
    assert m.iri == incident_iri("hl", "20100181") and m.date == date(2010, 7, 25) and m.state == "MI"
    assert m.cause_iri == cause_iri("MATERIAL FAILURE OF PIPE OR WELD", "ENVIRONMENTAL CRACKING-RELATED")
    assert m.barrels == 20082.0 and round(m.cost_1984, 2) == 459905574.85 and not m.hvl
    cat = next(c for c in causes if c.iri == cause_iri("CORROSION FAILURE"))
    assert cat.broader_iri is None
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_incidents.py -q`. Expected: it fails with an ImportError.

- [ ] **Step 3: Implement.**
  - Read only these columns: `REPORT_NUMBER`, `OPERATOR_ID`, `NAME`, `LOCAL_DATETIME`, `ONSHORE_STATE_ABBREVIATION`, `SYSTEM_PART_INVOLVED`, `CAUSE`, `CAUSE_DETAILS`, `FATAL`, `INJURE`, `TOTAL_COST_IN84`, `UNINTENTIONAL_RELEASE_BBLS`, `INTENTIONAL_RELEASE_BBLS`, `IGNITE_IND`, `EXPLODE_IND`, `COMMODITY_RELEASED_TYPE` and `SIGNIFICANT`. Read them as `dtype=str`.
  - `line_pipe` is true when `SYSTEM_PART_INVOLVED` starts with `"ONSHORE PIPELINE"`.
  - `hvl` is true when the commodity, uppercased, starts with `"HVL"`.
  - Cause concepts are one per category, plus one per category and detail pair.
  - An operator's name is the most recent `NAME` in its incidents.

- [ ] **Step 4: Run** the tests again. Expected: PASS.

- [ ] **Step 5: Commit (after the go-ahead).**

---

### Task 4: Enforcement ingest

**Files:**
- Create: `src/phmsa_kg/ingest/enforcement.py`
- Test: `tests/test_enforcement.py`

**Interfaces:**
- Consumes the Task 3 models, and `incident_iri` and `case_iri` from Task 2.
- Produces:
  - `split_list(cell: str) -> list[str]`
  - `parse_citation(token: str) -> tuple[str | None, str | None]`
  - `category_votes(df: pd.DataFrame) -> dict[str, collections.Counter]`
  - `infer_category(case_categories: list[str], section: str | None, votes) -> str | None`
  - `read_cases(path: Path, operator_ids: Iterable[int], incident_iris: set[str]) -> tuple[list[Case], list[Category]]`

- [ ] **Step 1: Write the tests:**

```python
def test_parsing():
    assert split_list("Integrity Management,  Reporting") == ["Integrity Management", "Reporting"]
    assert parse_citation("195.452(h)(2)") == ("195.452", "(h)(2)")
    assert parse_citation("195.52") == ("195.52", None)

def test_unparseable_citation_kept():
    assert parse_citation("49 U.S.C. 60118") == (None, None)
    assert parse_citation("Part 195") == (None, None)

@pytest.mark.data
def test_read_slice_cases(raw_dir):
    incidents, _, _ = read_incidents(config.INCIDENT_FILE, config.SLICE_OPERATORS)
    cases, categories = read_cases(config.ENFORCEMENT_FILE, config.SLICE_OPERATORS, {i.iri for i in incidents})
    assert len(cases) == 146 and sum(len(c.violations) for c in cases) == 452
    c = next(c for c in cases if c.cpf == "320125013")
    assert c.opened == date(2012, 7, 5) and c.names == [incident_iri("hl", "20100181")] and len(c.violations) == 16
    by_cit = {v.citation: v for v in c.violations}
    assert by_cit["195.452(h)(2)"].category_iri == category_iri("Integrity Management")
    assert by_cit["195.52(a)"].category_iri == category_iri("Reporting")
    assert by_cit["195.505(c)"].category_iri == category_iri("Operator Qualification")
    assert by_cit["195.452(h)(2)"].section_number == "195.452" and by_cit["195.452(h)(2)"].paragraph == "(h)(2)"
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_enforcement.py -q`. Expected: it fails with an ImportError.

- [ ] **Step 3: Implement.**
  - Read the file with `pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, encoding="latin-1")` and strip every cell.
  - `Opened_Date` uses the format `%m/%d/%y`.
  - `Report_Number` items look like `"Hazardous Liquid - 20100181"` or `"Gas Transmission and Gathering - …"`, which map to `hl` and `gt`. Keep a link only if its IRI is in `incident_iris`.
  - **Category inference.** `category_votes` is built over **all** cases, not just the slice, from cases with exactly one category. It counts, for each cited section, how often each category appears. `infer_category` works like this:

```python
if len(case_categories) == 1:
    return case_categories[0]
best = [(votes.get(section, Counter())[c], c) for c in case_categories]
best = [b for b in best if b[0] > 0]
return max(best)[1] if best else None
```

- [ ] **Step 4: Run** the tests again. Expected: PASS.

- [ ] **Step 5: Commit (after the go-ahead).**

---

### Task 5: Mileage ingest

**Files:**
- Create: `src/phmsa_kg/ingest/mileage.py`
- Test: `tests/test_mileage.py`

**Interfaces:**
- Produces:
  - `STATES: dict[str, str]`, mapping full state names to codes: the 50 states, DC, PR, GU, VI, AS and MP, copied from the data profile's builder
  - `state_code(name: str | None) -> str | None`, where `OCS-…` maps to `"OCS"`
  - `read_decade_mileage(annual_dir: Path, operator_ids: Iterable[int], years: range = range(2010, 2026)) -> list[MileageRecord]`

- [ ] **Step 1: Write the tests:**

```python
def test_state_code_and_blank_rows(tmp_path):
    assert state_code("Texas") == "TX" and state_code("OCS-Gulf of America") == "OCS" and state_code(None) is None
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "HL AR Part I"
    ws.append(["REPORT_YEAR", "OPERATOR_ID", "STATE_NAME", "PARTITOTAL"])
    ws.append([2020, 1, "Texas", "12.5"])          # number stored as text
    ws.append([2020, None, "Texas", 99])           # blank operator: skipped
    ws.append([2020, 1, "Texas", None])            # blank miles count as 0
    wb.save(tmp_path / "annual_hazardous_liquid_2020.xlsx")
    (rec,) = read_decade_mileage(tmp_path, [1], years=range(2020, 2021))
    assert (rec.state, rec.miles) == ("TX", 12.5)

@pytest.mark.data
def test_read_slice_mileage(raw_dir):
    recs = read_decade_mileage(config.ANNUAL_HL_DIR, config.SLICE_OPERATORS)
    assert len(recs) == 554
    by_key = {(r.operator_iri, r.year, r.state): r.miles for r in recs}
    assert round(by_key[(operator_iri(30829), 2021, "TX")], 2) == 3305.58
    assert by_key[(operator_iri(11169), 2010, "MI")] == 839.0
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_mileage.py -q`. Expected: it fails with an ImportError.

- [ ] **Step 3: Implement.**
  - For each year, open `annual_hazardous_liquid_{year}.xlsx` with openpyxl (`read_only=True`) and read the sheet `"HL AR Part I"`.
  - The header is the first row with more than 3 non-empty cells.
  - Skip rows whose first cell is blank, or whose `OPERATOR_ID` is blank or not in the slice.
  - Sum `PARTITOTAL` over each operator, year and state. A blank counts as 0.
  - The system is `"hl"`.

- [ ] **Step 4: Run** the tests again. Expected: PASS.

- [ ] **Step 5: Commit (after the go-ahead).**

---

### Task 6: CFR sections, cross-references and stubs

**Files:**
- Create: `src/phmsa_kg/cfr/__init__.py` and `src/phmsa_kg/cfr/parse.py`
- Test: `tests/test_cfr.py`

**Interfaces:**
- Produces:
  - `section_refs(text: str, own: str) -> set[str]`
  - `parse_part(xml_path: Path) -> list[Section]`
  - `stub_sections(numbers: Iterable[str], toc_path: Path) -> list[Section]`

- [ ] **Step 1: Write the tests:**

```python
def test_section_refs():
    t = "as required by § 195.452(h) and §§ 195.402 and 195.404(a), see § 195.573"
    assert section_refs(t, own="195.573") == {"195.452", "195.402", "195.404"}

@pytest.mark.data
def test_parse_part_195(raw_dir):
    secs = {s.number: s for s in parse_part(config.ECFR_DIR / "part-195.xml")}
    h = sorted(n for n, s in secs.items() if s.subpart == "H")
    assert len(h) == 22 and h[0] == "195.551" and h[-1] == "195.591"
    assert secs["195.573"].subpart_title == "Corrosion Control"
    assert {"195.3", "195.401", "195.402", "195.452", "195.571"} <= set(secs["195.573"].refers_to)
    assert secs["195.452"].title == "Pipeline integrity management in high consequence areas."
    assert not secs["195.452"].stub

@pytest.mark.data
def test_stub_sections(raw_dir):
    (s,) = stub_sections(["199.105"], config.TOC_FILE)
    assert s.stub and s.part == 199 and s.title == "Drug tests required." and s.text is None
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cfr.py -q`. Expected: it fails with an ImportError.

- [ ] **Step 3: Implement.**
  - **`parse_part`** walks `DIV6` elements (the subpart is `N`; its `HEAD` reads `"Subpart H—Corrosion Control"`) and `DIV8` elements (the section number is `N`).
    - A section is live unless its `HEAD` contains `[Reserved]`.
    - The title is the `HEAD` text after the number.
    - The text is the joined plain text of the children other than `HEAD`, `CITA`, `SOURCE`, `AUTH` and `EDNOTE`.
    - `refers_to` is `sorted(section_refs(text, own))`.
  - **`section_refs`** uses the data profile's two patterns:
    - `LIST = §§\s*(<sec>(?:(?:,\s*|\s+)(?:and\s+|or\s+|through\s+|to\s+)?(?:§\s*)?<sec>)*)`
    - `ONE = §\s*(\d{2,3}\.\d+[a-z]?)`

    Here `<sec>` is `\d{2,3}\.\d+[a-z]?(?:\([a-zA-Z0-9]+\))*`. Collect the section numbers, without paragraphs, and drop `own`. Ranges are not expanded.
  - **`stub_sections`** walks the outline JSON. Nodes have `type == "section"`, `identifier`, `label_description` and `reserved`. Unknown numbers are skipped.

- [ ] **Step 4: Run** the tests again. Expected: PASS.

- [ ] **Step 5: Commit (after the go-ahead).**

---

### Task 7: Ontology, RDF, the significance rule and the SHACL gate

**Files:**
- Create: `ontology/phmsa-kg.ttl`, `ontology/shapes/core.ttl` and `ontology/shapes/significance.ttl`
- Create: `src/phmsa_kg/facts/rdf.py`, `src/phmsa_kg/validate/__init__.py` and `src/phmsa_kg/validate/gate.py`
- Test: `tests/test_rdf_gate.py`

**Interfaces:**
- Consumes `FactSet` (Task 3).
- Produces:
  - `to_graph(facts: FactSet) -> rdflib.Graph`
  - `apply_rules(data: Graph, rules_path: Path) -> Graph`, returning the data plus the inferred triples, using `pyshacl.shacl_rules(..., advanced=True)`
  - `run_gate(data: Graph, shapes_path: Path) -> str`, returning the report text
  - `class GateFailed(Exception)`, with a `report` attribute
  - `significance(graph: Graph) -> dict[str, list[str]]`, mapping each incident IRI to its sorted reasons

**Vocabulary** (the `kg:` prefix is `config.ONT`):

| Kind | Terms |
|---|---|
| Classes | `kg:Operator`, `kg:Incident`, `kg:HazardousLiquidIncident` (a subclass of `kg:Incident`), `kg:EnforcementCase`, `kg:AllegedViolation`, `kg:Section`, `kg:DecadeMileage` |
| Concepts | Causes and categories are `skos:Concept`s in schemes `scheme_iri("cause")` and `scheme_iri("violation-category")`, with `skos:prefLabel`, `skos:broader`, `skos:inScheme`, and `skos:topConceptOf` on top concepts |
| Object properties | `kg:reportedBy`, `kg:hasCause`, `kg:againstOperator`, `kg:names`, `kg:alleges`, `kg:cites`, `kg:inCategory`, `kg:refersTo`, `kg:forOperator` |
| Data properties | `kg:date` and `kg:opened` (`xsd:date`); `kg:state`, `kg:system`, `kg:caseType`, `kg:citationAsWritten`, `kg:paragraph`, `kg:sectionNumber`, `kg:subpart` and `kg:subpartTitle` (strings); `kg:part` and `kg:year` (`xsd:integer`); `kg:onLinePipe`, `kg:highlyVolatileLiquid`, `kg:fire`, `kg:explosion`, `kg:stub` and `kg:phmsaSignificantFlag` (`xsd:boolean`); `kg:fatalities` and `kg:injuries` (`xsd:integer`); `kg:costIn1984Dollars`, `kg:barrelsReleased` and `kg:miles` (`xsd:decimal`) |
| Rule outputs | `kg:significant` (`xsd:boolean`) and `kg:significanceReason` (string) |

Names and titles use `rdfs:label`.

**Significance rule:** exact copy from the spec's rule. It agrees with PHMSA's flag on all 8,062 incidents. `significance.ttl` has one `sh:NodeShape` targeting `kg:Incident`, with four `sh:SPARQLRule`s. Each rule CONSTRUCTs `?this kg:significant true ; kg:significanceReason "<reason>"`, using these reason strings:

| Reason string | Condition |
|---|---|
| `"fatality or injury"` | `kg:fatalities > 0` or `kg:injuries > 0` |
| `"cost of at least $50,000 in 1984 dollars"` | `kg:costIn1984Dollars >= 50000` |
| `"at least 5 barrels of a highly volatile liquid"` / `"at least 50 barrels of another liquid"` | `?this a kg:HazardousLiquidIncident`, `kg:barrelsReleased` at or above 5 when `kg:highlyVolatileLiquid true`, otherwise at or above 50 |
| `"unintentional fire or explosion"` | `?this a kg:HazardousLiquidIncident`, and `kg:fire true` or `kg:explosion true` |

No rule may mention `kg:phmsaSignificantFlag`.

**Core shapes** (`core.ttl`):

| Shape targets | Constraints |
|---|---|
| `kg:Incident` | `kg:reportedBy` exactly 1, of class `kg:Operator`; `kg:date` exactly 1, `xsd:date`; `kg:hasCause` exactly 1 |
| `kg:EnforcementCase` | `kg:againstOperator` exactly 1; `kg:opened` exactly 1, `xsd:date` |
| `kg:AllegedViolation` | `kg:citationAsWritten` exactly 1; `kg:cites` at most 1, of class `kg:Section` |
| `kg:DecadeMileage` | `kg:forOperator`, `kg:year` and `kg:state` exactly 1 each; `kg:miles` exactly 1, `xsd:decimal`, at least 0 |
| `kg:Section` | `kg:sectionNumber` exactly 1; `rdfs:label` exactly 1 |

- [ ] **Step 1: Write the tests.** First add three things to `tests/conftest.py`:
  - **The constants** `RULES = Path("ontology/shapes/significance.ttl")`, `SHAPES = Path("ontology/shapes/core.ttl")` and `MAPPING = yaml.safe_load(open("ontology/mapping/neo4j.yaml"))`.
  - **A `tiny_facts` fixture.** It builds a `FactSet` with operator `11169` and the two cause concepts for `MATERIAL FAILURE OF PIPE OR WELD` / `ENVIRONMENTAL CRACKING-RELATED`. It has two incidents:
    - **Marshall:** `hl/20100181`, dated 2010-07-25 in MI, on line pipe. Cost 459905574.85 and 20082 barrels; not HVL, no fire or explosion; 0 fatalities and 0 injuries; flag `True`.
    - **A small one:** `hl/20990001`, dated 2020-01-01 in TX, on line pipe, with the same cause. Cost 1000.0 and 1.0 barrel; not HVL, no fire or explosion; 0 fatalities and 0 injuries; flag `False`.

  Then write the tests:

```python
def test_marshall_reasons_and_gate(tiny_facts):            # Marshall's values: cost 459905574.85, 20082 bbl crude
    g = apply_rules(to_graph(tiny_facts), RULES)
    assert significance(g)[incident_iri("hl", "20100181")] == [
        "at least 50 barrels of another liquid", "cost of at least $50,000 in 1984 dollars"]
    run_gate(g, SHAPES)                                     # conforms: no exception

def test_gate_fails_without_operator(tiny_facts):
    g = to_graph(tiny_facts)
    g.remove((URIRef(incident_iri("hl", "20100181")), KG.reportedBy, None))
    with pytest.raises(GateFailed):
        run_gate(g, SHAPES)

def test_rule_ignores_answer_key(tiny_facts):
    flipped = tiny_facts.model_copy(deep=True)
    for i in flipped.incidents:
        i.phmsa_significant_flag = not i.phmsa_significant_flag
    assert significance(apply_rules(to_graph(flipped), RULES)) == significance(apply_rules(to_graph(tiny_facts), RULES))

@pytest.mark.data
def test_rule_matches_phmsa_on_slice(raw_dir):
    incidents, operators, causes = read_incidents(config.INCIDENT_FILE, config.SLICE_OPERATORS)
    sig = significance(apply_rules(to_graph(FactSet(operators=operators, causes=causes, incidents=incidents)), RULES))
    assert {i.iri for i in incidents if i.phmsa_significant_flag} == set(sig)       # 263 of 263
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_rdf_gate.py -q`. Expected: it fails with an ImportError.

- [ ] **Step 3: Write the three Turtle files** to the tables above. The ontology gives every term an `rdfs:label` and an `rdfs:comment`.

- [ ] **Step 4: Implement `rdf.py` and `gate.py`.**
  - Every incident is typed both `kg:Incident` and `kg:HazardousLiquidIncident`.
  - An alleged violation gets `kg:cites` only when its section number exists among `facts.sections`.

- [ ] **Step 5: Run** the tests again. Expected: PASS.

- [ ] **Step 6: Commit (after the go-ahead).**

---

### Task 8: Neo4j rows and loading

**Files:**
- Create: `ontology/mapping/neo4j.yaml`, `src/phmsa_kg/load/__init__.py` and `src/phmsa_kg/load/neo4j_loader.py`
- Test: `tests/test_neo4j_loader.py`

**Interfaces:**
- Consumes `FactSet`, and `significance()` output.
- Produces:
  - `to_rows(facts: FactSet, significance: dict[str, list[str]], mapping: dict) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]`. It returns nodes by label, each with an `iri` and scalar properties (an incident also carries `significant: bool` and `significance_reasons: list[str]`), and relationships by type, each a `{"from": iri, "to": iri}`.
  - `load(nodes, rels, driver) -> dict[str, int]`, returning the node count per label, read back from the database.

**The mapping** (`neo4j.yaml`):

| Kind | Mapping |
|---|---|
| Labels | `Operator`, `Incident`, `Cause`, `ViolationCategory`, `EnforcementCase`, `AllegedViolation`, `Section`, `Mileage` |
| Relationships | `reportedBy` → `REPORTED_BY`, `hasCause` → `HAS_CAUSE`, `broader` → `BROADER`, `againstOperator` → `AGAINST`, `names` → `NAMES`, `alleges` → `ALLEGES`, `cites` → `CITES`, `inCategory` → `IN_CATEGORY`, `refersTo` → `REFERS_TO`, `forOperator` → `FOR_OPERATOR` |

- [ ] **Step 1: Write the tests:**

```python
def test_rows(tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    assert {r["from"] for r in rels["REPORTED_BY"]} == {i.iri for i in tiny_facts.incidents}

@pytest.mark.neo4j
def test_load_is_idempotent(neo4j_driver, tiny_facts):
    nodes, rels = to_rows(tiny_facts, {}, MAPPING)
    first = load(nodes, rels, neo4j_driver); second = load(nodes, rels, neo4j_driver)
    assert first == second and first["Incident"] == len(tiny_facts.incidents)
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_neo4j_loader.py -q`. Expected: it fails with an ImportError, or the neo4j test is skipped.

- [ ] **Step 3: Implement.**
  - `load` first creates `CREATE CONSTRAINT IF NOT EXISTS FOR (n:<Label>) REQUIRE n.iri IS UNIQUE` for each label.
  - Nodes go in with `UNWIND $rows AS row MERGE (n:<Label> {iri: row.iri}) SET n += row`, in batches of 1,000.
  - Relationships go in with `MATCH` on both ends by `iri`, then `MERGE (a)-[:<TYPE>]->(b)`.
  - The `neo4j_driver` fixture wipes the database before each test with `MATCH (n) DETACH DELETE n`. It only ever runs against the local Docker database.

- [ ] **Step 4: Run** `make up`, then the tests. Expected: PASS.

- [ ] **Step 5: Commit (after the go-ahead).**

---

### Task 9: The slice build, CQ1 to CQ3, and the CLI

**Files:**
- Create: `src/phmsa_kg/build.py`, `src/phmsa_kg/ask.py` and `src/phmsa_kg/cli.py`
- Create: `queries/cq1.sparql`, `queries/cq2.sparql`, `queries/cq3.sparql` and `queries/cq3.cypher`
- Test: `tests/test_slice.py`
- Modify: `README.md`, adding a short "Try the slice" section (commands only)

**Interfaces:**
- Consumes everything above.
- Produces:
  - `BuildResult(build_id: str, out_dir: Path, counts: dict[str, int], neo4j_loaded: bool)`
  - `build_slice(raw_dir: Path = RAW_DIR, build_dir: Path = BUILD_DIR, operators=SLICE_OPERATORS, load_neo4j: bool = True) -> BuildResult`. It writes `facts.ttl`, `gate-report.txt` and `counts.json` to `build_dir/<build_id>/`, with `build_id = "slice-" + UTC %Y%m%dT%H%M%SZ`. It also updates `build_dir/latest.txt`.
  - `latest_graph(build_dir: Path = BUILD_DIR) -> Graph`
  - `ask(cq: str, graph: Graph, incident: str | None = None) -> list[dict]`
  - `ask_neo4j_cq3(driver) -> list[dict]`
  - the CLI: `phmsa-kg slice [--no-neo4j]` and `phmsa-kg ask {cq1,cq2,cq3} [--incident hl/20100181] [--store rdf|neo4j]`, which prints a table

**The build** joins Tasks 3 to 8:
1. Read the incidents, cases and mileage.
2. Parse Parts 192 and 195.
3. Stub every cited or referenced section number that isn't parsed.
4. Assemble the `FactSet`.
5. Run `to_graph`, then `apply_rules`, then `run_gate`, then write the outputs.
6. Load Neo4j if it's reachable.

**The queries:**

| Query | What it returns |
|---|---|
| CQ1 | Every live Part 195 section with `kg:subpart "H"`, and each section it `kg:refersTo`, ordered by number |
| CQ2 | For one incident: `kg:significant`, every `kg:significanceReason`, and `kg:phmsaSignificantFlag` for comparison |
| CQ3 | Sections cited by alleged violations of cases that `kg:names` an incident whose cause is `skos:broader*` `cause_iri("CORROSION FAILURE")`, counted and sorted by count, descending, then by number |

`cq3.cypher` returns the same pairs from Neo4j. It follows `(c:EnforcementCase)-[:NAMES]->(:Incident)-[:HAS_CAUSE]->(:Cause)-[:BROADER*0..]->(:Cause {iri: $corrosion})`, then `(c)-[:ALLEGES]->(:AllegedViolation)-[:CITES]->(s:Section)`, and counts each alleged violation once.

**Row keys.** `ask` returns one dict per result row, keyed by the query's variable names, with literals converted through `.toPython()`:
- CQ1: `number`, `title`, `refers_to`
- CQ2: `significant`, `reason`, `phmsa_flag`
- CQ3: `number`, `title`, `count`

`BuildResult.counts` has the keys `operators`, `incidents`, `cases`, `alleged_violations`, `sections`, `stubs`, `mileage` and `triples`.

- [ ] **Step 1: Write the tests:**

```python
@pytest.mark.data
def test_slice_answers(raw_dir, tmp_path):
    r = build_slice(build_dir=tmp_path, load_neo4j=False)
    assert r.counts["incidents"] == 803 and r.counts["cases"] == 146 and r.counts["alleged_violations"] == 452
    assert r.counts["mileage"] == 554 and not r.neo4j_loaded
    g = latest_graph(tmp_path)
    cq1 = ask("cq1", g)
    assert len({row["number"] for row in cq1}) == 22
    assert {"number": "195.573", "refers_to": "195.452"} in [{k: row[k] for k in ("number", "refers_to")} for row in cq1]
    cq2 = ask("cq2", g, incident="hl/20100181")
    assert cq2[0]["significant"] is True and cq2[0]["phmsa_flag"] is True
    assert {row["reason"] for row in cq2} == {"at least 50 barrels of another liquid", "cost of at least $50,000 in 1984 dollars"}
    cq3 = ask("cq3", g)
    assert (cq3[0]["number"], cq3[0]["count"]) == ("195.446", 4)

@pytest.mark.data
def test_build_without_neo4j(raw_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("NEO4J_PASSWORD", "wrong-password-on-purpose")
    r = build_slice(build_dir=tmp_path, load_neo4j=True)
    assert not r.neo4j_loaded and (r.out_dir / "facts.ttl").exists()

@pytest.mark.neo4j
def test_cq3_same_in_neo4j(raw_dir, tmp_path, neo4j_driver):
    build_slice(build_dir=tmp_path, load_neo4j=True)
    assert [(r["number"], r["count"]) for r in ask_neo4j_cq3(neo4j_driver)][:1] == [("195.446", 4)]
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_slice.py -q`. Expected: it fails with an ImportError.

- [ ] **Step 3: Implement** the build, `ask`, the CLI and the four query files to the interfaces above. `ask` binds `$incident` to `incident_iri(*incident.split("/"))`.

- [ ] **Step 4: Run** `make test`. Expected: every test passes. Neo4j tests pass while the database is running, and are skipped otherwise.

- [ ] **Step 5: Run the demo:** `make up && make slice && make ask CQ=cq1 && make ask CQ="cq2 --incident hl/20100181" && make ask CQ=cq3 && make ask CQ="cq3 --store neo4j"`. Expected:
  - a build line with the counts, and "SHACL gate: conforms"
  - 22 Subpart H sections
  - Marshall significant, with the two reasons
  - §195.446 first, with 4, from both stores

- [ ] **Step 6: Commit (after the go-ahead).**

---

## Not in this milestone

These belong to later milestones (spec section 10):
- GraphDB and its MCP server
- paragraphs, defined terms and section versions
- gas incidents, and material mileage
- link checks
- narratives
- the OWL significance class in Protégé
- analytics, agents and the app
