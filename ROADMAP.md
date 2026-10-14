# Roadmap

This page shows where the PHMSA Knowledge Graph stands and what comes next. The milestones and their components (① to ⑪) follow the [architecture](docs/architecture/architecture.md#roadmap). Checked items are done.

| Milestone | Target | Status |
|---|---|---|
| [1. Data foundation](#1-data-foundation) | Oct 8 | Done |
| [2. Design](#2-design) | Week of Oct 5 | In progress |
| [3. First build](#3-first-build) | Oct 26 | Planned |
| [4. Second build](#4-second-build) | Nov 16 | Planned |
| [5. Release 1.0](#5-release-10) | Dec 7 | Planned |

## 1. Data foundation

*Components ① and ②. Done.*

- [x] Download the four public sources:
  - PHMSA's flagged incident files
  - annual reports
  - enforcement cases
  - 49 CFR Parts 192 and 195, with each section's change history
- [x] Remove the names and contact details of the people who filed reports
- [x] Profile every source and measure how the sources join ([data profile](docs/data/data-profile.md))
- [x] Publish the snapshot as the release `data-2026-10`, with `data/SHA256SUMS` in git ([data/README.md](data/README.md))

## 2. Design

*Component ④ in full, plus schemas, tool contracts and the evaluation design. In progress.*

- [x] Architecture v0.1: components, data flow, interfaces and decisions
- [x] Architecture v0.2, revised from the data profile. It adds:
  - alleged violations, dated rule versions and scoped defined terms
  - link checks as a build gate
  - Claude Haiku 5.5 within a $30 LLM budget
- [ ] Design spec in `docs/design/`, covering:
  - the full knowledge model
  - schemas
  - tool contracts
  - the evaluation design, including how the backtest treats Type C gathering lines
- [ ] Build plan, task by task
- [ ] Add 49 CFR Part 191, and the earlier wording of sections changed since 2017, to the next data snapshot

## 3. First build

*Components ② to ⑦. Target Oct 26.*

- [ ] Project setup: package, pinned dependencies, Makefile, Docker Compose for GraphDB and Neo4j, and CI on small sample fixtures
- [ ] A first slice end to end: a few operators with their incidents, cases, mileage and cited sections, in both stores, answering two or three competency questions
- [ ] Ingest all sources, and parse 49 CFR into sections, paragraphs, cross-references, scoped terms and dated versions
- [ ] The ontology in Protégé, with the SKOS vocabularies, SHACL shapes and the Neo4j mapping
- [ ] Facts and IRIs, the SHACL gate and the link checks; load both stores and reconcile their counts
- [ ] Per-mile rates, as-of features, graph analytics and the risk-ranking backtest
- [ ] The 200-narrative pilot: measure test 2, then decide whether to read all 8,028 narratives
- [ ] Final-order sample: extract the outcome of each alleged violation (test 5)

**Done when** CQ1 to CQ7 are answered from the graphs, the SHACL gate and link checks pass, and test 2 is measured.

## 4. Second build

*Components ⑧ to ⑪. Target Nov 16.*

- [ ] The domain MCP server and its 15 tools, with the GraphDB and Neo4j MCP servers set up read-only
- [ ] A single agent with the evidence ledger and the citation check
- [ ] The supervisor and four specialists, on the same tools
- [ ] The Streamlit planner app
- [ ] The evaluation harness for tests 1 to 6

**Done when** CQ8 briefs work and test 6 compares the single agent and the multi-agent system with plain vector RAG.

## 5. Release 1.0

*Target Dec 7.*

- [ ] All seven tests reported in `docs/evaluation/`
- [ ] Hardening: failure handling, and cost and trace reports
- [ ] A comparison of the local deployment with a hosted one
- [ ] Release notes and a published summary of the results

## Later

- More CFR parts: 193 (LNG), 199 (drug and alcohol testing), 194 (oil spill response plans) and 190 (enforcement procedures)
- Gas distribution incidents
- Incremental loads instead of full rebuilds
- Ownership history for operators whose IDs change when a pipeline is sold

## Budget

LLM spend is capped at $30 for the whole project. The current plan projects about $6 on Claude Haiku 5.5 (see the [cost estimate](docs/architecture/architecture.md#cost)).
