# Plan 2c: Graph Analytics

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Answer three more competency questions from the full graph, with results a person can see:
- **CQ4:** incident rates by installation decade
- **CQ5:** communities of companies with similar failure causes
- **CQ6:** look-alike companies, and companies that resemble those later given large penalties

It also adds the most central rule sections, and gives the agent tools for communities and look-alikes.

**Architecture:**
- **Neo4j Graph Data Science (GDS) runs inside the existing Neo4j container.** It is the free plugin, version 2.13, which works on Neo4j 5.26 Community.
- **Every algorithm runs on a uniquely named in-memory projection** that is dropped afterwards, with `concurrency: 1` and a fixed seed, so results repeat.
- **Results a planner needs are saved:** `Community` nodes and `SIMILAR_TO` relationships, written only by explicit `--save` commands, like the risk assessments.
- **The agent's tools read them with plain read-only Cypher.**
- **CQ4 is Cypher.** An independent Python computation over `facts.json` checks it.

**Tech Stack:** Python 3.12, pandas, the `neo4j` driver, Neo4j 5.26 Community with GDS 2.13, pytest, ruff and mypy.

**Spec:** [`design-spec.md`](design-spec.md), sections 5.4 (analytics: communities for CQ5, look-alikes for CQ6, centrality over the rule cross-reference graph), D15 (time is explicit) and D20 (the answer key). The competency questions are in the [architecture](../architecture/architecture.md#competency-questions).

**Where this plan sits:** it follows [plan 2b](plan-02b-full-scale-first.md), on branch `graph-analytics`, cut from `full-data` at b47da03. It covers the graph-analytics part of "Core complete".
- **CQ4's material and manufacturer parts** wait for material mileage and the manufacturer table, which plan 2b deferred.
- **The rules graph, GraphDB and the narrative pilot** come in later plans.

## Global Constraints

- **Time is explicit (D15).** Every analytics function takes `as_of` and ignores incidents and cases dated after it. The default `as_of` is the last incident date, 2026-08-31. The look-alike check uses 2021-12-31, the backtest's cutoff.
- **The answer key (D20):** nothing reads `phmsa_significant_flag`.
- **Repeatable results:**
  - every GDS algorithm runs with `concurrency: 1`
  - every algorithm that takes a seed gets `randomSeed: 42`
  - Louvain has no seed and is deterministic at `concurrency: 1`
  - output is sorted with explicit tie-breaks
- **Projections:**
  - every projection is named `phmsa-<purpose>-<8 hex chars>` and dropped in a `finally` block, so a failure never leaves one behind
  - Neo4j's heap is 1.5 GB while GDS runs (spec D41)
- **Writes:** only `communities --save` and `lookalikes --save` (and the existing `rank --save`) write to Neo4j. Each replaces its own earlier output for the same system and `as_of`. The agent's tools stay read-only.
- **Neo4j tests clear the shared local database.** Afterwards, restore it with `make demo-db` (Task 1). Before running them, check that no other process is using Neo4j. A test that only reads uses the new non-clearing fixture.
- **No LLM calls.** This plan needs no API key.
- **Committed files present a standalone open-source project.**
- **Lean execution:** stick to the brief, run focused tests while working, run the full suite once before committing, and do no extra verification.

## Review Focus

1. **A company with a few incidents gets a one-cause profile and looks like everyone with that cause.** Profiles need at least `MIN_INCIDENTS = 5` incidents up to `as_of`, and look-alikes need 5 incidents or `MIN_CASES = 3` cases. Pinned in Task 3 by `test_small_operators_are_left_out`.
2. **Future facts leaking into a profile.** An incident or case dated after `as_of` must change nothing. Pinned in Task 3 by `test_communities_ignore_the_future` and in Task 4 by `test_lookalikes_ignore_the_future`.
3. **A projection left behind after an error,** or a second run clashing with it. Each projection has a unique name and is dropped in `finally`. Pinned in Task 3 by `test_communities_repeat_exactly`, which also covers determinism.
4. **The two incorporation-by-reference sections (§192.7, §195.3) dominate rule centrality.** Nearly every section refers to them, so they are left out of the ranking and named in the output. Pinned in Task 3 by `test_central_rules_leave_out_incorporation_sections`.
5. **CQ4 at the edges:** incidents with no installation year are left out and counted in a coverage line. Incidents after 2025 are left out, because mileage ends in 2025. Gathering is never mixed into gas transmission. Pinned in Task 2 by `test_decade_rates_at_the_edges`.

---

### Task 1: GDS in Docker Compose, one project name, and `make demo-db`

**Files:**
- Modify: `docker-compose.yml`, `Makefile`, `README.md` (the setup and test notes), `tests/conftest.py`
- Test: `tests/test_gds.py`

**Interfaces:**
- **`docker-compose.yml`:**
  - a top-level `name: graph_course`, so `make up` from any checkout or worktree manages the same container and volume
  - Neo4j environment: `NEO4J_PLUGINS: '["graph-data-science"]'`, with `NEO4J_server_memory_heap_initial__size` and `NEO4J_server_memory_heap_max__size` both `1536M`
  - the page cache stays at 512M
- **`Makefile`:** `demo-db` runs, in order, `.venv/bin/phmsa-kg build --all`, `.venv/bin/phmsa-kg backtest` and `.venv/bin/phmsa-kg rank --state TX --system hl --save`. Tasks 3 and 4 add their `--save` steps.
- **`tests/conftest.py`:** a new fixture `neo4j_reader` gives a driver without clearing the database, and skips when Neo4j is down.

- [ ] **Step 1: Write the test:** `@pytest.mark.neo4j test_gds_is_installed(neo4j_reader)`: `RETURN gds.version()` starts with `"2."`.
- [ ] **Step 2: Run** it. It may already pass, because the running container was started with the plugin. If so, record that.
- [ ] **Step 3: Implement.** Then run `make up` and confirm that `docker compose ls` still shows the single project `graph_course`, that the container restarted with the plugin, and that the node count is unchanged (86,255).
- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_gds.py -q`, then `.venv/bin/pytest -q -m "not neo4j and not llm"`. Expected: PASS.
- [ ] **Step 5: Commit:** "Run Neo4j with Graph Data Science, under one Compose project, and add make demo-db".

---

### Task 2: CQ4, incident rates by installation decade

**Files:**
- Create: `src/phmsa_kg/analytics/rates.py`, `queries/cq4.cypher`
- Modify: `src/phmsa_kg/ask.py` (`ask_neo4j_cq4`), `src/phmsa_kg/cli.py`
- Test: `tests/test_rates.py`

**Interfaces:**
- **`DECADES_KNOWN`:** the mileage reader's `DECADES` without `"unknown"`. `decade_of(year: int) -> str` gives `"pre-1940"` for years before 1940, and `f"{year // 10 * 10}s"` otherwise.
- **`decade_rates(facts: FactSet, system: Literal["hl", "gt"], state: str | None = None, first_year: int = 2010, last_year: int = 2025) -> pd.DataFrame`,** indexed by decade in `DECADES_KNOWN` order, with columns `incidents`, `mile_years` and `rate`:
  - **`incidents`:** line-pipe incidents with `system == system`, dated from `first_year`-01-01 to `last_year`-12-31, with a known `installation_year` (and the state, if given).
  - **`mile_years`:** the sum of `by_decade[decade]` over that system's `DecadeMileage` records for report years `first_year` to `last_year` (and the state, if given).
  - **`rate`:** `1000 * incidents / mile_years`, or NaN when there are no mile-years.
- **`decade_coverage(facts, system, state=None, first_year=2010, last_year=2025) -> tuple[int, int]`:** (line-pipe incidents with a known installation year, all line-pipe incidents), over the same window.
- **`queries/cq4.cypher`:** parameters `$system`, `$state` (null means national), `$first_year` and `$last_year`. It returns `decade, incidents, mile_years, rate` in decade order, by the same rules. `ask_neo4j_cq4(driver, system, state=None)` runs it.
- **CLI:** `phmsa-kg ask cq4 --system hl|gt [--state TX]` answers from Neo4j with Cypher, whatever `--store` says, and prints the coverage line, for example "1,438 of 1,840 line-pipe incidents have an installation year".

- [ ] **Step 1: Write the tests:**
  - `test_decade_rates_at_the_edges`, on a small FactSet:
    - one incident with no installation year: left out, but counted in coverage
    - one incident dated 2026: left out
    - one gas gathering (`gg`) incident: never counted for `gt`
    - a state filter
    - expected rates computed by hand
  - `@pytest.mark.neo4j test_cq4_cypher_matches_python`: load that FactSet with the loader, and check that `ask_neo4j_cq4` equals `decade_rates` for both systems.
  - `@pytest.mark.data test_decade_rates_on_the_build`: `decade_rates(load_facts(), "gt")` gives these values (rates within 0.0005, mile-years within 1):

    | System | Decade | Incidents | Mile-years | Rate |
    |---|---|---|---|---|
    | gt | pre-1940 | 57 | 122,049 | 0.467 |
    | gt | 1990s | 38 | 477,255 | 0.080 |
    | hl | 2010s | 300 | 482,485 | 0.622 |

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_rates.py -q -m "not neo4j"`. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite once (`-m "not llm"`, which includes the Neo4j test), then `make demo-db`, then `.venv/bin/phmsa-kg ask cq4 --system gt`. Expected: PASS, and the gas table prints. Report both national tables.
- [ ] **Step 5: Commit:** "Answer CQ4: incident rates by installation decade, in Cypher, checked against the facts".

---

### Task 3: CQ5 communities, and the most central rule sections

**Files:**
- Create: `src/phmsa_kg/analytics/graph.py`
- Modify:
  - `src/phmsa_kg/load/neo4j_loader.py` (`EXTRA_LABELS` adds `Community`; `save_communities`)
  - `src/phmsa_kg/cli.py`
  - `Makefile` (`demo-db` adds `communities --system hl --save` and `communities --system gt --save`)
- Test: `tests/test_graph_analytics.py`

**Interfaces:**
- **Constants:** `MIN_INCIDENTS = 5`, `SEED = 42`, `AS_OF_LATEST = date(2026, 8, 31)` and `INCORPORATION_SECTIONS = ("192.7", "195.3")`.
- **`projection(driver, purpose: str)`** is a context manager. It yields a fresh name `phmsa-<purpose>-<uuid4 hex[:8]>`, and drops that graph on exit with `gds.graph.drop(name, false)`.
- **`operator_communities(driver, system: Literal["hl", "gt"], as_of: date = AS_OF_LATEST) -> list[dict]`:**
  - **Projection:** each operator with at least `MIN_INCIDENTS` incidents of that system dated up to `as_of`, linked to the cause categories of those incidents. A category is the top of the cause hierarchy, through `BROADER`. Each link's `weight` is that category's share of the operator's incidents.
  - **Similarity:** `gds.nodeSimilarity.mutate` with `topK: 10`, `similarityCutoff: 0.5`, `relationshipWeightProperty: 'weight'`, mutating `SIMILAR` with the property `score`.
  - **Communities:** `gds.louvain.stream` over `SIMILAR`, weighted by `score`.
  - **Output:** communities of 2 or more operators, numbered 1, 2 … by size (descending) and then by smallest operator ID. Each is `{"community": n, "size", "members": [operator_id ascending], "top_causes": [{"cause": label, "share": float}] (3, by share of the members' pooled incidents)}`.
  - Operators in no community are counted separately (`unclustered`).
- **`save_communities(driver, communities, system, as_of) -> int`:**
  - It deletes the `Community` nodes for that system and `as_of` first.
  - It then MERGEs `(:Community {iri: id/community/{system}/{as_of}/{n}})` with `system`, `as_of`, `size`, `top_causes` (labels) and `top_shares`.
  - It links each member as `(:Operator)-[:IN_COMMUNITY]->(:Community)`, and returns the number of links.
- **`central_rules(driver, part: int | None = None, k: int = 10) -> dict`:**
  - **Graph:** sections and their `REFERS_TO` links, leaving out `INCORPORATION_SECTIONS` as nodes.
  - **Ranking:** `gds.pageRank.stream` with `dampingFactor: 0.85`.
  - **Output:** `{"rules": [{"number", "title", "score", "citations"}] (top k, optionally one part), "left_out": [{"number", "referenced_by"}]}`. `citations` counts the alleged violations that `CITES` the section, and `referenced_by` counts the sections that refer to a left-out section.
- **CLI:**
  - `phmsa-kg communities --system hl|gt [--as-of YYYY-MM-DD] [--save]` prints each community: its size, top causes with shares, and its 5 members with the most incidents (by name). It also prints the unclustered count.
  - `phmsa-kg central-rules [--part 192|195] [-k 10]` prints the table and a note on the left-out sections.

- [ ] **Step 1: Write the tests.** All are `@pytest.mark.neo4j`. A builder in the test file makes a FactSet:
  - three operators whose incidents are all external corrosion
  - three whose incidents are all excavation damage
  - each with 6 incidents
  - one more operator with 3 incidents
  - and sections where §195.3 is referred to by every other section

  Load it with the loader, then check:
  - `test_operator_communities_find_the_two_groups`: 2 communities of 3, each with its cause at a share of 1.0
  - `test_small_operators_are_left_out`: the 3-incident operator is in no community and not counted in `unclustered`, because it was never profiled
  - `test_communities_ignore_the_future`: adding excavation incidents dated after `as_of` to a corrosion operator changes nothing
  - `test_communities_repeat_exactly`: two runs give equal results, and `gds.graph.list()` holds no `phmsa-` graph afterwards
  - `test_central_rules_leave_out_incorporation_sections`: §195.3 is not in `rules`, and is in `left_out` with its count
  - `test_save_communities_replaces`: saving twice leaves one set of nodes
- [ ] **Step 2: Run** them. Expected: an ImportError.
- [ ] **Step 3: Implement.** Check the GDS 2.13 procedure signatures against `CALL gds.list()` on the running server before relying on any configuration key.
- [ ] **Step 4: Run** the full suite once (`-m "not llm"`), then `make demo-db`. Then run:
  - `.venv/bin/phmsa-kg communities --system hl`
  - `.venv/bin/phmsa-kg communities --system gt`
  - `.venv/bin/phmsa-kg central-rules -k 10`

  Report the community counts with the first 3 communities of each system, and the top 10 rules.
- [ ] **Step 5: Commit:** "Answer CQ5: communities of companies with similar failure causes, and the most central rule sections".

---

### Task 4: CQ6, look-alike companies and the large-penalty check

**Files:**
- Modify:
  - `src/phmsa_kg/analytics/graph.py`
  - `src/phmsa_kg/load/neo4j_loader.py` (`save_similarities`)
  - `src/phmsa_kg/cli.py`
  - `Makefile` (`demo-db` adds `lookalikes --save`)
- Test: `tests/test_graph_analytics.py`

**Interfaces:**
- **Constants:** `MIN_CASES = 3`, and `PENALTY_PERCENTILE = 0.9`.
- **`embed_operators(driver, as_of)`** is internal. It projects one undirected graph with two kinds of operator link:
  - **Operators:** those with at least `MIN_INCIDENTS` incidents (any system) or at least `MIN_CASES` cases, dated up to `as_of`.
  - **Cause links:** operator to cause category, weighted by the share of its incidents up to `as_of`.
  - **Violation links:** operator to violation category, weighted by the share of its alleged violations in cases opened up to `as_of`.
  - **Embedding:** `gds.fastRP.mutate` with `embeddingDimension: 64`, `iterationWeights: [0.0, 1.0, 1.0]`, `relationshipWeightProperty: 'weight'` and `randomSeed: 42`.
- **`similar_operators(driver, operator_id: int, k: int = 5, as_of: date = AS_OF_LATEST) -> list[dict]`:**
  - It ranks the other embedded operators by their exact cosine similarity to this one over the FastRP embeddings, computed in Python, not estimated.
  - It returns `[{"operator_id", "name", "similarity"}]` for that operator, sorted by similarity (descending) and then by ID.
  - It returns `[]` for an operator that wasn't embedded.
  - Scores repeat exactly on one loaded database, but FastRP draws each node's random vector from its Neo4j ID as well as the seed, so after a rebuild the scores, and the order of near-ties, can shift slightly.
- **`penalty_lookalikes(driver, as_of: date = date(2021, 12, 31), k: int = 5) -> dict`:**
  - **Threshold:** the `PENALTY_PERCENTILE` of `assessed_penalty > 0` over cases opened up to `as_of`.
  - **Targets:** embedded operators with a case opened after `as_of` whose assessed penalty meets the threshold.
  - **Look-alikes:** for each target, its k most similar embedded operators that are not targets.
  - **Check:** `hit_rate` is the share of distinct listed look-alikes with any assessed penalty in a case opened after `as_of`. `base_rate` is the same share over all embedded non-target operators.
  - **Returns:** `{"as_of", "threshold", "targets": [{"operator_id", "name", "lookalikes": [...]}], "hit_rate", "base_rate", "embedded": n}`.
- **`save_similarities(driver, links, as_of) -> int`:**
  - `links` gives, for each operator ID, its most similar operators, most similar first, as `{operator_id, similarity}`.
  - It deletes the `SIMILAR_TO` relationships for that `as_of` first.
  - For every operator in `links`, it writes `(:Operator)-[:SIMILAR_TO {score, as_of, rank}]->(:Operator)` to each of its neighbours, and returns the count.
- **CLI:**
  - `phmsa-kg lookalikes --operator N [-k 5] [--as-of …]`
  - `phmsa-kg lookalikes --penalized [--as-of 2021-12-31] [-k 5]`, which prints the threshold, the targets with their look-alikes, and "look-alikes later penalized: X% against Y% of all companies"
  - `phmsa-kg lookalikes --save`, which saves look-alikes as of `AS_OF_LATEST`

- [ ] **Step 1: Write the tests.** All are `@pytest.mark.neo4j`, extending Task 3's builder with cases and alleged violations:
  - `test_identical_profiles_are_each_others_top_lookalike`
  - `test_lookalikes_ignore_the_future`: a case opened after `as_of` changes neither the threshold nor any profile
  - `test_penalty_lookalikes_exclude_targets`, with hit and base rates computed by hand on the builder's data
  - `test_save_similarities_replaces`
- [ ] **Step 2: Run** them. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Check the FastRP configuration keys against `gds.list()`, including how a Cypher projection declares undirected relationships in GDS 2.13.
- [ ] **Step 4: Run** the full suite once (`-m "not llm"`), then `make demo-db`, then `.venv/bin/phmsa-kg lookalikes --penalized` and `.venv/bin/phmsa-kg lookalikes --operator 11169`. Report the threshold, the number of targets, and the hit rate against the base rate, as it comes out.
- [ ] **Step 5: Commit:** "Answer CQ6: look-alike companies, and how often look-alikes of later-penalized companies were penalized too".

---

### Task 5: Agent tools for communities and look-alikes

**Files:**
- Modify: `src/phmsa_kg/agents/tools.py`, `src/phmsa_kg/agents/single.py` (`INVESTIGATOR_PROMPT`: one sentence each on the two tools)
- Test: `tests/test_tools.py`

**Interfaces:**
- **`DomainTools.operator_community(operator_id: int, system: str)`** reads the operator's saved `Community` for that system at the latest `as_of`: community number, size, top causes with shares, and up to 10 member names. The sources are the community IRI and the member IRIs. It returns `{"found": false}` when there is none.
- **`DomainTools.similar_operators(operator_id: int, k: int = 5)`** reads the saved `SIMILAR_TO` links at the latest `as_of`: operator ID, name and similarity, by rank. The sources are operator IRIs. It returns `{"found": false}` when there are none.
- **Both are like the other tools:** one read transaction, a 10-second timeout, at most 50 rows, and every result recorded in the ledger first. `investigate` registers them as two more `beta_tool` wrappers.

- [ ] **Step 1: Write the tests:**
  - stub-driver unit tests for both tools: found and not found, with the ledger recording each call
  - one `@pytest.mark.neo4j` test against saved Task 3/4 output on the builder's data
- [ ] **Step 2: Run** them. Expected: they fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite once (`-m "not llm"`), then `make demo-db`. Expected: PASS.
- [ ] **Step 5: Commit:** "Give the agent read-only tools for a company's community and its look-alikes".

---

### Task 6: Show the results

**Files:** `README.md`, `ROADMAP.md`, `queries/browser/` (new: three ready-to-paste Neo4j Browser queries). No code.

- [ ] **Step 1: Write `queries/browser/`:**
  - `communities.cypher`: one community and its members' cause links, drawn as a graph
  - `lookalikes.cypher`: an operator and its `SIMILAR_TO` neighbours
  - `central-rules.cypher`: the top sections and their cross-references

  Run each once in `cypher-shell`, and confirm it returns rows.
- [ ] **Step 2: README "Results so far"** gains:
  - CQ4's national decade tables for both systems, with the coverage lines and one plain sentence on the U-shaped pattern
  - the community counts, with the two largest communities' top causes
  - the top 5 central rules, with the left-out note
  - the look-alike check's numbers, stated as they came out
  - the new commands, and `make demo-db`
- [ ] **Step 3: ROADMAP:** tick graph analytics (CQ5, CQ6, centrality) and CQ4's decade part. Keep CQ4's material and manufacturer parts open.
- [ ] **Step 4: Commit:** "Report CQ4 to CQ6 and the central rules".
