# Plan 2a: All the Data, Loaded and Checked

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Load every source at full scale into both stores, with every gate passing. That means all 8,062 incidents, all 5,089 cases and their 17,852 alleged violations, both mileage measures, and 49 CFR Parts 191, 192 and 195 with paragraphs, defined terms and dated versions.

**Architecture:**
- **A new snapshot, `data-2026-11`,** built by maintainer tools from `data-2026-10`. It adds Part 191, the earlier rule wording, a sample of final orders, and narratives with names removed. It is published only after the maintainer's OK.
- **`phmsa-kg build`** needs no database. It runs these steps in order:
  1. check the snapshot's checksums
  2. read every source into typed facts
  3. apply the SHACL-AF rules
  4. run the SHACL gate, the significance check and the link checks
  5. write one N-Triples file per named graph, the Neo4j node and relationship files, and a build report
- **`phmsa-kg load`** loads Neo4j, and GraphDB when its license key is present, then reconciles the counts.
- **`phmsa-kg verify`** recomputes the answers from the raw files, with code that shares nothing with the pipeline.

**Tech Stack:**
- Python 3.12, with pandas, openpyxl, rdflib, pyshacl, Pydantic v2, the `neo4j` driver and PyYAML
- pypdf, for the snapshot tools only
- mypy, pytest and ruff
- Docker Compose, with `neo4j:5.26-community` and `ontotext/graphdb:11.5.2`

**Spec:** [`docs/design/design-spec.md`](design-spec.md), approved 2026-10-25. This plan covers the data half of the "Core complete" milestone (section 10):
- step 3, the full core pipeline
- the parts of step 1 the slice left open: installing from the lock file, and sample fixtures in CI

Plan 2b follows, with the analytics, the backtest (test 1), the narrative pilot (test 2) and CQ4 to CQ7.

**Branch and timing:** the work stays on branch `slice-1`, at the maintainer's choice. The target is about Nov 3, leaving plan 2b until Nov 9.

## Global Constraints

- **IRIs:**
  - The base is `https://hemanthrayuduu.github.io/phmsa-knowledge-graph/`. Ontology terms live under `…/ontology#`, instances under `…/id/`, and named graphs under `…/graph/` (D19).
  - Incident IRIs keep `hl` or `gt` for the file they come from.
  - Mileage IRIs carry the system: `hl`, `gt`, `gg-a`, `gg-b`, `gg-c` or `gg-offshore` (spec 5.2).
- **`SIGNIFICANT` is an answer key only (D20).** It is stored as `kg:phmsaSignificantFlag`. No rule or feature reads it. Only two pieces of code read it, both as the answer key: the significance agreement check (Task 7) and the independent verification (Task 18).
- **No LLM calls and no web reads in the build (D35, spec 5.1).** Only the snapshot tools in Tasks 3 to 5 use the network, and only for the eCFR API and PHMSA's document server.
- **Nothing writes to `data/raw/`, except `phmsa-kg snapshot install`.** Builds write to `data/build/<build-id>/`. The snapshot tools write to `data/staging/<tag>/`, which is gitignored.
- **Privacy (spec 5.6, D45):**
  - Contact details and narrative names never reach the facts, the stores, the repository or a release.
  - The name review list lives in `private/`.
  - The readers stop the build if a contact column holds anything.
- **Memory on the 8 GB laptop (D37, R6):**
  - `phmsa-kg build` needs no database, so the databases can be stopped while it runs.
  - Neo4j gets heap 1G and page cache 512M. GraphDB gets a 1.5G heap.
  - The SHACL gate validates the graph in place, without copying it.
- **Numbers:** a number from a source file becomes a `Decimal` from its text, or `Decimal(repr(x))` for a float cell, before any arithmetic. This removes float noise such as `180.38199999999998`.
- **XML:** files from the snapshot or the web are parsed with `defusedxml.ElementTree`, which refuses external entities and entity expansion. Tests may still build small elements with the standard library.
- **Secrets:**
  - These are never committed: `.env` (`NEO4J_PASSWORD`, `GRAPHDB_ADMIN_PASSWORD`, `GRAPHDB_READER_PASSWORD`) and `secrets/graphdb.license`.
  - Services publish their ports on `127.0.0.1` only.
- **Tests:**
  - Markers: `data` needs `data/raw/`. `neo4j` needs a running Neo4j. `graphdb` needs GraphDB and its license.
  - Unit tests and fixture tests run in CI.
  - `neo4j` tests clear the local database, so run `make slice` afterwards.
- **Commits:** only on `slice-1`, with the maintainer's go-ahead for this plan. Nothing is pushed.
- **Committed files present the project as a standalone open-source project.**

## Decisions this plan makes

These are the spec's "left to the builder" items (section 8), plus facts about the data that the plan settles:

| Topic | Decision | Why |
|---|---|---|
| Organization terms | `kg:Operator` is declared a subclass of `schema:Organization` and of FIBO's `LegalEntity` (`https://spec.edmcouncil.org/fibo/ontology/BE/LegalEntities/LegalPersons/LegalEntity`). Neither ontology is imported. There is no Open Energy Ontology alignment yet | Either vocabulary can query operators, at no import cost. The ontology has no pipeline-asset class for the Open Energy Ontology to align with |
| GraphDB rule set | RDFS-Plus (optimized) | Subclass and subproperty inference is all the rules graph uses. Numeric rules run in the pipeline |
| Final-order sample | 30 orders, spread across PHMSA regions in proportion | Hand-labeling for test 5 costs about 5 minutes per order, which fits the 2–3 hour budget (spec 6.4) |
| Names in narratives | Find each honorific followed by a name (`MR`, `MRS`, `MS`, `MISS` or `DR`, then a capitalized word). The builder reviews the candidates once, the maintainer confirms when approving the release, and the reviewed spans become `[NAME]` | Matches the spec's method (5.1). Today's files give 86 candidates in 62 narratives. Some are false, for example "DR" meaning drive, which is why the list is reviewed |
| Final-order text | The snapshot stores each order's text, extracted from PHMSA's `_text.pdf`, with the same name scrub. A manifest lists each source URL and the PDF's SHA-256 | Downstream code reads only text, and no unscrubbed document is published |
| Mileage, decade measure | Annual-report Part I for liquids and Part J for gas. One record per system, operator, year and state with miles above zero, holding the total miles, the onshore miles, and onshore miles in 11 decade buckets. Liquids' pre-1920, 1920s and 1930s fold into pre-1940 | Gas reports start at pre-1940. Per-mile rates use onshore line pipe only (D21) |
| Mileage, material measure | Part D in both systems, per operator, system and year: total, onshore, and onshore miles in 9 material buckets | Part P (material by state) only fills in recent years. Part D covers 2010–2025, as the spec's "material by company" says |
| Gathering systems | Gas gathering incidents take their type from `PIPELINE_FUNCTION` (Type A, B, C or offshore gathering). Mileage takes it from the per-type columns | Spec D26 and D38. The type counts match the spec: Types A and B have 30 incidents together, and Type C appears only from 2022 |
| Section versions | One version per section and date. The version lists repeat a date when PHMSA re-issued a version; only one of the repeated entries is substantive. Appendices aren't modeled | 730 versions for Part 192, 342 for Part 195 and 91 for Part 191 |
| RDF output | One N-Triples file per named graph. GraphDB loads every graph except mileage | Spec 5.4's store table: mileage lives in Neo4j only |
| Significance rules | Run each SHACL-AF rule once over the whole graph, with `$this` as a variable. This is checked against pyshacl's own engine | pyshacl takes about 23 ms per incident (18.4 s for the slice's 803). One query per rule avoids that and keeps the rule file (D14) |
| CI | Install from `requirements.lock`, then ruff, mypy, and the unit and fixture tests. The fixtures cover operators 11169 (Enbridge, liquids) and 31604 (Equitrans Midstream, gas transmission and gathering) | Spec section 8: lint, type checks and unit tests on fixtures that keep the joins intact |

## Review Focus

1. **Mileage rows that don't fit:**
   - a state name that doesn't map
   - a report number repeated within a year, as when a supplement ships beside its original
   - a Type C gathering column missing before 2022

   Each is quarantined with a reason, never dropped silently or double-counted. Pinned in Task 10 by `test_mileage_rows_that_dont_fit`.
2. **Citations written loosely:** examples are `195.452 (h)`, `§195.452(h)`, `195.452(h)(2)(z)` (no such paragraph), `49 U.S.C. 60118` and `Part 192`. Each still becomes an alleged violation that keeps its text. It links to the deepest paragraph that exists, then the section, then nothing. Unparsed tokens are listed in the build report. Pinned in Task 12 by `test_loose_citations`.
3. **Cases and rules out of step in time:** a case opened before the eCFR history whose section changed since, a citation to a section removed since, or a case older than the section it cites. Each gets no version link and `wordingMayDiffer`, never a wrong version. Pinned in Task 14 by `test_version_edges`.
4. **Incidents without a ranking unit:** storage incidents, gathering incidents with no pipeline function, offshore incidents, and incidents in 2026, before any 2026 report exists. None of them crashes. The 2026 incidents use the 2025 reports, the rest have no mileage link, and all are counted in the link report. Pinned in Task 10 by `test_incidents_without_a_unit`.
5. **Building or loading on top of an earlier run:**
   - A build that fails a gate leaves `latest.txt` on the last good build.
   - A load fully replaces both stores, keeps `Investigation` nodes, and refuses a foreign database.

   Pinned by `test_failed_build_keeps_latest` (Task 15) and `test_clear_keeps_investigations` (Task 16).

## File map

```text
src/phmsa_kg/
  snapshot/  verify.py · http.py · stage.py · ecfr.py · orders.py · scrub.py · release.py · fixtures.py   (Tasks 2–5, 18)
  ingest/    incidents.py · enforcement.py · mileage.py · operators.py · manufacturers.py · columns.py  (Tasks 8–11)
  cfr/       parse.py · paragraphs.py · terms.py · versions.py                                          (Tasks 12–14)
  facts/     models.py · rdf.py · provenance.py                                                         (Tasks 6, 8–14)
  validate/  gate.py · links.py                                                                         (Tasks 7, 15)
  load/      neo4j_loader.py · graphdb.py · reconcile.py                                                (Tasks 16, 17)
  build.py · report.py · verify.py · ask.py · cli.py · config.py · ids.py
ontology/    phmsa-kg.ttl · shapes/core.ttl · shapes/significance.ttl · mapping/neo4j.yaml · graphdb/repository.ttl
data/        SHA256SUMS · snapshot.json · link-baselines.json · lookups/manufacturers.csv · README.md
tests/       one test file per module, plus fixtures/data/ (generated, Task 18)
```

Each task that adds an entity also adds its ontology terms, its SHACL shape, its Neo4j mapping and its RDF and Neo4j serialization. That keeps every task testable end to end.

---

### Task 1: Install from the lock, type checks in CI, and a Compose-style `.env`

**Files:**
- Modify: `pyproject.toml`
  - floors set to the locked versions: `pandas>=3.1`, `openpyxl>=3.1.5`, `rdflib>=7.6`, `pyshacl>=0.40`, `pydantic>=2.14`, `neo4j>=6.4`, `pyyaml>=6.0.3`
  - a new runtime dependency, `defusedxml`
  - `dev` adds `mypy` and `types-PyYAML`, and the new extra `snapshot` holds `pypdf`. Each new floor is the version `make lock` resolves
  - the marker `graphdb: needs GraphDB with its license key (make up)`
  - `[tool.mypy]`: `python_version = "3.12"`, `files = ["src"]`, `ignore_missing_imports = true`
- Modify: `Makefile`
  - `setup` installs from the lock: `pip install -r requirements.lock`, then `pip install --no-deps -e .`
  - `lock` builds a throwaway venv, installs `.[dev,snapshot]` and runs `pip freeze --exclude-editable > requirements.lock`
  - `typecheck` runs `.venv/bin/mypy`
  - `test-fast` runs `pytest -m "not data and not neo4j and not graphdb"`
- Modify: `.github/workflows/ci.yml`: install from the lock, then `ruff check src tests`, `mypy`, and `pytest -m "not data and not neo4j and not graphdb"`
- Modify: `src/phmsa_kg/config.py` (`_dotenv`)
- Test: `tests/test_config.py`

**Interfaces:**
- Produces `_dotenv(path: Path) -> dict[str, str]`, following Docker Compose's rules:
  - an optional `export ` prefix
  - a value in matching single or double quotes keeps everything inside, including `#`
  - an unquoted value ends at ` #`
  - surrounding spaces are trimmed

- [ ] **Step 1: Write the tests:**

```python
def test_dotenv_reads_values_like_compose(tmp_path):
    (tmp_path / ".env").write_text('A="se cret # kept"\nB=\'single\'\nC=plain  # a comment\nexport D=exported\n# E=off\n')
    assert config._dotenv(tmp_path / ".env") == {"A": "se cret # kept", "B": "single", "C": "plain", "D": "exported"}

def test_lock_pins_every_dependency():
    project = tomllib.loads((config.ROOT / "pyproject.toml").read_text())["project"]
    wanted = project["dependencies"] + project["optional-dependencies"]["dev"] + project["optional-dependencies"]["snapshot"]
    name = lambda spec: re.split(r"[<>=\[ ;]", spec)[0].lower().replace("_", "-")
    locked = {name(line) for line in (config.ROOT / "requirements.lock").read_text().splitlines() if "==" in line}
    assert {name(spec) for spec in wanted} <= locked
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_config.py -q`. Expected: both fail. `A` keeps its quotes, and the extra `snapshot` doesn't exist yet.
- [ ] **Step 3: Implement** the `_dotenv` rules and the `pyproject.toml` changes, then run `make lock`, and update the `Makefile` and CI.
- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_config.py -q && make typecheck && .venv/bin/ruff check src tests`. Expected: the tests pass, and mypy prints `Success: no issues found`. Fix any type errors it reports in `src/`.
- [ ] **Step 5: Commit:** "Install from the lock file, type-check in CI, and read .env the way Compose does".

---

### Task 2: Check the snapshot before reading it, and record it in every build

**Files:**
- Create: `src/phmsa_kg/snapshot/__init__.py`, `src/phmsa_kg/snapshot/verify.py`
- Create: `data/snapshot.json`, for `data-2026-10`:

```json
{"tag": "data-2026-10",
 "sources": {
  "phmsa-incidents": {"as_of": "2026-08-31", "paths": ["raw/PHMSA_Pipeline_Safety_Flagged_Incidents/"]},
  "phmsa-enforcement": {"as_of": "2026-10-02", "paths": ["raw/PHMSA Pipeline Enforcement Raw Data.txt", "raw/Enforcement Data Dictionary.pdf"]},
  "phmsa-annual-reports": {"as_of": "2026-10-05", "paths": ["raw/annual_hazardous_liquid_2010_present/", "raw/annual_gas_transmission_gathering_2010_present/"]},
  "ecfr": {"as_of": "2026-10-01", "paths": ["raw/ecfr_title49_parts_192_195_2026-10-01/", "raw/ecfr_title49_structure_2026-10-01/"]}}}
```

- Modify: `src/phmsa_kg/config.py`: add `DATA_DIR = ROOT / "data"` and `STAGING_DIR = DATA_DIR / "staging"`. `RAW_DIR` becomes `DATA_DIR / "raw"`. Add `BUILD_SOURCES = ("phmsa-incidents", "phmsa-enforcement", "phmsa-annual-reports", "ecfr")`.
- Modify: `src/phmsa_kg/build.py`: verify before reading anything, and write `build.json`. `build_slice` takes `data_dir: Path = config.DATA_DIR`, and its raw directory is `data_dir / "raw"`.
- Modify: `.gitignore`: add `data/staging/`
- Test: `tests/test_snapshot_verify.py`

**Interfaces:**
- `Source(BaseModel)`: `as_of: date` and `paths: list[str]`. `Snapshot(BaseModel)`: `tag: str` and `sources: dict[str, Source]`.
- `load_snapshot(data_dir: Path = config.DATA_DIR) -> Snapshot` reads `data_dir / "snapshot.json"`.
- `SnapshotMismatch(Exception)` carries `.problems: list[str]`, listed in its message.
- `verify_snapshot(data_dir: Path, sources: Iterable[str]) -> Snapshot`:
  - every `SHA256SUMS` entry under those sources' paths must exist and match
  - each source must have at least one entry
  - problems read `"<path>: checksum differs"`, `"<path>: missing"` and `"<source>: no files listed"`, in `SHA256SUMS` order and then source order
- `code_commit() -> str` returns `git rev-parse HEAD`, with `-dirty` added when tracked files have changes, or `"unknown"` outside git.
- `build.json` holds `{"build_id", "snapshot", "code_commit", "started", "finished", "operators"}`. `operators` is `"all"` or the list of operator IDs.

- [ ] **Step 1: Write the tests:**

```python
def test_verify_names_each_problem(tmp_path):
    raw = tmp_path / "raw"; raw.mkdir()
    (raw / "a.txt").write_text("a"); (raw / "b.txt").write_text("changed")
    sha = lambda text: hashlib.sha256(text.encode()).hexdigest()
    (tmp_path / "SHA256SUMS").write_text(f"{sha('a')}  raw/a.txt\n{sha('b')}  raw/b.txt\n{sha('c')}  raw/c.txt\n")
    (tmp_path / "snapshot.json").write_text(json.dumps({"tag": "t", "sources": {
        "one": {"as_of": "2026-01-01", "paths": ["raw/a.txt"]},
        "two": {"as_of": "2026-01-01", "paths": ["raw/b.txt", "raw/c.txt"]},
        "three": {"as_of": "2026-01-01", "paths": ["raw/d/"]}}}))
    assert verify_snapshot(tmp_path, ["one"]).tag == "t"
    with pytest.raises(SnapshotMismatch) as failure:
        verify_snapshot(tmp_path, ["one", "two", "three"])
    assert failure.value.problems == ["raw/b.txt: checksum differs", "raw/c.txt: missing", "three: no files listed"]

def test_build_stops_before_reading_an_unverified_snapshot(tmp_path):
    shutil.copy(config.DATA_DIR / "snapshot.json", tmp_path); (tmp_path / "SHA256SUMS").write_text("")
    with pytest.raises(SnapshotMismatch):
        build_slice(data_dir=tmp_path, build_dir=tmp_path / "build", load_neo4j=False)
    assert not (tmp_path / "build").exists()

@pytest.mark.data
def test_current_snapshot_verifies(raw_dir):
    assert verify_snapshot(config.DATA_DIR, config.BUILD_SOURCES).tag.startswith("data-")
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_snapshot_verify.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement** verification, `code_commit()`, and the call at the top of `build_slice`. Write `build.json` beside `counts.json`.
- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_snapshot_verify.py tests/test_slice.py -q`. Expected: PASS.
- [ ] **Step 5: Commit:** "Check every snapshot file against SHA256SUMS before a build reads it".

---

### Task 3: Stage the next snapshot, and fetch Part 191 and the earlier rule wording

**Files:**
- Create: `src/phmsa_kg/snapshot/http.py`, `src/phmsa_kg/snapshot/stage.py`, `src/phmsa_kg/snapshot/ecfr.py`
- Modify: `src/phmsa_kg/cli.py`: add `phmsa-kg snapshot stage TAG` and `phmsa-kg snapshot fetch-ecfr TAG`
- Test: `tests/test_snapshot_ecfr.py`

**Interfaces:**
- `http_get(url: str, tries: int = 4) -> bytes`:
  - sends User-Agent `phmsa-knowledge-graph snapshot tool` and accepts gzip
  - waits 1 s between requests, and backs off exponentially on 429 and 5xx
  - raises `FetchFailed(url, status)` for anything else
- `stage(tag: str, data_dir: Path = config.DATA_DIR, staging: Path = config.STAGING_DIR) -> Path` verifies every file in `data/SHA256SUMS` and copies it to `staging/<tag>/raw/…`. It returns `staging/<tag>`.
- `ECFR_API = "https://www.ecfr.gov/api/versioner/v1"`
- `section_dates(versions: dict) -> list[str]` returns the distinct `date` values of the `content_versions` entries whose `type` is `"section"`, sorted.
- `fetch_ecfr(raw: Path, edition: str = "2026-10-01", get: Callable[[str], bytes] = http_get) -> dict[str, int]` writes, under `raw`:
  - `ecfr_title49_part_191_2026-10-01/part-191.xml`, from `{ECFR_API}/full/{edition}/title-49.xml?part=191`
  - `ecfr_title49_part_191_2026-10-01/versions-191.json`, from `{ECFR_API}/versions/title-49.json?part=191&issue_date%5Blte%5D={edition}`
  - `ecfr_title49_versions/part-{p}/{date}.xml` for Parts 191, 192 and 195 and every date in `section_dates`, from `{ECFR_API}/full/{date}/title-49.xml?part={p}`

  A file already present and non-empty is kept, so a rerun resumes. The result is the number of dates per part.

- [ ] **Step 1: Write the tests:**

```python
def test_section_dates_skip_appendices():
    versions = {"content_versions": [{"type": "section", "date": "2019-10-01"}, {"type": "appendix", "date": "2018-01-01"},
                                     {"type": "section", "date": "2016-12-19"}, {"type": "section", "date": "2019-10-01"}]}
    assert section_dates(versions) == ["2016-12-19", "2019-10-01"]

def test_fetch_ecfr_downloads_each_dated_part_once(tmp_path):
    asked = []
    def get(url):
        asked.append(url)
        return (json.dumps({"content_versions": [{"type": "section", "date": "2020-01-01"}]}).encode()
                if "/versions/" in url else b"<ECFR/>")
    current = tmp_path / "ecfr_title49_parts_192_195_2026-10-01"; current.mkdir()
    for part in ("192", "195"):
        (current / f"versions-{part}.json").write_text(json.dumps({"content_versions": [{"type": "section", "date": "2021-02-02"}]}))
    assert fetch_ecfr(tmp_path, get=get) == {"191": 1, "192": 1, "195": 1}
    assert f"{ECFR_API}/full/2021-02-02/title-49.xml?part=195" in asked
    assert (tmp_path / "ecfr_title49_versions/part-191/2020-01-01.xml").read_bytes() == b"<ECFR/>"
    asked.clear()
    fetch_ecfr(tmp_path, get=get)
    assert asked == []
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_snapshot_ecfr.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement** the three modules and the two CLI commands.
- [ ] **Step 4: Run** the tests. Expected: PASS. Then run, with the network: `.venv/bin/phmsa-kg snapshot stage data-2026-11 && .venv/bin/phmsa-kg snapshot fetch-ecfr data-2026-11`. Expected:
  - `part 191: 26 dates, part 192: 51, part 195: 32`
  - `data/staging/data-2026-11/raw/ecfr_title49_versions/part-195/2017-01-23.xml` contains `N="195.452"`
- [ ] **Step 5: Commit:** "Fetch Part 191 and every dated version of Parts 191, 192 and 195 for the next snapshot".

---

### Task 4: The final-order sample

**Files:**
- Create: `src/phmsa_kg/snapshot/orders.py`
- Modify: `src/phmsa_kg/cli.py`: add `phmsa-kg snapshot fetch-orders TAG [--size 30]`
- Test: `tests/test_snapshot_orders.py`

**Interfaces:**
- `CASE_PAGE = "https://primis.phmsa.dot.gov/enforcement-data/case/{cpf}"`. The page lists its documents as plain `href`s, under `https://primis.phmsa.dot.gov/enforcement-documents/{cpf}/{cpf}_{type}_{MMDDYYYY}_({id})[_text].pdf`.
- `OrderDoc(BaseModel)`: `cpf`, `doc_type`, `date`, `url`
- `select_sample(cases: pd.DataFrame, size: int = 30) -> list[str]`, which returns a ranked list:
  - **Eligible cases:** `Final_Order_Ind` or `Consent_Order_Ind` is `"Yes"`, and `Cited_Regulations` cites at least one Part 192 or 195 section.
  - **Seats per region:** allocated in proportion to each `Region`'s share of eligible cases, by the largest-remainder method.
  - **Order within a region:** by `sha256(CPF)` hex, so there is no randomness.
  - **Result:** the CPFs that fill the seats first, then each region's remaining CPFs in that same order, which serve as replacements.
- `order_links(case_html: str, cpf: str) -> list[OrderDoc]`:
  - keeps the `_text.pdf` links whose type contains `Final Order` or `Consent Order`
  - sorts them newest first, with a final order ahead of a consent order on the same date
- `pdf_text(data: bytes) -> str` joins pypdf's per-page text with newlines.
- `fetch_orders(raw: Path, cases: pd.DataFrame, size: int = 30, get: Callable[[str], bytes] = http_get, to_text: Callable[[bytes], str] = pdf_text) -> list[OrderDoc]`:
  - walks `select_sample`'s ranking and fetches each case page
  - takes the first `OrderDoc` (the URL is percent-encoded, keeping `:/()`), downloads it, and writes `final_orders_sample/{cpf}.txt`
  - a case without an order document is skipped, and the next CPF from the same region fills its seat
  - writes `final_orders_sample/manifest.csv` with `cpf, doc_type, date, url, sha256_pdf, words`

- [ ] **Step 1: Write the tests:**

```python
def _cases(n_by_region):
    rows = [{"CPF_Number": f"{region[:1]}{i:03d}", "Region": region, "Final_Order_Ind": "Yes", "Consent_Order_Ind": "",
             "Cited_Regulations": "195.402(a)"} for region, n in n_by_region.items() for i in range(n)]
    rows.append({"CPF_Number": "X999", "Region": "Western", "Final_Order_Ind": "", "Consent_Order_Ind": "", "Cited_Regulations": "195.402(a)"})
    rows.append({"CPF_Number": "Y999", "Region": "Western", "Final_Order_Ind": "Yes", "Consent_Order_Ind": "", "Cited_Regulations": "49 U.S.C. 60118"})
    return pd.DataFrame(rows)

def test_sample_is_proportional_and_stable():
    cases = _cases({"Western": 50, "Central": 30, "Eastern": 20})
    sample = select_sample(cases, size=10)[:10]
    assert Counter(cpf[0] for cpf in sample) == {"W": 5, "C": 3, "E": 2}
    assert sample == select_sample(cases, size=10)[:10] and not {"X999", "Y999"} & set(select_sample(cases, size=10))

PAGE = ('<a href="https://primis.phmsa.dot.gov/enforcement-documents/32021059NOPV/32021059NOPV_Closure Letter_08082023_(21-200404)_text.pdf">'
        '<a href="https://primis.phmsa.dot.gov/enforcement-documents/32021059NOPV/32021059NOPV_Final Order_08302022_(21-200404).pdf">'
        '<a href="https://primis.phmsa.dot.gov/enforcement-documents/32021059NOPV/32021059NOPV_Final Order_08302022_(21-200404)_text.pdf">')

def test_order_links_keep_text_copies_of_orders():
    (doc,) = order_links(PAGE, "32021059NOPV")
    assert (doc.doc_type, doc.date, doc.url.endswith("_text.pdf")) == ("Final Order", date(2022, 8, 30), True)

def test_a_case_without_an_order_gives_its_seat_to_the_next(tmp_path):
    cases = _cases({"Western": 3})
    first, second = select_sample(cases, size=1)[:2]
    def get(url):
        if url.endswith(first): return b"<html>no documents</html>"
        if "enforcement-data/case/" in url: return PAGE.replace("32021059NOPV", url.rsplit("/", 1)[1]).encode()
        return b"Item 1: The Notice alleged that Respondent violated 49 C.F.R. 195.402(a)"
    docs = fetch_orders(tmp_path, cases, size=1, get=get, to_text=bytes.decode)
    assert [d.cpf for d in docs] == [second] and (tmp_path / f"final_orders_sample/{second}.txt").exists()
```

  `pdf_text` itself is exercised by the network run in Step 4.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_snapshot_orders.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS. Then run, with the network: `.venv/bin/phmsa-kg snapshot fetch-orders data-2026-11`. Expected:
  - 30 text files, and a manifest with 30 rows
  - every text contains `violat`. Open two of them to check that the "Item N" findings read cleanly
- [ ] **Step 5: Commit:** "Fetch a region-balanced sample of 30 final and consent orders as text".

---

### Task 5: Remove names, write the release files, and install the snapshot

**Files:**
- Create: `src/phmsa_kg/snapshot/scrub.py` and `src/phmsa_kg/snapshot/release.py`
- Modify: `src/phmsa_kg/cli.py`: add these commands
  - `phmsa-kg snapshot scrub TAG --find`, which writes `private/name-review-<tag>.csv`
  - `phmsa-kg snapshot scrub TAG --apply`
  - `phmsa-kg snapshot release TAG`
  - `phmsa-kg snapshot install TAG`
- Modify: `data/README.md` with a `data-2026-11` section: what's new, and how names were removed, alongside the contact-details paragraph
- Modify: `data/SHA256SUMS` and `data/snapshot.json`, written by `install`
- Test: `tests/test_snapshot_scrub.py`, `tests/test_snapshot_release.py`

**Interfaces:**
- `HONORIFIC = re.compile(r"\b(MR|MRS|MS|MISS|DR)\.?\s+[A-Z][A-Za-z'\-]+")`
- `NameHit`: `source` (a file under `raw/`), `key` (the report number or CPF), `match` and `context` (60 characters either side)
- `find_names(records: Iterable[tuple[str, str, str]]) -> list[NameHit]` takes `(source, key, text)` triples.
- `write_review(hits, path)` and `read_review(path) -> dict[tuple[str, str], list[str]]`.
  - The review CSV has columns `source, key, match, context, replace, decision`. `replace` starts as a copy of `match`. The reviewer widens it to the full name where needed, for example `MR. JOHN SMITH`, and sets `decision` to `scrub` or `keep`.
  - `read_review` returns the `replace` spans to scrub, keyed by `(source, key)`.
- `scrub_text(text: str, spans: list[str]) -> str` replaces each span with `[NAME]`.
- `scrub_workbook(src: Path, dst: Path, sheet: str, key_column: str, text_column: str, spans: dict[str, list[str]]) -> int`:
  - rewrites only the shared-string entries, or inline strings, of the narrative cells named by `spans`
  - if a shared string is also used by another cell, it appends a new string and points only the narrative cell at it
  - copies every other zip member byte for byte, in the same order and with the same compression
  - returns the number of cells changed
- `changed_cells(a: Path, b: Path, sheet: str) -> set[str]` compares every cell value with openpyxl.
- `release(stage_dir: Path, tag: str, sources: dict[str, dict]) -> Path` writes into `stage_dir`:
  - `SHA256SUMS` (every file under `raw/`, sorted)
  - `snapshot.json`
  - `phmsa-kg-data-<tag>.zip`: entries sorted, timestamps fixed at 2026-11-01 00:00, deflated

  It returns the zip's path. The sources add Part 191's folder to `ecfr`, plus `ecfr-versions` (as of `2026-10-01`, `raw/ecfr_title49_versions/`) and `final-orders-sample` (the fetch date, `raw/final_orders_sample/`).
- `install(tag: str, staging: Path = config.STAGING_DIR, data_dir: Path = config.DATA_DIR) -> None`:
  - checks the staged files against the staged `SHA256SUMS`
  - copies `raw/` over `data/raw/`
  - copies `SHA256SUMS` and `snapshot.json` into `data/`

  Overwriting is reversible: `data-2026-10` stays downloadable.
- `config.BUILD_SOURCES` gains `"ecfr-versions"`.

- [ ] **Step 1: Write the tests:**

```python
def test_find_then_scrub_reviewed_names():
    text = "SPOKE WITH MR. DOE AND DR SMITH NEAR 12 OAK DR AND MS JONES"
    hits = find_names([("raw/x.xlsx", "20200001", text)])
    assert [h.match for h in hits] == ["MR. DOE", "DR SMITH", "DR AND", "MS JONES"]   # "DR AND" is why the list is reviewed
    assert scrub_text(text, ["MR. DOE", "DR SMITH", "MS JONES"]) == "SPOKE WITH [NAME] AND [NAME] NEAR 12 OAK DR AND [NAME]"

def test_scrub_workbook_changes_only_the_named_cells(tmp_path):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "incidents"
    ws.append(["REPORT_NUMBER", "NARRATIVE", "OTHER"])
    ws.append(["20200001", "CALLED MR. DOE", "SAME"]); ws.append(["20200002", "NO NAMES", "SAME"])
    wb.save(tmp_path / "in.xlsx")
    assert scrub_workbook(tmp_path / "in.xlsx", tmp_path / "out.xlsx", "incidents", "REPORT_NUMBER", "NARRATIVE",
                          {"20200001": ["MR. DOE"]}) == 1
    assert changed_cells(tmp_path / "in.xlsx", tmp_path / "out.xlsx", "incidents") == {"B2"}
    assert openpyxl.load_workbook(tmp_path / "out.xlsx")["incidents"]["B2"].value == "CALLED [NAME]"

def test_release_is_byte_for_byte_reproducible(tmp_path):
    (tmp_path / "raw/a").mkdir(parents=True); (tmp_path / "raw/a/x.txt").write_text("x"); (tmp_path / "raw/b.txt").write_text("b")
    first = release(tmp_path, "t", {"s": {"as_of": "2026-11-01", "paths": ["raw/"]}}).read_bytes()
    assert release(tmp_path, "t", {"s": {"as_of": "2026-11-01", "paths": ["raw/"]}}).read_bytes() == first
    assert [line.split("  ")[1] for line in (tmp_path / "SHA256SUMS").read_text().splitlines()] == ["raw/a/x.txt", "raw/b.txt"]
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_snapshot_scrub.py tests/test_snapshot_release.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement**, then run the scrub on the staged snapshot:
  1. Run `--find` over both staged incident files (sheet `hl2010toPresent` or `gtggungs2010toPresent`, key `REPORT_NUMBER`, text `NARRATIVE`) and over the order texts. Expected: about 86 candidates in 62 narratives, plus those in the orders.
  2. The builder reviews `private/name-review-data-2026-11.csv`.
  3. Run `--apply`.
  4. Expected: `changed_cells` reports only narrative cells, and `--find` run again finds only `keep` rows.
- [ ] **Step 4: Run** the tests, then `.venv/bin/phmsa-kg snapshot release data-2026-11`. Expected: a `SHA256SUMS` of 49 + 2 + 109 + 31 files (the old snapshot, Part 191's two files, 109 dated parts, 30 orders plus the manifest), and the zip.
- [ ] **Step 5: Stop and ask the maintainer:**
  - to confirm the name review and approve publishing
  - after that, run `gh release create data-2026-11 data/staging/data-2026-11/phmsa-kg-data-data-2026-11.zip --title "Data snapshot 2026-11"`, with notes taken from `data/README.md`
  - then run `.venv/bin/phmsa-kg snapshot install data-2026-11 && .venv/bin/pytest -m data -q`. Expected: the data tests still pass, since narratives aren't read yet
- [ ] **Step 6: Commit:** `data/SHA256SUMS`, `data/snapshot.json`, `data/README.md` and the code: "Publish snapshot data-2026-11: Part 191, earlier rule wording, a final-order sample, names removed".

---

### Task 6: Named graphs, provenance and the ontology contract

This task works on today's entities. Every later task adds to it.

**Files:**
- Create: `src/phmsa_kg/facts/provenance.py`
- Modify: `src/phmsa_kg/facts/rdf.py`, `src/phmsa_kg/build.py` (writes `graphs/` and `graphs.json`, replacing `facts.ttl`), `src/phmsa_kg/ask.py`, `src/phmsa_kg/config.py`
- Modify: `ontology/phmsa-kg.ttl`:
  - `owl:versionInfo "0.2.0"`
  - `kg:Build` as a subclass of `prov:Activity`, with `kg:snapshotTag`, `kg:codeCommit` and `kg:asOf`
  - the organization alignment from "Decisions"
- Modify: `ontology/mapping/neo4j.yaml`: every node gets a `source` property, holding its graph name
- Test: `tests/test_graphs.py`, `tests/test_ontology.py`

**Interfaces:**
- `config.GRAPH = BASE + "graph/"`
- `graph_name(subject: str, predicate: str) -> str` routes a triple by its subject:

  | Subject starts with | Graph |
  |---|---|
  | `id/incident/` (predicates `kg:significant` and `kg:significanceReason`) | `derived` |
  | `id/incident/` (every other predicate) | `phmsa-incidents` |
  | `id/case/` | `phmsa-enforcement` |
  | `id/mileage/` | `phmsa-annual-reports` |
  | `id/operator/`, `id/manufacturer/` | `ids` |
  | `id/cfr/`, `id/term/`, `id/scheme/defined-terms` | `ecfr` |
  | `id/cause/`, `id/violation-category/`, `id/scheme/causes`, `id/scheme/violation-categories` | `vocabularies` |
  | `ontology` | `ontology` |
  | `id/build/`, `id/snapshot/`, `graph/` | `provenance` |

  Any other subject raises `ValueError`.
- `graph_iri(name: str, snapshot: Snapshot) -> str`:
  - `phmsa-incidents`, `phmsa-enforcement`, `phmsa-annual-reports` and `ecfr` become `graph/{name}/{source as_of}`, for example `graph/phmsa-incidents/2026-08-31`
  - `ids` and `vocabularies` become `graph/{name}/{tag}`
  - `ontology` becomes `graph/ontology/{owl:versionInfo}`
  - `derived` becomes `graph/derived/significance-rules`, and `provenance` becomes `graph/provenance`
- `provenance(snapshot: Snapshot, build_id: str, commit: str, graph_iris: dict[str, str]) -> Graph`:
  - `id/build/{build_id}` is a `kg:Build`, with `prov:startedAtTime`, `kg:snapshotTag` and `kg:codeCommit`
  - each source is an `id/snapshot/{tag}/{source}` resource, a `prov:Entity` with `kg:asOf`
  - each named graph is a `prov:Entity`, with `prov:wasDerivedFrom` its sources and `prov:wasGeneratedBy` the build
- `write_graphs(graph: Graph, snapshot: Snapshot, build_id: str, out_dir: Path) -> dict[str, dict]`:
  - routes every triple and adds the ontology file's own triples as `ontology`
  - writes `graphs/{name}.nt` and `graphs.json` (`{name: {"iri", "file", "triples", "graphdb"}}`)
  - `graphdb` is false only for `phmsa-annual-reports`
- `latest_graph(build_dir: Path | None = None, names: Iterable[str] | None = None) -> Graph` returns the union of the named files, or of all of them when `names` is None. `ask` loads only what a question needs: `cq1` needs `ecfr`, `cq2` needs `phmsa-incidents` and `derived`, and `cq3` needs `phmsa-incidents`, `phmsa-enforcement`, `ecfr` and `vocabularies`.

- [ ] **Step 1: Write the tests:**

```python
def test_every_triple_lands_in_exactly_one_graph(tiny_facts, tmp_path):
    graph = apply_rules(to_graph(tiny_facts), config.RULES_FILE)
    files = write_graphs(graph, load_snapshot(), "b1", tmp_path)
    assert sum(v["triples"] for k, v in files.items() if k not in ("ontology", "provenance")) == len(graph)
    derived = Graph().parse(tmp_path / files["derived"]["file"])
    assert (URIRef(incident_iri("hl", "20100181")), KG.significant, Literal(True)) in derived
    assert files["phmsa-annual-reports"]["graphdb"] is False and files["ecfr"]["graphdb"] is True

def test_unknown_subjects_are_refused():
    with pytest.raises(ValueError):
        graph_name("http://example.org/thing", str(RDFS.label))

def test_each_graph_says_where_it_came_from(tiny_facts, tmp_path):
    files = write_graphs(to_graph(tiny_facts), load_snapshot(), "b1", tmp_path)
    prov = Graph().parse(tmp_path / files["provenance"]["file"])
    for name, info in files.items():
        if name != "provenance":
            assert (URIRef(info["iri"]), PROV.wasGeneratedBy, URIRef(config.ID + "build/b1")) in prov

def test_ontology_declares_every_term_used(tiny_facts):
    declared = set(Graph().parse(config.ONTOLOGY_FILE).subjects())
    graph = apply_rules(to_graph(tiny_facts), config.RULES_FILE)
    used = {t for s, p, o in graph for t in (p, o if p == RDF.type else None) if t is not None and str(t).startswith(config.ONT)}
    assert used <= declared
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_graphs.py tests/test_ontology.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.** Add the Neo4j `source` property, and switch `test_slice.py` to `latest_graph(names=…)`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: everything passes. `make slice && make ask CQ=cq3` gives the demo's 12 rows.
- [ ] **Step 5: Commit:** "Write one named graph per source, each with its PROV-O provenance".

---

### Task 7: The significance rules, run once per rule, as a build gate

**Files:**
- Modify: `src/phmsa_kg/validate/gate.py`, `src/phmsa_kg/build.py`
- Modify: `ontology/phmsa-kg.ttl`: add `kg:SignificantIncident`, the OWL 2 class for Protégé (D14). It is equivalent to `kg:Incident` intersected with a union of six cases, written with `owl:withRestrictions` datatype facets:
  - `kg:fatalities` > 0
  - `kg:injuries` > 0
  - `kg:costIn1984Dollars` ≥ 50000
  - a `kg:HazardousLiquidIncident` with `kg:highlyVolatileLiquid true` and `kg:barrelsReleased` ≥ 5
  - a `kg:HazardousLiquidIncident` with `kg:highlyVolatileLiquid false` and `kg:barrelsReleased` ≥ 50
  - a `kg:HazardousLiquidIncident` with `kg:fire true` or `kg:explosion true`
- Test: `tests/test_rdf_gate.py`

**Interfaces:**
- `apply_rules(data: Graph, rules_path: Path) -> Graph` takes over the existing signature and adds the results to `data` in place:
  - For every node shape with `sh:targetClass C` and `sh:rule` entries of type `sh:SPARQLRule`, it runs each rule's `CONSTRUCT` once over the whole graph.
  - Before running a query it replaces `$this` with `?this`, and adds `?this a C` to the `WHERE` clause.
  - A rule with `sh:condition`, `sh:order`, or a target other than `sh:targetClass` raises `NotImplementedError`, so no rule can be executed wrongly without notice.
- `significance_agreement(graph: Graph) -> tuple[int, list[str]]` returns the number of incidents where `kg:significant` agrees with `kg:phmsaSignificantFlag`, and the IRIs where they disagree, sorted.
- `SignificanceDisagrees(Exception)` carries `.iris`. `build_slice` raises it before writing anything, and the CLI prints the IRIs and returns 1.
- `run_gate` validates with pyshacl using `inplace=True` and `inference="none"`.

- [ ] **Step 1: Write the tests:**

```python
def _incident(report, **values):
    base = dict(fatalities=0, injuries=0, cost_1984=Decimal(0), barrels=Decimal(0), hvl=False, fire=False, explosion=False,
                phmsa_significant_flag=False)
    return base | values | {"report_number": report}

def test_rules_once_per_rule_match_pyshacl(tiny_facts):
    facts = with_incidents(tiny_facts, [_incident("20990002", hvl=True, barrels=Decimal(5)),
                                        _incident("20990003", fire=True), _incident("20990004", injuries=1)],
                           gas=[_incident("20990005", cost_1984=Decimal(50000)), _incident("20990006", fire=True)])
    ours = apply_rules(to_graph(facts), config.RULES_FILE)
    reference = pyshacl.shacl_rules(to_graph(facts), shacl_graph=Graph().parse(config.RULES_FILE), advanced=True)
    assert set(ours) == set(reference)

def test_rules_the_executor_cannot_run_are_refused(tmp_path):
    (tmp_path / "rules.ttl").write_text(RULE_WITH_CONDITION)
    with pytest.raises(NotImplementedError):
        apply_rules(Graph(), tmp_path / "rules.ttl")

def test_a_disagreement_with_phmsa_stops_the_build(tiny_facts):
    graph = apply_rules(to_graph(with_incidents(tiny_facts, [_incident("20990007", phmsa_significant_flag=True)])), config.RULES_FILE)
    assert significance_agreement(graph)[1] == [incident_iri("hl", "20990007")]

def test_the_owl_class_uses_the_rules_thresholds():
    facets = {str(o) for s, p, o in Graph().parse(config.ONTOLOGY_FILE) if p in (XSD.minInclusive, XSD.minExclusive)}
    assert facets == {"0", "5", "50", "50000"}
```

  `with_incidents(facts, hl=…, gas=…)` is a conftest helper that adds incidents built from these values. `RULE_WITH_CONDITION` is a short SHACL-AF rule with `sh:condition`. The gas incidents need the `kg:GasIncident` type from Task 8, so add that one class to the ontology here, ahead of Task 8.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_rdf_gate.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS, and `test_rule_matches_phmsa_on_slice` still gives 263 of 263. Time `make slice`: the rules step should take under 2 s, against 18.4 s before.
- [ ] **Step 5: Commit:** "Run each significance rule once over the whole graph, and stop the build on any disagreement with PHMSA".

---

### Task 8: Incidents from both files

**Files:**
- Create: `src/phmsa_kg/ingest/columns.py`
- Modify: `src/phmsa_kg/ingest/incidents.py`, `src/phmsa_kg/facts/models.py`, `src/phmsa_kg/facts/rdf.py`, `src/phmsa_kg/load/neo4j_loader.py` (the rows), `src/phmsa_kg/config.py`, `src/phmsa_kg/build.py`
- Modify: `ontology/phmsa-kg.ttl`. New terms:
  - classes: `kg:GasIncident`, a subclass of `kg:Incident`
  - properties: `kg:gatheringType`, `kg:offshore`, `kg:commodity`, `kg:pipeMaterial`, `kg:installationYear`, `kg:manufacturerAsWritten`
  - `kg:system` now holds `hl`, `gt`, `gg` or `ungs`
- Modify: `ontology/shapes/core.ttl`: `kg:gatheringType` takes `sh:in ("a" "b" "c" "offshore")`, and `kg:system` takes `sh:in ("hl" "gt" "gg" "ungs")`
- Test: `tests/test_incidents.py`

**Interfaces:**
- `config.INCIDENT_FILES = {"hl": (path to hl2010toPresent.xlsx, "hl2010toPresent"), "gt": (path to gtggungs2010toPresent.xlsx, "gtggungs2010toPresent")}`
- In `columns.py`:
  - `MissingColumns(Exception)` carries `.where` and `.columns`
  - `ContactDetailsPresent(Exception)` carries `.where` and `.columns`
  - `require_columns(header: Iterable[str], required: Iterable[str], where: str) -> None`
  - `require_empty(df: pd.DataFrame, columns: Iterable[str], where: str) -> None`
- `CONTACT_COLUMNS`: the 12 incident columns `PREPARER_EMAIL`, `PREPARER_FAX`, `PREPARER_NAME`, `PREPARER_TELEPHONE`, `PREPARER_TITLE`, `LOCAL_CONTACT_EMAIL`, `LOCAL_CONTACT_NAME`, `LOCAL_CONTACT_TELEPHONE`, `AUTHORIZER_EMAIL`, `AUTHORIZER_NAME`, `AUTHORIZER_TELEPHONE` and `AUTHORIZER_TITLE`.
- `Incident` changes:
  - `system` now holds the system, and a new field `file: Literal["hl", "gt"]` holds the IRI part
  - `operator_name: str | None`, from `NAME`. Task 11 turns these names into operator aliases
  - new fields: `gathering_type: Literal["a", "b", "c", "offshore"] | None`, `offshore: bool`, `commodity: str | None`, `material: str | None`, `installation_year: int | None`, `manufacturer_as_written: str | None`
  - `cost_1984: Decimal`
  - `barrels: Decimal | None`, which is None for gas
  - `manufacturer_iri: str | None = None` and `mileage_unit_iri: str | None = None`, filled in by Tasks 10 and 11
- `read_incidents(file: Literal["hl", "gt"], operator_ids: Iterable[int] | None = None, quarantine: list[str] | None = None) -> tuple[list[Incident], list[Operator], list[Cause]]`:
  - **operators:** `None` means every operator
  - **system:** for gas, `SYSTEM_TYPE` starting `GT` gives `gt`, `GG` gives `gg` and `UNGS` gives `ungs`
  - **gathering type:** `PIPELINE_FUNCTION`'s `TYPE A GATHERING`, `TYPE B GATHERING`, `TYPE C GATHERING` and `OFFSHORE GATHERING` give `a`, `b`, `c` and `offshore`. Anything else gives None
  - **other fields:** `offshore` is `ON_OFF_SHORE == "OFFSHORE"`, and `installation_year` is a 4-digit year or None. The other new fields read `COMMODITY_RELEASED_TYPE`, `MATERIAL_INVOLVED` and `PIPE_MANUFACTURER` (stripped)
  - **checks:** before anything else, it raises `MissingColumns` for a missing column, and `ContactDetailsPresent` for a filled contact column
- The build reads both files. RDF types each gas incident `kg:GasIncident`.

- [ ] **Step 1: Write the tests:**

```python
def test_gas_fields(tmp_path, monkeypatch):
    path = write_incident_sheet(tmp_path, "gtggungs2010toPresent", [
        gas_row("20990010", SYSTEM_TYPE="GG (Gas Gathering)", PIPELINE_FUNCTION="TYPE C GATHERING", INSTALLATION_YEAR="UNKNOWN",
                TOTAL_COST_IN84="1,234.5"),
        gas_row("20990011", SYSTEM_TYPE="UNGS (Underground Natural Gas Storage)", PIPELINE_FUNCTION="TRANSMISSION IN STORAGE FIELD")])
    monkeypatch.setitem(config.INCIDENT_FILES, "gt", (path, "gtggungs2010toPresent"))
    gathering, storage = read_incidents("gt")[0]
    assert (gathering.system, gathering.gathering_type, gathering.installation_year, gathering.cost_1984) == ("gg", "c", None, Decimal("1234.5"))
    assert (storage.system, storage.gathering_type, storage.barrels, storage.iri) == ("ungs", None, None, incident_iri("gt", "20990011"))

def test_contact_details_stop_the_build(tmp_path, monkeypatch):
    path = write_incident_sheet(tmp_path, "hl2010toPresent", [hl_row("20990012", PREPARER_EMAIL="someone@example.com")])
    monkeypatch.setitem(config.INCIDENT_FILES, "hl", (path, "hl2010toPresent"))
    with pytest.raises(ContactDetailsPresent) as failure:
        read_incidents("hl")
    assert failure.value.columns == ["PREPARER_EMAIL"]

@pytest.mark.data
def test_read_every_incident(raw_dir):
    hl, gas = read_incidents("hl")[0], read_incidents("gt")[0]
    assert (len(hl), len(gas)) == (6009, 2053)
    assert Counter(i.system for i in gas) == {"gt": 1804, "gg": 218, "ungs": 31}
    assert Counter(i.gathering_type for i in gas if i.system == "gg") == {"c": 109, "offshore": 79, "a": 23, "b": 7}
    assert sum(i.line_pipe for i in hl + gas) == 2822
    san_bruno = next(i for i in gas if i.report_number == "20100070")
    assert (san_bruno.fatalities, san_bruno.injuries, round(san_bruno.cost_1984, 2)) == (8, 51, Decimal("305540288.61"))
    graph = apply_rules(to_graph(FactSet(incidents=hl + gas, operators=all_operators(hl + gas), causes=all_causes())), config.RULES_FILE)
    assert significance_agreement(graph) == (8062, [])
```

  `write_incident_sheet`, `gas_row` and `hl_row` are conftest helpers. They write the sheet with every required column, and the contact columns empty unless set. `all_operators` and `all_causes` are small helpers built from the reader's other two return values.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_incidents.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Keep the slice working: `build_facts` reads both files and filters by operator.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS. `make slice` still builds 803 incidents, because the slice operators have no gas incidents.
- [ ] **Step 5: Commit:** "Read every incident from both PHMSA files, with system, gathering type and pipe details".

---

### Task 9: Every enforcement case

**Files:**
- Modify: `src/phmsa_kg/ingest/enforcement.py`, `src/phmsa_kg/facts/models.py`, `src/phmsa_kg/facts/rdf.py`, the Neo4j rows, `src/phmsa_kg/build.py`
- Modify: the ontology, shapes and mapping. New terms:
  - on cases: `kg:region`, `kg:caseStatus`, `kg:closed`, `kg:proposedPenalty`, `kg:assessedPenalty`, `kg:finalOrderDate`, `kg:consentOrderDate`, `kg:reportAsWritten`, `kg:namesOtherOperatorsIncident`
  - on alleged violations: `kg:status`, whose shape takes `sh:in ("alleged")`
- Test: `tests/test_enforcement.py`

**Interfaces:**
- `Case` changes:
  - new fields: `region: str | None`, `status: Literal["open", "closed"] | None`, `closed: date | None`, `proposed_penalty: Decimal | None`, `assessed_penalty: Decimal | None`, `final_order: date | None`, `consent_order: date | None`
  - `unresolved_reports: list[str]`: named reports that aren't in either incident file, such as `LNG - …` and `Gas Distribution - …`, kept as written
  - `names_other_operators_incident: bool`
- `AllegedViolation.status: str = "alleged"` (D22)
- `read_cases(path: Path, incident_operators: dict[str, int], operator_ids: Iterable[int] | None = None, quarantine: list[str] | None = None) -> tuple[list[Case], list[Category]]`:
  - `incident_operators` maps each incident IRI to its operator ID
  - `Hazardous Liquid - N` resolves to `hl/N`, and `Gas Transmission and Gathering - N` to `gt/N`
  - the flag is set when a named incident's operator differs from the case's operator

- [ ] **Step 1: Write the tests:**

```python
def test_case_fields_and_links(tmp_path):
    path = write_cases(tmp_path, [case_row("12345", Operator_ID="15007", Report_Number="Gas Transmission and Gathering - 20100070, LNG - 20200001",
                                           Case_Status="CLOSED", Closed_Date="3/2/12", Proposed_Penalties="1,234.50",
                                           Final_Order_Date="1/5/12", Region="Western")])
    (case,), _ = read_cases(path, {incident_iri("gt", "20100070"): 99})
    assert case.names == [incident_iri("gt", "20100070")] and case.unresolved_reports == ["LNG - 20200001"]
    assert (case.status, case.closed, case.proposed_penalty, case.final_order) == ("closed", date(2012, 3, 2), Decimal("1234.50"), date(2012, 1, 5))
    assert case.names_other_operators_incident is True

@pytest.mark.data
def test_read_every_case(raw_dir):
    cases, _ = read_cases(config.ENFORCEMENT_FILE, every_incident_operator())
    assert len(cases) == 5089 and sum(len(c.violations) for c in cases) == 17852
    links = [(c.iri, i) for c in cases for i in c.names]
    assert (len(links), len({i for _, i in links})) == (290, 257)
    assert sum(c.final_order is not None or c.consent_order is not None for c in cases) == 1608
    assert Counter(c.region for c in cases) == {"Western": 1319, "Southwest": 1171, "Eastern": 1055, "Central": 965,
                                                "Southern": 527, "Headquarters": 52}
```

  `every_incident_operator()` is a session-cached helper built from both incident files.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_enforcement.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit:** "Read every enforcement case, with orders, penalties and links to gas incidents".

---

### Task 10: Both mileage measures, and each incident's mileage unit

**Files:**
- Modify: `src/phmsa_kg/ingest/mileage.py` (a rewrite), `src/phmsa_kg/facts/models.py`, `src/phmsa_kg/ids.py`, `src/phmsa_kg/facts/rdf.py`, the Neo4j rows, `src/phmsa_kg/build.py`, `src/phmsa_kg/config.py` (`ANNUAL_GT_DIR`)
- Modify: the ontology, shapes and mapping:
  - **classes:** `kg:MaterialMileage`. `MileageRecord` becomes `DecadeMileage`, and the Neo4j label `Mileage` becomes `DecadeMileage`
  - **properties:** `kg:onshoreMiles`, `kg:fromReport`, `kg:inMileageUnit` (an incident to a `kg:DecadeMileage`)
  - **decade buckets:** `kg:onshoreMilesUnknownDecade`, `kg:onshoreMilesPre1940`, `kg:onshoreMiles1940s` … `kg:onshoreMiles2020s`
  - **material buckets:** `kg:onshoreMilesSteelCpBare`, `kg:onshoreMilesSteelCpCoated`, `kg:onshoreMilesSteelUnprotectedBare`, `kg:onshoreMilesSteelUnprotectedCoated`, `kg:onshoreMilesCastIron`, `kg:onshoreMilesWroughtIron`, `kg:onshoreMilesPlastic`, `kg:onshoreMilesComposite`, `kg:onshoreMilesOtherMaterial`

  Zero buckets are left out. Neo4j properties are the snake-case bucket names, for example `onshore_miles_pre_1940`.
- Test: `tests/test_mileage.py`, `tests/test_slice.py` (mileage 554 becomes decade 554 and material 64)

**Interfaces:**
- `SYSTEMS = ("hl", "gt", "gg-a", "gg-b", "gg-c", "gg-offshore")`
- `DECADES = ("unknown", "pre-1940", "1940s", "1950s", "1960s", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s")`
- `MATERIALS = ("steel-cp-bare", "steel-cp-coated", "steel-unprotected-bare", "steel-unprotected-coated", "cast-iron", "wrought-iron", "plastic", "composite", "other")`
- `mileage_iri(system, operator_id, year, state)` keeps its form. `material_mileage_iri(system: str, operator_id: int, year: int) -> str` gives `id/mileage/{system}/{operator}/{year}`.
- `DecadeMileage(BaseModel)`: `iri, system, operator_iri, year, state, miles: Decimal, onshore_miles: Decimal, by_decade: dict[str, Decimal], reports: list[str]`
- `MaterialMileage(BaseModel)`: `iri, system, operator_iri, year, miles: Decimal, onshore_miles: Decimal, by_material: dict[str, Decimal], reports: list[str]`
- Where the values come from. `{d}` runs over the decade suffixes; for liquids the pre-1940 bucket sums `PARTIPRE20`, `PARTI192029` and `PARTI193039`:

  | Record | Sheet | Miles | Onshore miles | Buckets (onshore) |
  |---|---|---|---|---|
  | `hl` decade | `HL AR Part I` | `PARTITOTAL` | the same, except 0 for `OCS` | `PARTIUNKWN`, then pre-1940, then `PARTI194049` … `PARTI202029` |
  | `gt` decade | `GT AR Part J` | `PARTJTTOTAL` | `PARTJTONTOTAL` | `PARTJTON{UNKWN, PRE1940, 194049 … 202029}` |
  | `gg-a`, `gg-b`, `gg-c` decade | `GT AR Part J` | `PARTJGON{A,B,C}TOTAL` | the same | `PARTJGON{A,B,C}{d}` |
  | `gg-offshore` decade | `GT AR Part J` | `PARTJGOFFTOTAL` | 0 | none |
  | `hl` material | `HL AR Part A to E` | `PARTDTOTALMILES` | `PARTDONTOTAL` | `PARTDON{CPB, CPC, CUB, CUC}`, with `CUP` for plastic and `CUO` for other |
  | `gt` material | `GT AR Part A to D` | `PARTDTTOTAL` | `PARTDTONTOTAL` | `PARTDTON{CPB, CPC, CUB, CUC, CI, WI, P, C, O}` |
  | `gg-a`, `gg-b`, `gg-c` material | `GT AR Part A to D` | `PARTDGON{A,B,C}TOTAL` | the same | `PARTDGONT{A,B,C}{CPB … O}` |
  | `gg-offshore` material | `GT AR Part A to D` | `PARTDGOFFTOTAL` | 0 | none |
- `read_decade_mileage(operator_ids: Iterable[int] | None = None, years: range = range(2010, 2026), quarantine: list[str] | None = None, names: dict | None = None) -> list[DecadeMileage]`. `read_material_mileage(…)` has the same parameters and returns `list[MaterialMileage]`.
  - **Summing:** values are summed as `Decimal` per key, and only records with miles above zero are kept. `REPORT_NUMBER` values are listed on each record.
  - **Optional columns:** the `PARTDGONTC…` and `PARTDGONCTOTAL` columns may be missing before 2022, and read as 0. Any other missing column raises `MissingColumns`.
  - **Quarantine:** a state name that doesn't map is quarantined. So is a `REPORT_NUMBER` repeated within one year's sheet: the row with the highest `SUPPLEMENTAL_NUMBER` is kept.
  - **Contact check:** in `Part N to O`, every column starting `PARTNPREP` or `PARTOPREPSE` must be empty, or `ContactDetailsPresent` is raised.
  - **Names:** when `names` is given, each row's `PARTA2NAMEOFCOMP` is recorded under `(operator, year)` for Task 11.
- `mileage_unit(incident: Incident, units: set[str], latest_year: int = 2025) -> str | None` returns the decade IRI for `(system, operator, min(year, latest_year), state)` if it is in `units`. It applies only to line-pipe incidents with system `hl` or `gt`, or `gg` with a type of `a`, `b` or `c`. The build sets `incident.mileage_unit_iri`.

- [ ] **Step 1: Write the tests:**

```python
def test_mileage_rows_that_dont_fit(tmp_path):
    write_annual(tmp_path, 2021, hl={"part_i": [i_row(1, "Texas", PARTITOTAL=5, REPORT_NUMBER="A", SUPPLEMENTAL_NUMBER=1),
                                                i_row(1, "Texas", PARTITOTAL=5, REPORT_NUMBER="A", SUPPLEMENTAL_NUMBER=2),
                                                i_row(1, "Atlantis", PARTITOTAL=7, REPORT_NUMBER="B")]},
                 gt={"part_d": [d_row(2, without=TYPE_C_COLUMNS)]})
    quarantine = []
    (rec,) = read_decade_mileage(years=range(2021, 2022), quarantine=quarantine, dirs=(tmp_path, tmp_path))
    assert rec.miles == Decimal(5) and len(quarantine) == 2
    assert any("Atlantis" in q for q in quarantine) and any("repeated report A" in q for q in quarantine)
    read_material_mileage(years=range(2021, 2022), dirs=(tmp_path, tmp_path))          # Type C may be absent before 2022
    write_annual(tmp_path, 2022, gt={"part_d": [d_row(2, without=TYPE_C_COLUMNS)]})
    with pytest.raises(MissingColumns):
        read_material_mileage(years=range(2022, 2023), dirs=(tmp_path, tmp_path))

def test_buckets_fold_and_sum_exactly(tmp_path):
    write_annual(tmp_path, 2020, hl={"part_i": [i_row(1, "Texas", PARTIPRE20=1.1, PARTI192029=2.2, PARTI193039=3.3, PARTITOTAL=6.6),
                                                i_row(1, "Texas", PARTI195059=0.1, PARTITOTAL=0.1, REPORT_NUMBER="C")]})
    (rec,) = read_decade_mileage(years=range(2020, 2021), dirs=(tmp_path, tmp_path))
    assert rec.by_decade == {"pre-1940": Decimal("6.6"), "1950s": Decimal("0.1")} and rec.miles == Decimal("6.7")

def test_incidents_without_a_unit():
    units = {mileage_iri("hl", 1, 2025, "TX"), mileage_iri("gg-c", 1, 2024, "TX")}
    assert mileage_unit(make_incident("hl", line_pipe=True, year=2026, state="TX"), units) == mileage_iri("hl", 1, 2025, "TX")
    assert mileage_unit(make_incident("ungs", line_pipe=True, year=2024, state="TX"), units) is None
    assert mileage_unit(make_incident("gg", gathering_type=None, line_pipe=True, year=2024, state="TX"), units) is None
    assert mileage_unit(make_incident("gg", gathering_type="c", line_pipe=True, year=2024, state="TX"), units) == mileage_iri("gg-c", 1, 2024, "TX")
    assert mileage_unit(make_incident("hl", line_pipe=False, year=2025, state="TX"), units) is None

@pytest.mark.data
def test_read_all_mileage(raw_dir):
    decade, material = read_decade_mileage(), read_material_mileage()
    assert Counter(r.system for r in decade) == {"gt": 24145, "hl": 15429, "gg-a": 5001, "gg-b": 3271, "gg-c": 2034, "gg-offshore": 1057}
    assert Counter(r.system for r in material) == {"gt": 16536, "hl": 7817, "gg-a": 3914, "gg-b": 2723, "gg-c": 1424, "gg-offshore": 800}
    by_key = {r.iri: r for r in decade}
    assert by_key[mileage_iri("hl", 30829, 2021, "TX")].miles == Decimal("3305.58")
    assert by_key[mileage_iri("hl", 11169, 2010, "MI")].miles == Decimal(839)
    units = set(by_key)
    incidents = read_incidents("hl")[0] + read_incidents("gt")[0]
    assert sum(mileage_unit(i, units) is not None for i in incidents if i.line_pipe) == 2794
```

  The readers take a test-only keyword `dirs=(hl_dir, gt_dir)`, which defaults to the config paths. These are conftest helpers:
  - `write_annual(dir, year, hl=…, gt=…)` writes both systems' workbooks for that year, with every sheet the readers use: Parts I, J and D, and Part N to O with its people columns empty. A sheet is empty unless given rows.
  - `i_row`, `d_row` and `TYPE_C_COLUMNS` build those rows.
  - `make_incident(system, …)` builds an `Incident`, with operator 1 by default.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_mileage.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Update `test_slice.py`: the counts become `decade_mileage` 554 and `material_mileage` 64.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit:** "Read both mileage measures for every system and gathering type, and link each line-pipe incident to its unit".

---

### Task 11: Operators with aliases, and the draft manufacturer table

**Files:**
- Create: `src/phmsa_kg/ingest/operators.py`, `src/phmsa_kg/ingest/manufacturers.py`
- Create: `data/lookups/manufacturers.csv`, generated, with the header comment `# draft: reviewed by the maintainer at release (spec 6.4)`
- Modify: `src/phmsa_kg/facts/models.py`, `src/phmsa_kg/ids.py`, `src/phmsa_kg/facts/rdf.py`, the Neo4j rows, `src/phmsa_kg/build.py`, `src/phmsa_kg/cli.py` (`phmsa-kg lookups manufacturers --draft`)
- Modify: the ontology, shapes and mapping:
  - `kg:Manufacturer`, `kg:manufacturedBy`, `kg:spelling`
  - `skos:altLabel` for operator aliases
  - the Neo4j label `Manufacturer` and the relationship `MANUFACTURED_BY`
- Test: `tests/test_operators.py`, `tests/test_manufacturers.py`

**Interfaces:**
- `Operator.aliases: list[str] = []`. `Manufacturer(BaseModel)`: `iri, name, spellings: list[str]`. `manufacturer_iri(name: str) -> str` gives `id/manufacturer/{slug}`.
- `collect_operators(incidents, cases, decade, material, report_names: dict[tuple[int, int], str]) -> list[Operator]`:
  - makes exactly one operator for every ID referenced anywhere
  - the name is the one from the latest dated source (incident date, case opened date, or report year)
  - aliases are every other distinct name, compared ignoring case and whitespace, sorted
- `normalize_manufacturer(spelling: str) -> str`, in this order:
  1. uppercase it, and turn punctuation into spaces
  2. collapse spaces, and drop trailing `INC`, `CO`, `CORP`, `CORPORATION`, `COMPANY`, `LLC` and `LTD`
  3. map `U S STEEL` and `UNITED STATES STEEL` to `US STEEL`
  4. `UNKNOWN`, `UNK`, `N A`, `NA` and `NOT KNOWN` give `""`, meaning no manufacturer
- `draft_lookup(spellings: Iterable[str]) -> list[tuple[str, str]]` returns `(spelling, name)` rows, sorted. `read_lookup(path: Path) -> dict[str, str]`.
- The build links each incident to its `Manufacturer` through the lookup. A spelling missing from the table goes into the build report.
- The build makes its operators with `collect_operators`, using the report names Task 10's readers record. The readers' own operator lists are no longer used.
- `make_case`, `make_decade` and `make_material` are conftest helpers like `make_incident`, each with a `name` or `operator` keyword.

- [ ] **Step 1: Write the tests:**

```python
def test_operator_names_become_aliases():
    incidents = [make_incident("hl", operator=31684, year=2010, name="CONOCOPHILLIPS"),
                 make_incident("hl", operator=31684, year=2015, name="PHILLIPS 66 PIPELINE LLC")]
    cases = [make_case(operator=31684, opened=date(2014, 1, 1), name="Phillips 66 Pipeline LLC")]
    (op,) = collect_operators(incidents, cases, [], [], {})
    assert (op.name, op.aliases) == ("PHILLIPS 66 PIPELINE LLC", ["CONOCOPHILLIPS"])

def test_every_referenced_operator_has_one_node():
    ops = collect_operators([make_incident("hl", operator=1)], [make_case(operator=2)], [make_decade(operator=3)], [make_material(operator=1)], {})
    assert [o.operator_id for o in ops] == [1, 2, 3]

def test_manufacturer_spellings_normalize():
    assert {normalize_manufacturer(s) for s in ["U.S. Steel", "US STEEL CORP", "United States Steel Corporation"]} == {"US STEEL"}
    assert normalize_manufacturer("UNKNOWN") == normalize_manufacturer("N/A") == ""

@pytest.mark.data
def test_lookup_covers_every_spelling(raw_dir):
    spellings = {i.manufacturer_as_written for i in read_incidents("hl")[0] + read_incidents("gt")[0] if i.manufacturer_as_written}
    assert len(spellings) == 339 and spellings <= set(read_lookup(config.ROOT / "data/lookups/manufacturers.csv"))
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_operators.py tests/test_manufacturers.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement**, then run `.venv/bin/phmsa-kg lookups manufacturers --draft` and skim the CSV for obvious mismerges.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit:** "One operator per ID with its other names as aliases, and a draft manufacturer lookup".

---

### Task 12: Paragraphs, Part 191, and citations to the exact paragraph

**Files:**
- Create: `src/phmsa_kg/cfr/paragraphs.py`
- Modify: `src/phmsa_kg/cfr/parse.py` (parses Part 191 too, attaches paragraphs, and reads files with `defusedxml.ElementTree`), `src/phmsa_kg/ingest/enforcement.py`, `src/phmsa_kg/facts/models.py`, `src/phmsa_kg/ids.py`, `src/phmsa_kg/facts/rdf.py`, `src/phmsa_kg/config.py` (`ECFR_191_DIR`)
- Modify: the ontology, shapes and mapping:
  - `kg:Paragraph`, `kg:inSection`, `kg:broaderParagraph`, `kg:paragraphPath`, `kg:text`, `kg:citesParagraph`, `kg:paragraphExact`
  - paragraphs aren't loaded into Neo4j. Alleged violations carry `paragraph_iri` as a property, per spec 5.4
- Test: `tests/test_cfr_paragraphs.py`, `tests/test_enforcement.py`

**Interfaces:**
- `Paragraph(BaseModel)`: `iri, section_number, path: tuple[str, ...], label: str, parent_iri: str | None, text: str`. `label` is the published label, for example `(3)`. `paragraph_iri(section: str, path: Sequence[str]) -> str` gives `id/cfr/49/195.402/c/3`.
- `parse_paragraphs(div: ET.Element, number: str) -> list[Paragraph]`. The label rules aren't fixed by the signature, so they are spelled out here:

```text
Levels: 1 (a) lowercase letter · 2 (1) digit · 3 (i) lowercase roman · 4 (A) uppercase letter · 5 italic digit · 6 italic roman.
A label inside <I> is italic. A lowercase label made only of i, v and x can be a letter or a roman numeral.
For each label at the start of a <P>, left to right:
  candidates = the levels the label can be
  continue   = candidates where the open paragraph at that level holds the label's predecessor (h→i, iv→v, 1→2)
  new        = candidates exactly one deeper than the innermost open level, where the label is that level's first marker
  if one level is in continue ∪ new, take it
  if both a letter and a roman reading fit, look at the next labelled paragraph: "ii" means roman, anything else means letter
  close the levels deeper than the chosen one, and open the label there
Two labels where the first repeats its previous sibling's label (§195.12's "(A)(iii)") are kept as one label,
exactly as published, with the path segment "A-iii".
A paragraph's text is its <P> text plus any following unlabelled <P> or <FP>, up to the next labelled <P>.
```

- `Section.paragraphs: list[Paragraph] = []`
- New fields on `AllegedViolation`: `paragraph_iri: str | None` and `paragraph_exact: bool`.
  - Before parsing, `parse_citation` drops a leading `§` and any whitespace before `(`. So `category_votes` sees the same sections.
  - A citation links to the deepest existing paragraph along its path. `paragraph_exact` is true when the whole path exists.
  - The alleged violation's IRI still uses the token exactly as written.
- `parse_part` handles `part-191.xml` the same way as the other parts.

- [ ] **Step 1: Write the tests:**

```python
def _div(*paragraphs):
    return ET.fromstring("<DIV8 N='192.999'><HEAD>§ 192.999 Test.</HEAD>" + "".join(f"<P>{p}</P>" for p in paragraphs) + "</DIV8>")

def test_paragraph_levels_and_ambiguous_labels():
    paths = [p.path for p in parse_paragraphs(_div("(a) A", "(1) B", "(i) C", "(ii) D", "(2) E", "(h) F", "(i) G", "(j) H"), "192.999")]
    assert paths == [("a",), ("a", "1"), ("a", "1", "i"), ("a", "1", "ii"), ("a", "2"), ("h",), ("i",), ("j",)]

def test_italic_levels():
    div = _div("(a) A", "(1) B", "(i) C", "(A) D", "(<I>1</I>) E", "(<I>i</I>) F")
    assert parse_paragraphs(div, "192.999")[-1].path == ("a", "1", "i", "A", "1", "i")

@pytest.mark.data
def test_real_paragraphs(raw_dir):
    sections = {s.number: s for part in ("191", "192", "195") for s in parse_part(config.part_xml(part))}
    assert sum(s.part == 191 for s in sections.values()) == 14
    paragraphs = {p.iri: p for s in sections.values() for p in s.paragraphs}
    assert paragraphs[paragraph_iri("195.402", ["c", "3"])].parent_iri == paragraph_iri("195.402", ["c"])
    assert any(iri.endswith("/A-iii") for iri in paragraphs if "/195.12/" in iri)
    assert len(paragraphs) == sum(len(s.paragraphs) for s in sections.values())      # no two paragraphs share an IRI

def test_loose_citations():
    known = {paragraph_iri("195.452", ["h"]), paragraph_iri("195.452", ["h", "2"])}
    cite = lambda token: resolve_citation(token, sections={"195.452"}, paragraphs=known)
    assert cite("195.452(h)(2)") == ("195.452", paragraph_iri("195.452", ["h", "2"]), True)
    assert cite("195.452(h)(2)(z)") == ("195.452", paragraph_iri("195.452", ["h", "2"]), False)
    assert cite("195.452 (h)") == cite("§195.452(h)") == ("195.452", paragraph_iri("195.452", ["h"]), True)
    assert cite("49 U.S.C. 60118") == cite("Part 192") == (None, None, False)
```

  `resolve_citation(token, sections, paragraphs) -> tuple[str | None, str | None, bool]` returns the section, the deepest paragraph IRI, and whether the paragraph is exact. It lives in `enforcement.py`. `config.part_xml(part)` gives each part's XML path.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cfr_paragraphs.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS. The slice still gives CQ1's 22 sections and 33 cross-references.
- [ ] **Step 5: Commit:** "Parse rule paragraphs, add Part 191, and link each citation to its exact paragraph".

---

### Task 13: Defined terms, with the scope each applies to

**Files:**
- Create: `src/phmsa_kg/cfr/terms.py`
- Modify: `src/phmsa_kg/facts/models.py`, `src/phmsa_kg/ids.py`, `src/phmsa_kg/facts/rdf.py` (adds the scheme `id/scheme/defined-terms`), `src/phmsa_kg/build.py`
- Modify: the ontology and shapes: `kg:definedIn`, `kg:scopeKind` (with `sh:in ("part" "subpart" "section")`), `kg:scopePart`, `kg:scopeSubpart`, and `skos:definition`. Terms aren't loaded into Neo4j.
- Test: `tests/test_cfr_terms.py`

**Interfaces:**
- `DefinedTerm(BaseModel)`: `iri, label, section_number, definition, scope_kind, scope_part: int, scope_subpart: str | None`. `term_iri(section: str, label: str) -> str` gives `id/term/{section}/{slug}`.
- `parse_terms(div: ET.Element, section: Section) -> list[DefinedTerm]`:
  - **What counts as a definition:** a `<P>` whose text, after any paragraph labels, starts with its first `<I>`'s text, followed by `means`, `has the meaning`, `includes` or `is defined`.
  - **The label:** that `<I>` text, without a trailing period.
  - **Scope:** the first match of `(?:As used in|For (?:the )?purposes of|apply to|In) this (part|subpart|section)` in the section's first two `<P>`s. The default is `section`.
- Every term is a top concept of `id/scheme/defined-terms`, through `skos:topConceptOf` and `skos:hasTopConcept`, like the other schemes (spec 5.2).

- [ ] **Step 1: Write the tests:**

```python
def test_definitions_and_their_scope():
    div = ET.fromstring("<DIV8 N='192.999'><HEAD>§ 192.999 Definitions.</HEAD><P>As used in this subpart—</P>"
                        "<P><I>Abandoned</I> means removed from service.</P><P><I>Barrel</I> has the meaning in § 195.2.</P>"
                        "<P>(a) <I>General.</I> This paragraph means nothing special.</P></DIV8>")
    section = Section(iri=section_iri("192.999"), number="192.999", part=192, title="Definitions.", subpart="O")
    terms = parse_terms(div, section)
    assert [t.label for t in terms] == ["Abandoned", "Barrel"]
    assert {(t.scope_kind, t.scope_part, t.scope_subpart) for t in terms} == {("subpart", 192, "O")}

@pytest.mark.data
def test_real_terms(raw_dir):
    terms = all_terms()
    hca = sorted((t.iri, t.scope_kind) for t in terms if t.label.lower() == "high consequence area")
    assert hca == [(term_iri("192.903", "high consequence area"), "subpart"), (term_iri("195.450", "high consequence area"), "section")]
    assert Counter(t.section_number for t in terms)["195.2"] == 45 and Counter(t.section_number for t in terms)["192.3"] == 55
    assert {t.scope_kind for t in terms if t.section_number == "195.553"} == {"subpart"}
    assert Counter(t.section_number for t in terms)["191.3"] == 15
    assert len(terms) == 169 and len([t for t in terms if not t.section_number.startswith("191.")]) == 154
```

  `all_terms()` parses Parts 191, 192 and 195. The build report puts the Parts 192 and 195 total of 154 beside the profile's 141, which covered those two parts only, with a note on how this method counts.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cfr_terms.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit:** "One SKOS concept per defined term and the section that defines it, with its scope".

---

### Task 14: Section versions, and each alleged violation's version in force

**Files:**
- Create: `src/phmsa_kg/cfr/versions.py`
- Modify: `src/phmsa_kg/cfr/parse.py` (records each section's amendment dates from `CITA`), `src/phmsa_kg/ingest/enforcement.py`, `src/phmsa_kg/facts/models.py`, `src/phmsa_kg/ids.py`, `src/phmsa_kg/facts/rdf.py`, `src/phmsa_kg/config.py` (`ECFR_VERSIONS_DIR`)
- Modify: the ontology and shapes: `kg:SectionVersion`, `kg:versionOf`, `kg:inForceFrom`, `kg:inForceUntil`, `kg:substantive`, `kg:removed`, `kg:amendedOn`, `kg:inForceVersion` and `kg:wordingMayDiffer`. Versions aren't loaded into Neo4j.
- Test: `tests/test_cfr_versions.py`

**Interfaces:**
- `SectionVersion(BaseModel)`: `iri, section_number, in_force_from: date, in_force_until: date | None, substantive: bool, removed: bool, text: str | None`. `version_iri(section: str, day: date) -> str` gives `id/cfr/49/{section}/version/{YYYY-MM-DD}`.
- `read_versions(part: str) -> list[SectionVersion]`:
  - makes one version per distinct section and date of the `type == "section"` entries. The substantive entry of a repeated date wins
  - `in_force_until` is that section's next date
  - `text` is the section's text in `ECFR_VERSIONS_DIR / f"part-{part}/{date}.xml"`, or None when that file lacks the section. The build report lists those
- `amendment_dates(cita: str) -> list[date]` returns every `Month D, YYYY` date in a section's `CITA` or `SOURCE` text.
- `version_in_force(opened: date, versions: Sequence[SectionVersion], amended: Sequence[date]) -> str | None`:

```text
in_force = the version v with v.in_force_from <= opened < (v.in_force_until or ∞) and not v.removed
if in_force: return its IRI
if versions and opened < versions[0].in_force_from and no date in amended falls in (opened, versions[0].in_force_from]:
    return versions[0].iri          # the case predates the eCFR history, but its section hasn't changed since
return None                         # the wording may differ: the caller sets wording_may_differ
```

- New fields on `AllegedViolation`: `version_iri: str | None` and `wording_may_differ: bool`. These apply only to citations of Parts 191, 192 and 195.

- [ ] **Step 1: Write the tests:**

```python
def _v(start, end=None, removed=False):
    return SectionVersion(iri=version_iri("195.999", start), section_number="195.999", in_force_from=start,
                          in_force_until=end, substantive=True, removed=removed, text="t")

def test_version_edges():
    versions = [_v(date(2016, 12, 19), date(2019, 10, 1)), _v(date(2019, 10, 1), date(2022, 5, 24)), _v(date(2022, 5, 24), removed=True)]
    amended = [date(2001, 12, 27), date(2015, 1, 5)]
    pick = lambda day: version_in_force(day, versions, amended)
    assert pick(date(2018, 3, 1)) == versions[0].iri and pick(date(2020, 1, 1)) == versions[1].iri
    assert pick(date(2023, 1, 1)) is None                     # removed since
    assert pick(date(2016, 1, 1)) == versions[0].iri          # before the history, unchanged since
    assert pick(date(2014, 1, 1)) is None                     # before the history, amended in 2015
    late = [_v(date(2020, 6, 1))]
    assert version_in_force(date(2019, 1, 1), late, []) is None    # the case is older than the section

def test_amendment_dates():
    cita = "[Amdt. 195-22, 46 FR 38360, July 27, 1981, as amended by Amdt. 195-102, 81 FR 7246, Jan. 25, 2016]"
    assert amendment_dates(cita) == [date(1981, 7, 27), date(2016, 1, 25)]

@pytest.mark.data
def test_real_versions(raw_dir):
    versions = {part: read_versions(part) for part in ("191", "192", "195")}
    assert {part: len(v) for part, v in versions.items()} == {"191": 91, "192": 730, "195": 342}
    assert len([v for v in versions["195"] if v.section_number == "195.452"]) == 11
    assert all(v.text for v in versions["195"] if not v.removed)
```

  `test_version_edges` gets the second date wrong if a first draft reads the rule loosely. The "before the history" branch counts only amendment dates after the case date.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_cfr_versions.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit:** "Dated section versions, and the version in force when each case was opened".

---

### Task 15: Link checks, the build report, and `phmsa-kg build`

**Files:**
- Create: `src/phmsa_kg/validate/links.py`, `src/phmsa_kg/report.py`
- Create: `data/link-baselines.json`. `phmsa-kg links accept` writes it after the first full build, once the maintainer has read the report.
- Modify: `src/phmsa_kg/build.py`:
  - `build()` replaces `build_slice`; `build_slice` stays as a thin wrapper that passes the slice operators
  - `latest.txt` is written only when every gate passes
- Modify: `src/phmsa_kg/cli.py`: add `phmsa-kg build [--slice]` and `phmsa-kg links accept [--build ID] --note TEXT`
- Modify: `Makefile`: add `build`
- Modify: `tests/conftest.py`: a session fixture `full_build`, which runs the full build once per test session
- Test: `tests/test_links.py`, `tests/test_build.py`

**Interfaces:**
- `Rate(BaseModel)`: `name, numerator: int, denominator: int`. Its `value` is computed. These are the gated rates (D29); "line-pipe incidents" means those whose `SYSTEM_PART_INVOLVED` starts with `ONSHORE PIPELINE`:

  | Name | Numerator / denominator | Profile figure |
  |---|---|---|
  | `incident_to_mileage` | line-pipe incidents with a mileage unit / line-pipe incidents | 99.1% |
  | `incident_to_reporting_operator` | incidents whose operator files annual reports / all incidents | 99.9% |
  | `case_to_incident` | named liquid and gas report numbers that resolve / those named | none |
  | `case_to_reporting_operator` | cases whose operator files annual reports / all cases | 91.0% |
  | `citation_to_section` | alleged violations with `kg:cites` (stubs count) / all alleged violations | 98.8% |
  | `citation_to_paragraph` | Part 192 and 195 citations with `paragraph_exact` / Part 192 and 195 citations | 86.9% |
  | `citation_to_category` | alleged violations with a category / all alleged violations | 99.5% |
  | `citation_to_version` | Part 191, 192 and 195 citations with a version / those linked to a section | 57.7% (44.9% + 12.8%) |
- `link_rates(facts: FactSet) -> dict[str, Rate]`
- `check_links(rates: dict[str, Rate], baselines: dict[str, dict], tolerance_points: Decimal = Decimal("0.5")) -> list[str]`:
  - a rate more than 0.5 percentage points below its baseline is a failure
  - a rate with no baseline is not a failure, but is noted as unaccepted
- `PROFILE_RATES`: the "Profile figure" column, used only for the report's comparison, written out (D39)
- `accept_links(build_dir: Path, path: Path, note: str) -> None` writes `{name: {"value", "build", "accepted_on", "note"}}`.
- `build(data_dir: Path = config.DATA_DIR, build_dir: Path = config.BUILD_DIR, operators: Iterable[int] | None = None) -> BuildResult` runs these steps:
  1. verify the snapshot
  2. build the facts
  3. build the graph and apply the rules
  4. the SHACL gate
  5. the significance agreement
  6. the link checks
  7. write `graphs/`, the Neo4j files (Task 16), `counts.json`, `links.json`, `quarantine.txt`, `gate-report.txt`, `build-report.md` and `build.json`
  8. update `latest.txt`

  A failed gate still writes its reports, so the failure can be diagnosed, then raises. The CLI prints the reason and returns 1.
- `BuildResult`: `build_id, out_dir, counts: dict[str, int], links: dict[str, Rate]`. Builds no longer load a database: Task 16 moves that into `load`.
- `counts.json` keys: `operators`, `incidents`, `cases`, `alleged_violations`, `decade_mileage`, `material_mileage`, `manufacturers`, `sections`, `stubs`, `paragraphs`, `terms`, `versions`, `triples`, `quarantined` and `significance_agreement`
- `build-report.md` has these sections:
  - Snapshot, Counts, Quarantine and Significance
  - Link checks: each rate with its baseline and profile figure, and a note on any definition difference
  - Unparsed citations, and unmapped manufacturer spellings
  - Paragraphs and terms, beside the profile's 3,629 and 141
  - Versions without text
  - Resources: the duration and peak memory, for R6
- Conftest fixtures for this task and Tasks 16–17:
  - `tiny_facts_with_cases`: `tiny_facts`, plus sections 195.452 and 195.402 and one case with three alleged violations: `195.452(h)`, `195.402(a)` and `49 U.S.C. 60118`
  - `built_tiny`: runs `build` into a temporary `config.BUILD_DIR` on `tiny_facts_with_cases`, with `build_facts` and `verify_snapshot` patched, and returns the `BuildResult`

- [ ] **Step 1: Write the tests:**

```python
def test_link_gate_allows_half_a_point():
    baselines = {"citation_to_section": {"value": "0.9900"}}
    rate = lambda n: {"citation_to_section": Rate(name="citation_to_section", numerator=n, denominator=10000)}
    assert check_links(rate(9851), baselines) == []
    assert check_links(rate(9849), baselines) == ["citation_to_section: 98.49% is more than 0.5 points below its baseline 99.00%"]

def test_link_rates_on_tiny_facts(tiny_facts_with_cases):
    rates = link_rates(tiny_facts_with_cases)
    assert (rates["citation_to_section"].numerator, rates["citation_to_section"].denominator) == (2, 3)

def test_failed_build_keeps_latest(tmp_path, monkeypatch, tiny_facts_with_cases):
    monkeypatch.setattr(build_module, "verify_snapshot", lambda data_dir, sources: load_snapshot())
    monkeypatch.setattr(build_module, "build_facts", lambda *args, **kwargs: tiny_facts_with_cases)
    good = build(build_dir=tmp_path)
    broken = tiny_facts_with_cases.model_copy(deep=True)
    broken.incidents[0].operator_iri = operator_iri(999999)            # an operator with no node fails the SHACL gate
    monkeypatch.setattr(build_module, "build_facts", lambda *args, **kwargs: broken)
    with pytest.raises(GateFailed):
        build(build_dir=tmp_path)
    assert (tmp_path / "latest.txt").read_text() == good.build_id

@pytest.mark.data
def test_full_build(full_build):
    counts = full_build.counts
    assert (counts["incidents"], counts["cases"], counts["alleged_violations"]) == (8062, 5089, 17852)
    assert (counts["decade_mileage"], counts["material_mileage"]) == (50937, 33214)
    assert (counts["sections"], counts["terms"], counts["versions"]) == (419, 169, 1163)
    assert counts["quarantined"] == 0 and counts["significance_agreement"] == 8062
    assert full_build.links["incident_to_mileage"].numerator == 2794
```

  `build_module` is `phmsa_kg.build`. The failed-build test needs no data, because the facts and the snapshot check are patched.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_links.py tests/test_build.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement.** Then:
  1. Run `make down && make build`, stopping the databases first to save memory (R6).
  2. Read `build-report.md`, and send its link-check table to the maintainer.
  3. With the maintainer's OK, run `.venv/bin/phmsa-kg links accept --note "first full build on data-2026-11"`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS. A second `make build` passes the link gate against the accepted baselines.
- [ ] **Step 5: Commit:** the code and `data/link-baselines.json`: "Full build with link-check gates, accepted baselines, and a build report".

---

### Task 16: `phmsa-kg load`: Neo4j at full scale, and reconcile

**Files:**
- Create: `src/phmsa_kg/load/reconcile.py`
- Modify: `src/phmsa_kg/load/neo4j_loader.py`:
  - rows are written to files by the build and read back by the load
  - the clear runs in batches
  - read transactions
  - relationships are grouped by type and endpoint labels
- Modify: `src/phmsa_kg/ask.py` (CQ3 in a read transaction), `src/phmsa_kg/build.py`, `src/phmsa_kg/cli.py`
  - `phmsa-kg load [--build ID] [--no-graphdb]`
  - `phmsa-kg slice`, which becomes `build --slice` followed by `load`
- Modify: `ontology/mapping/neo4j.yaml`: the `endpoints` table is removed, because endpoints now come from the row grouping. It gains a `dates` table, saying which properties are dates for each label.
- Modify: `Makefile`: add `load`. `slice` runs `phmsa-kg slice`.
- Test: `tests/test_neo4j_loader.py`, `tests/test_reconcile.py`, `tests/test_cli.py`

**Interfaces:**
- `write_neo4j_rows(facts: FactSet, reasons: dict[str, list[str]], mapping: dict, out_dir: Path) -> dict[str, int]`:
  - writes `neo4j/nodes/{Label}.jsonl`, and `neo4j/rels/{TYPE}__{Start}__{End}.jsonl` with `{"from", "to"}` rows
  - dates are ISO strings, and decimals are JSON numbers
  - returns the row count per file stem
- `load_build(build_dir: Path, driver, mapping: dict) -> dict[str, int]`:
  - calls `clear_database`
  - creates constraints for every label
  - loads nodes, then relationships, in batches of 1000
  - converts the mapping's date properties with `date()`
  - returns counts read back per label, and per relationship type and endpoint labels
- `clear_database(driver, mapping)` keeps today's guard. The delete becomes `MATCH (n) WHERE NOT n:Investigation CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS`. Its errors are caught and reported as a failed load.
- `ask_neo4j_cq3(driver)` runs through `session.execute_read`.
- `reconcile(expected: dict[str, int], actual: dict[str, int], store: str) -> list[str]` returns lines such as `"Incident: 2 in the build, 1 in Neo4j"`. `load` prints the lines and returns 1 if there are any.
- A full rebuild of Neo4j still refuses a database that holds anything this project didn't create.

- [ ] **Step 1: Write the tests:**

```python
@pytest.mark.neo4j
def test_clear_keeps_investigations(neo4j_driver):
    with neo4j_driver.session() as s:
        s.run("CREATE (:Investigation {iri: 'i1'}), (:Incident {iri: 'x'})").consume()
    clear_database(neo4j_driver, MAPPING)
    with neo4j_driver.session() as s:
        labels = [r["l"] for r in s.run("MATCH (n) RETURN labels(n)[0] AS l")]
    assert labels == ["Investigation"]

@pytest.mark.neo4j
def test_load_from_files_reconciles(neo4j_driver, tiny_facts, tmp_path):
    expected = write_neo4j_rows(tiny_facts, {}, MAPPING, tmp_path)
    assert reconcile(expected, load_build(tmp_path, neo4j_driver, MAPPING), "Neo4j") == []

def test_reconcile_names_each_mismatch():
    assert reconcile({"Incident": 2, "Section": 1}, {"Incident": 1, "Section": 1}, "Neo4j") == ["Incident: 2 in the build, 1 in Neo4j"]

@pytest.mark.neo4j
def test_cq3_query_runs_read_only(neo4j_driver, monkeypatch, tmp_path):
    (tmp_path / "cq3.cypher").write_text("CREATE (:Probe) RETURN 1 AS number")
    monkeypatch.setattr(config, "QUERIES_DIR", tmp_path)
    with pytest.raises(neo4j.exceptions.ClientError):
        ask_neo4j_cq3(neo4j_driver)

def test_load_reports_a_stopped_database(monkeypatch, capsys, built_tiny):
    monkeypatch.setattr(config, "NEO4J_URI", "bolt://127.0.0.1:1")
    assert main(["load", "--build", built_tiny.build_id, "--no-graphdb"]) == 1
    assert "make up" in capsys.readouterr().err
```

  `built_tiny` comes from Task 15's conftest. Update `test_slice.py` too: `build_slice` no longer loads Neo4j, so `test_build_without_neo4j` gives way to `test_load_reports_a_stopped_database`, and `test_cq3_same_in_neo4j` loads with `load_build` before querying.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_neo4j_loader.py tests/test_reconcile.py tests/test_cli.py -q`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run:**
  1. `.venv/bin/pytest -q`
  2. `make up && make load`. Expected: the full build loads, and reconcile reports no mismatches. Expected node counts:
     - `Incident` 8,062, `EnforcementCase` 5,089 and `AllegedViolation` 17,852
     - `DecadeMileage` 50,937 and `MaterialMileage` 33,214
     - `Section`: 419, plus the stubs
  3. `make slice`, so the demo database is current.
- [ ] **Step 5: Commit:** "Load Neo4j from the build's files in batches, keep investigations, and reconcile every count".

---

### Task 17: GraphDB, the rules graph

**Files:**
- Create: `ontology/graphdb/repository.ttl`: repository `phmsa-kg`, rule set `rdfsplus-optimized`
- Create: `src/phmsa_kg/load/graphdb.py`
- Modify: `docker-compose.yml`: add a `graphdb` service under the Compose profile `graphdb`:
  - image `ontotext/graphdb:11.5.2`, port `127.0.0.1:7200:7200`
  - `GDB_JAVA_OPTS="-Xmx1536m -Dgraphdb.license.file=/opt/graphdb/secrets/graphdb.license"`
  - volume `graphdb-data:/opt/graphdb/home`, and `./secrets:/opt/graphdb/secrets:ro`
- Modify: `Makefile`: `up` starts GraphDB as well, when `secrets/graphdb.license` exists
- Modify: `.env.example` (`GRAPHDB_ADMIN_PASSWORD`, `GRAPHDB_READER_PASSWORD`), `src/phmsa_kg/config.py`, `src/phmsa_kg/cli.py` (`load` includes GraphDB, and `ask --store graphdb`), `tests/conftest.py` (`graphdb` fixture), `README.md` (GraphDB setup)
- Test: `tests/test_graphdb.py`

**Interfaces:**
- `config.GRAPHDB_URL = "http://localhost:7200"`, `config.GRAPHDB_REPOSITORY = "phmsa-kg"`, `config.GRAPHDB_LICENSE = ROOT / "secrets/graphdb.license"`. `graphdb_settings() -> tuple[str, str, str]` returns the URL, admin password and reader password.
- `graphdb_unavailable() -> str | None` returns None when GraphDB can be used, or the reason: `"no license key at secrets/graphdb.license"`, or `"GraphDB isn't reachable at …"`.
- `setup_graphdb() -> None` can be run again safely. It:
  - turns security on (`POST /rest/security` with `true`)
  - sets the admin password
  - creates the repository from `repository.ttl` if it's missing
  - creates the user `phmsa-reader`, with read rights on `phmsa-kg` only
- `load_graphdb(build_dir: Path) -> dict[str, int]`:
  - clears the repository (`DELETE /repositories/phmsa-kg/statements`)
  - `PUT`s each graph whose `graphdb` flag is true to `/repositories/phmsa-kg/rdf-graphs/service?graph=<iri>` as N-Triples
  - returns the explicit statement count per named graph, read back with SPARQL `FROM <http://www.ontotext.com/explicit>`
- `ask_graphdb(cq: str, incident: str | None = None) -> list[dict]` runs the same `queries/*.sparql` over HTTP, as `phmsa-reader`.
- `load` reconciles GraphDB's per-graph counts against `graphs.json`. When GraphDB is unavailable, it prints `GraphDB skipped: <reason>` and still loads Neo4j.
- Q3: `load` prints whether `GET /mcp` answers, and README records the result.

- [ ] **Step 1: Write the tests:**

```python
def test_load_skips_graphdb_without_a_license(monkeypatch, tmp_path, capsys, built_tiny):
    monkeypatch.setattr(config, "GRAPHDB_LICENSE", tmp_path / "missing.license")
    main(["load", "--build", built_tiny.build_id])
    assert "GraphDB skipped: no license key at" in capsys.readouterr().out

@pytest.mark.graphdb
def test_setup_twice_then_reader_cannot_write(graphdb):
    setup_graphdb(); setup_graphdb()
    response = sparql_update_as_reader("INSERT DATA { <urn:a> <urn:b> <urn:c> }")
    assert response.status in (401, 403)

@pytest.mark.graphdb
def test_graphdb_counts_match_the_build(graphdb, built_tiny):
    loaded = load_graphdb(built_tiny.out_dir)
    graphs = json.loads((built_tiny.out_dir / "graphs.json").read_text())
    assert loaded == {info["iri"]: info["triples"] for info in graphs.values() if info["graphdb"]}

@pytest.mark.graphdb
@pytest.mark.data
def test_cq1_same_in_graphdb_and_rdflib(graphdb, full_build):
    assert ask_graphdb("cq1") == ask("cq1", latest_graph(names=["ecfr"]))
```

  `sparql_update_as_reader(update)` is a test helper. It posts the update to `/repositories/phmsa-kg/statements` as `phmsa-reader`, and returns the HTTP response.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_graphdb.py -q`. Expected: the unit test fails, and the `graphdb` tests skip until the license key exists.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q`. Expected: PASS. When the license key arrives:
  1. Run `make up && make load && .venv/bin/pytest -m graphdb -q`. Expected: PASS.
  2. Record the `/mcp` result in README.
- [ ] **Step 5: Commit:** "Load the rules graph into GraphDB, with a read-only user, when its license key is present".

---

### Task 18: Independent verification, the answers at full scale, and CI fixtures

**Files:**
- Create: `src/phmsa_kg/verify.py`. It imports only pandas, openpyxl, rdflib, `neo4j` and `phmsa_kg.config`, which is checked by a test.
- Create: `src/phmsa_kg/snapshot/fixtures.py`
- Create: `tests/fixtures/data/`, generated by `phmsa-kg snapshot fixtures`
- Modify: `src/phmsa_kg/cli.py` (`verify` and `snapshot fixtures`), `Makefile` (`verify`), `queries/cq1.sparql` (numeric order), `README.md` ("Try it" now shows `build`, `load` and `verify`), `.github/workflows/ci.yml` (the fixture tests run without a marker)
- Test: `tests/test_verify.py`, `tests/test_fixture_build.py`, `tests/test_slice.py` (CQ3 compares every row across stores)

**Interfaces:**
- `Check(BaseModel)`: `name: str, passed: bool, detail: str`
- `verify_build(build_dir: Path, raw_dir: Path, neo4j_driver=None) -> list[Check]` makes four checks, porting the checks run by hand on Oct 26:
  - **significance:** the rule's answer against `SIGNIFICANT`, read straight from both raw files, for every incident
  - **CQ1:** sections and cross-references against the regulation XML, read with ElementTree and a plain section-number regex. The only differences allowed are measurements such as `114.3 mm`
  - **CQ3:** the same rows three ways: pandas over the raw files, SPARQL over the build's graphs, and Cypher over Neo4j when a driver is given
  - **counts:** node and relationship counts in Neo4j against the build's files
- `phmsa-kg verify [--build ID]` prints each check, and returns 1 if any check fails.
- `cq1.sparql` orders by `xsd:integer(STRBEFORE(?number, "."))`, then `xsd:integer(STRAFTER(?number, "."))`, and the same for `?refers_to`.
- `make_fixtures(data_dir: Path, out_dir: Path, operators: tuple[int, ...] = (11169, 31604)) -> None` writes `out_dir/raw/` in the snapshot's layout:
  - **incidents:** both files, with all columns but only these operators' rows, and the contact columns empty
  - **annual reports:** each year's workbook, with just the sheets the readers use
  - **enforcement:** these operators' case rows
  - **eCFR:** the three parts and their version lists unchanged. The dated parts are trimmed to the sections these cases cite, and the outline is trimmed to Parts 190–199

  It also writes `SHA256SUMS` and `snapshot.json` with the tag `fixtures-<tag>`, and refuses a snapshot whose contact check fails.

- [ ] **Step 1: Write the tests:**

```python
def test_verify_imports_nothing_from_the_pipeline():
    tree = ast.parse((config.ROOT / "src/phmsa_kg/verify.py").read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert {m for m in imported if m and m.startswith("phmsa_kg")} <= {"phmsa_kg", "phmsa_kg.config"}

def test_fixture_build_passes_every_check(tmp_path):
    result = build(data_dir=FIXTURES, build_dir=tmp_path)
    assert all(c.passed for c in verify_build(result.out_dir, FIXTURES / "raw")), "\n".join(c.detail for c in verify_build(result.out_dir, FIXTURES / "raw"))
    reasons = ask("cq2", latest_graph(tmp_path, names=["phmsa-incidents", "derived"]), incident="hl/20100181")
    assert {r["reason"] for r in reasons} == {"at least 50 barrels of another liquid", "cost of at least $50,000 in 1984 dollars"}

@pytest.mark.data
def test_answers_at_full_scale(full_build):
    cq2 = ask("cq2", latest_graph(names=["phmsa-incidents", "derived"]), incident="gt/20100070")
    assert {r["reason"] for r in cq2} == {"fatality or injury", "cost of at least $50,000 in 1984 dollars"} and cq2[0]["phmsa_flag"] is True
    cq3 = ask("cq3", latest_graph(names=["phmsa-incidents", "phmsa-enforcement", "ecfr", "vocabularies"]))
    assert [(r["number"], r["count"]) for r in cq3[:5]] == [("195.452", 13), ("195.402", 9), ("195.446", 8), ("191.5", 6), ("195.583", 5)]
    assert all(c.passed for c in verify_build(full_build.out_dir, config.RAW_DIR))
```

  `FIXTURES = config.ROOT / "tests/fixtures/data"`. In `test_slice.py`, `test_cq3_same_in_neo4j` now compares every row, not just the first.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_verify.py tests/test_fixture_build.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement**, then:
  1. Run `.venv/bin/phmsa-kg snapshot fixtures`, and check that `du -sh tests/fixtures/data` is under 3 MB.
  2. Confirm that `grep -r -E "@|\\bMR\\. " tests/fixtures/data/raw/*.txt` finds no contact details and no unscrubbed names.
- [ ] **Step 4: Run:**
  1. `.venv/bin/pytest -q && make verify`. Expected: every test passes, and every check reports `passed`.
  2. `.venv/bin/pytest -m "not data and not neo4j and not graphdb" -q`, which is what CI runs. Expected: the fixture tests pass with no `data/raw`.
  3. `make slice`, so the demo database is current.
- [ ] **Step 5: Commit:** the code and `tests/fixtures/data/`: "Independent verification of every answer, and CI fixtures that keep the joins intact".

---

## The maintainer's steps in this plan

1. **Task 5:** confirm the name review and approve publishing `data-2026-11`. This takes about 15 minutes.
2. **Task 15:** read the first full build's link-check table and accept the baselines.
3. **Task 17:** put the GraphDB license key at `secrets/graphdb.license` when it arrives. Until then the GraphDB tests skip, and the rdflib fallback answers every SPARQL question.

## Not in this plan

These belong to plan 2b, or later (spec section 10):
- per-mile rates, as-of features, GDS, the risk score and the backtest (test 1)
- CQ4 to CQ7
- the 200-narrative pilot (test 2), the read-all decision, and narrative chunks with embeddings
- reading the final orders for outcomes (test 5), and the maintainer's review of the manufacturer table: both at release
- checking the OWL significance class with a DL reasoner, reported with test 4 at release
- the MCP servers, the agents and the app: milestone 5 onward
