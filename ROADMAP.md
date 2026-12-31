# Roadmap

This page shows where the PHMSA Knowledge Graph stands and what comes next. The milestones follow the approved [design spec](docs/design/design-spec.md#10-build-order-and-milestones), and the components (① to ⑪) follow the [architecture](docs/architecture/architecture.md). Checked items are done.

| Milestone | Target | Status |
|---|---|---|
| [1. Data foundation](#1-data-foundation) | Oct 8 | Done |
| [2. Design](#2-design) | Oct 25 | Done |
| [3. First build: the slice](#3-first-build-the-slice) | Oct 26 | Done |
| [4. Core complete](#4-core-complete) | Nov 9 | Done |
| [5. Second build: the agents](#5-second-build-the-agents) | Nov 16 | Done |
| [6. Release 1.0](#6-release-10) | Dec 7 | Done |

## 1. Data foundation

*Components ① and ②. Done.*

- [x] Download the four public sources:
  - PHMSA's flagged incident files
  - annual reports
  - enforcement cases
  - 49 CFR Parts 192 and 195, with each section's change history
- [x] Remove the names and contact details of the people who filed reports
- [x] Profile every source and measure how the sources join ([data profile](docs/data/data-profile.md))
- [x] Publish the snapshot as the release `data-2026-10`, with `data/SHA256SUMS` in git ([data/README.md](data/README.md)). It has since been withdrawn: `data-2026-11` replaces it and removes names from the narratives

## 2. Design

*Done.*

- [x] Architecture v0.1, then v0.2 revised from the data profile
- [x] The [design spec](docs/design/design-spec.md), approved on October 25: the knowledge model, the pipeline, the stores, tools and agents, and the evaluation design
- [x] The [plan for the first slice](docs/design/plan-01-slice.md), task by task
- [x] Architecture v0.3, updated to match the spec

## 3. First build: the slice

*Components ② to ⑥ for four operators. Done.*

- [x] Project setup: package, Makefile, Docker Compose for Neo4j, and CI
- [x] Read incidents, enforcement cases, alleged violations and pipe mileage for four hazardous liquid operators (Enbridge, Enterprise Crude, Buckeye, Mid-Valley)
- [x] Parse 49 CFR Parts 192 and 195 into sections and cross-references, with title-only stubs for cited sections in other parts
- [x] The first OWL ontology, the SKOS cause and violation-category vocabularies, and SHACL shapes as a build gate
- [x] PHMSA's significance definition as SHACL-AF rules, matching PHMSA's own flag on every incident in the slice
- [x] Load the same facts into Neo4j, keyed by IRI
- [x] Answer CQ1 to CQ3, with CQ3 answered the same way in both stores

## 4. Core complete

*Components ② to ⑦ for all the data. Target Nov 9. Done.*

- [x] Reproducible builds: dependencies installed from the lock file, the snapshot checked against its SHA256 sums, and the snapshot tag and code commit recorded in each build
- [x] CI on small sample fixtures: two operators' data, built and checked in CI, and `make verify`, which re-derives the answers from the raw files
- [x] Snapshot `data-2026-11`: Part 191, the earlier wording of changed sections, the final-order sample, and names scrubbed from narratives
- [x] All incidents (hazardous liquid and gas), all cases and alleged violations, and mileage by installation decade: 8,062 incidents, 5,089 cases and 50,937 mileage records in RDF and Neo4j, and the project's significance rule agrees with PHMSA's flag on every incident
- [x] CQ4 by installation decade: incidents per 1,000 mile-years, in Cypher and checked against the facts (and by material, and by manufacturer as counts and shares)
- [x] Mileage by material
- [x] Paragraphs, defined terms with their scope, and dated section versions
- [x] The link checks as a build gate, with accepted baselines
- [x] GraphDB Free as the rules store, loaded on 2026-11-30 (the rule tools fall back to rdflib without it)
- [x] Provenance on every fact (a named graph per source, with PROV-O) and operator aliases
- [x] The manufacturer table, reviewed: drafted by Claude and checked by the maintainer ([test 3](docs/evaluation/test-3-names.md))
- [x] Per-mile rates, as-of features, an interpretable risk score and the risk-ranking backtest (test 1, [report](docs/evaluation/test-1-backtest.md))
- [x] Graph analytics in Neo4j Graph Data Science: communities of companies with similar failure causes (CQ5), look-alike companies and the large-penalty check (CQ6), and the most central rule sections
- [x] The 200-narrative pilot (test 2) and the read-all decision: 89.4% of the checked findings were correct, under the 90% bar, so there is no read-all ([report](docs/evaluation/test-2-narratives.md))

**Done when** CQ1 to CQ7 are answered from the graphs, the gates pass, test 1 is run, and test 2 is measured.

## 5. Second build: the agents

*Components ⑧ to ⑩. Target Nov 16. Done.*

- [x] The domain MCP server: 22 tools, with the free-form `cypher` and `sparql` tools guarded, and saved investigations (`saved_by`)
- [x] The official Neo4j MCP server set up read-only, and the MCP clients page ([docs/mcp-clients.md](docs/mcp-clients.md))
- [x] The GraphDB MCP proxy against a live GraphDB
- [x] A single agent with the evidence ledger and the citation check
- [x] The supervisor, three specialists and a report writer, on the same tools
- [x] Live briefs from both setups
- [x] Test 6: the agents against vector and hybrid search on 80 reviewed questions ([report](docs/evaluation/test-6-questions.md)), and once more on 40 fresh ones ([report](docs/evaluation/test-6-fresh.md))

**Done when** CQ8 briefs work from both agent setups.

## 6. Release 1.0

*Target Dec 7. Done.*

- [x] The Streamlit planner app
- [x] Hardening: a spend guard shared by every checkout, traces, a result cache, batches and a cost report
- [x] A written comparison of the local deployment with a hosted one ([docs/evaluation/deployment-comparison.md](docs/evaluation/deployment-comparison.md)), measured on the release build
- [x] Reports for all seven tests in `docs/evaluation/`
- [x] The final-order outcomes: 103 hand-labelled outcomes in the graph, and test 5 scores the model against the labels
- [x] Release notes ([docs/release-notes/1.0.md](docs/release-notes/1.0.md)) and the results in the README
- [x] The snapshot `data-2026-11` published as a release, and the version tagged 1.0. `data-2026-12` has since replaced the snapshot: the same data, with the reviewed names removed from every record ([data/README.md](data/README.md))

## Later

- More CFR parts: 193 (LNG), 199 (drug and alcohol testing), 194 (oil spill response plans) and 190 (enforcement procedures)
- Gas distribution incidents
- Incremental loads instead of full rebuilds
- Ownership history for operators whose IDs change when a pipeline is sold

## Budget

LLM spend is capped at $30 for the whole project. The plan projects about $6 on Claude Haiku 5.5 (see the [cost estimate](docs/architecture/architecture.md#cost)). The first slice makes no LLM calls, and the agents and the model-based tests are the only code that does. Every call goes through one spend guard that stops at $25. All the live runs together cost $6.71 ([costs](docs/evaluation/costs.md)).
