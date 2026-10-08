# Pipeline Safety Knowledge Graph: Architecture

**Status:** Draft v0.1 for review · **Date:** 2026-09-29 · **Author:** Hemanth Rayudu
**Related documents:** [Business overview](../business-overview.md) · [Data profile](../data/data-profile.md)

> **How to read this document**
> - The circled numbers (① to ⑪) match the numbered badges in Figure 1. Each numbered part has its own section under [Components](#components).
> - **Agreed** means the decision is settled (for example, the two-store design and the agent roles).
> - **Proposed** means this document introduces it and it is still open for review. All decisions are collected in the [decision log](#key-decisions).
> - The figures are PNG images in [`figures/`](figures/).

## Contents

- [Summary](#summary)
- [What the system must do](#what-the-system-must-do)
- [Design principles](#design-principles)
- [Components](#components) ① to ⑪
- [How data moves](#how-data-moves): build time, query time, evaluation runs
- [Knowledge model and identifiers](#knowledge-model-and-identifiers)
- [Interfaces](#interfaces): MCP tools, evidence, brief and extraction formats
- [Key decisions](#key-decisions)
- [Cross-cutting concerns](#cross-cutting-concerns): provenance, security, failures, observability, cost
- [Deployment and repository layout](#deployment-and-repository-layout)
- [Size estimates](#size-estimates)
- [Risks and open questions](#risks-and-open-questions)
- [Roadmap](#roadmap)
- [References](#references)

---

## Summary

The system helps a PHMSA inspection planner decide where to inspect next. It turns four public sources into one knowledge graph:
- pipeline incident reports
- enforcement cases
- operator annual reports
- the federal pipeline safety rules (49 CFR Parts 192 and 195)

It then answers questions through AI agents that must cite a source for every claim.

The design follows one rule: **one ontology, one pipeline, two stores, each doing what it is best at.**

- **One ontology** (built in Protégé) is the contract. It defines every entity type, gives each entity a stable IRI, and generates the SHACL shapes and the Neo4j mapping.
- **One construction pipeline** turns dated snapshots of the public data into validated facts. It uses an LLM for the free text and writes the same facts to both stores.
- **Two stores split by strength.**
  - **GraphDB** holds the rules, the ontology and the reasoning. That side needs precise meaning.
  - **Neo4j** holds the incident network, graph analytics and vector search. That side needs pattern-finding.
  - Operators, incidents and rule sections carry the same IRI in both.
- **Agents reach data only through MCP tools.** A supervisor delegates to four specialists. Every tool result enters an *evidence ledger*, and code checks that each claim in the brief cites ledger items before the planner sees it.
- **Evaluation is part of the architecture**, not an afterthought. The same tools and agents run against gold question sets, with baselines, so every improvement is measured.

![Figure 1. Architecture overview: public data flows through one validated pipeline into two stores that share IRIs; agents reach the stores only through MCP tools; every answer is cited.](figures/architecture-overview.png)

*Figure 1. Architecture overview.*
- **Blue arrows** are the batch build.
- **Dark arrows** are a planner's question and its answer.
- **Orange arrows** are evaluation runs.


---

## What the system must do

### Functional requirements

| ID | The system must | Serves |
|---|---|---|
| FR1 | Answer the eight competency questions (CQ1–CQ8, below) | Business question |
| FR2 | Rank operators (and asset groups) for inspection, for a given state, system type and date | CQ8 |
| FR3 | Explain every ranking with reasons and the 49 CFR sections to check | CQ8 |
| FR4 | Cite a source record (incident, enforcement case, rule section) for every claim in a brief | Trust |
| FR5 | Classify incidents as "significant" by PHMSA's definition, and explain why | CQ2 |
| FR6 | Extract facts from free-text narratives and enforcement documents, keeping the source span for each | CQ7 |
| FR7 | Let any MCP client explore both graphs, not only this project's agents | Interoperability |
| FR8 | Run the seven evaluation tests on demand and report accuracy, cost and latency | Evaluation |

### Competency questions

These are the questions the knowledge graph must answer, each matched to the part of the system that answers it most naturally. Each gets a gold answer written as a SPARQL or Cypher query, and those gold queries seed the question-answering test (test 6).

| # | Competency question | Answered by |
|---|---|---|
| CQ1 | Which Part 195 sections govern corrosion control, and which sections do they cross-reference? | SPARQL over the rules graph |
| CQ2 | Is incident X *significant*? Classify it from PHMSA's definition and explain why. | OWL and SHACL rules |
| CQ3 | Which rule sections are cited most often in enforcement cases linked to corrosion incidents? | Both stores, joined by shared IDs |
| CQ4 | Which materials and installation decades have the most incidents per 1,000 miles, and whose pipe (by manufacturer) appears most often in incidents? | Cypher over the incident network |
| CQ5 | Which groups of operators share failure-cause patterns? | GDS community detection |
| CQ6 | Which operators most resemble operators that later received large penalties? | GDS similarity and graph embeddings |
| CQ7 | Which narrative text supports incident X's coded cause, and what facts does it add? | Provenance (PROV-O) |
| CQ8 | "Rank the top 10 liquid pipeline operators in Texas for inspection next quarter, with reasons and the relevant rule sections." | Multi-agent GraphRAG |

CQ4 was narrowed after profiling the data: PHMSA reports mileage by installation decade or by material, never both together, and never by manufacturer, so manufacturer patterns use counts and shares rather than rates.

### Quality attributes

| Attribute | What it means here | How the design delivers it |
|---|---|---|
| Traceability | Every fact and every claim leads back to a public record | PROV-O on every fact, the evidence ledger, and citation checks in code |
| Correctness | Bad data and bad LLM output never reach the stores | The SHACL gate, count reconciliation and an extraction score against PHMSA's codes |
| Reproducibility | The same inputs give the same graphs and scores | Dated snapshots, build IDs, an LLM cache keyed by input, prompt and model, and full rebuilds |
| Explainability | A planner can see why an operator ranks high | Interpretable scoring, recorded top factors, and briefs built only from evidence |
| No leakage | The backtest never sees the future | Time-stamped facts and an `as_of` parameter on every analytics function and tool |
| Privacy | No personal data in the graphs | Personal columns dropped at ingestion; narratives scanned before indexing |
| Cost control | A small budget | Batch extraction at half price, prompt caching, per-role effort settings, and measuring before scaling |
| Simplicity | One person must build and run it | Small local services, full rebuilds instead of live sync, and existing MCP servers reused where possible |

### Constraints

- **One maintainer.** Milestones: the design in the week of Oct 5, a first build by Oct 26, GraphRAG and agents by Nov 16, and release 1.0 by Dec 7 (see the [Roadmap](#roadmap)).
- **Public data only.** PHMSA's website blocks scripted downloads, so files are downloaded once by browser and kept as snapshots.
- **Chosen tools:**
  - Neo4j with Graph Data Science (GDS)
  - Protégé, GraphDB Free, rdflib, owlrl and pyshacl
  - the Claude API; LangChain or LlamaIndex only where they help
- **Laptop scale.** The data is small: about 8,000 incidents, 5,000 cases and 405 rule sections. Everything runs locally except the Claude API.
- **No pipeline map.** The national pipeline map (NPMS) is restricted, so asset groups are defined by attributes, not map segments.

---

## Design principles

1. **The ontology is the contract.** The shapes, IRI rules and the Neo4j mapping all come from it, so the two stores cannot drift in meaning.
2. **Each store does one job.** Formal meaning and rule checking go in GraphDB. Network analytics and vector search go in Neo4j. Neither is a mirror of the other.
3. **Nothing unvalidated reaches a store.** Every build passes the SHACL gate and a count reconciliation, or it fails loudly.
4. **Rebuild instead of sync.** The data is small. A full rebuild from dated snapshots is simpler and safer than keeping two live databases in step.
5. **Agents touch data only through tools.** The MCP layer is the single, read-mostly boundary. Agents never hold database credentials.
6. **Evidence first, prose second.** Tools produce evidence, the report writer turns evidence into prose, and code checks the result.
7. **Time is explicit.** Every fact has a date, and every analytics call takes `as_of`, which is what makes the backtest honest.
8. **Measure before you optimize.** Cheaper models, lower effort or new retrieval tricks are adopted only when the evaluation harness shows they hold quality.

---

## Components

### ① Public data sources

| Source | Content | Size (checked 2026-09-28) | Access | Status |
|---|---|---|---|---|
| Incident reports (PHMSA forms F7000-1 and F7100.2) | Coded fields (cause, material, manufacturer, costs) plus a narrative | 8,062 reports since 2010: 6,009 hazardous liquid, 2,053 gas transmission and gathering | Browser download (ZIP, tab-delimited) | Downloaded |
| Significance flags ("flagged files") | PHMSA's own significant and serious flags | One per incident | Browser download | **To download** |
| Enforcement cases | Case type, cited sections, penalties, dates, linked report numbers | 5,078 cases, 2002–2026; 4,852 cite sections | Export from PHMSA's enforcement portal | Downloaded |
| Enforcement documents | Notices and orders (PDF) | Per case; a sample is enough | Browser download | **To download (sample)** |
| Annual reports | Pipe miles by material, installation decade and commodity | One per operator per year | Browser download | **To download** |
| 49 CFR Parts 192 and 195 | Rule text, structure, cross-references, definitions | 259 + 146 sections (edition of 2026-09-25) | eCFR versioner API, no key | API tested |

Wikidata is an **optional** enrichment for the parent companies of major operators. It is not needed for any competency question.

**Status:** Agreed (sources). Wikidata is Proposed and optional.

### ② Dated raw snapshots

Every source lands in `data/raw/<source>/<date>/` exactly as downloaded, with a `manifest.yaml` recording:
- the URL
- the download date
- a SHA-256 checksum
- the row count

Nothing downstream reads the web. Every build names the snapshots it used.

- **Why:** PHMSA's site blocks scripts and files change over time. Without dated snapshots, results can't be reproduced.
- **eCFR:** the API is called with an explicit edition date, and the XML response is stored like any other snapshot. An optional second edition dated 2021-12-31 lets the backtest check the rules as they stood then.

**Status:** Proposed.

### ③ Construction pipeline

A batch pipeline made of idempotent stages. Each stage reads the previous stage's output from `data/build/<build-id>/` and writes its own. [How data moves: build time](#build-time) covers each stage in detail, with Figure 2.

- **Normalize and parse:**
  - PHMSA tables: types, units and codes are cleaned; personal columns (preparer, contact and authorizer names, emails, phones) are dropped; costs are converted to 1984 dollars.
  - eCFR XML: parsed into parts, subparts, sections, paragraphs, cross-references and defined terms.
- **LLM extraction:** narratives and enforcement documents become structured facts, each with the character span it came from. The pipeline uses the Claude API through Message Batches (half price, asynchronous), and results are cached.
- **Entity resolution:**
  - Operators resolve by PHMSA operator ID; their names become aliases.
  - Manufacturers go through normalization rules, then candidate blocking, then string and embedding similarity, and an LLM checks only the unclear pairs.
- **Facts and IRIs:** typed Python (Pydantic) objects, with IRIs minted deterministically from source keys. Narrative chunks are embedded here for the vector index.
- **SHACL gate:** pyshacl validates the whole fact graph. An LLM-derived fact that fails is sent back to extraction with the violation text, up to two tries. A source-data problem goes to a quarantine report.
- **Load and reconcile:**
  - RDF goes to GraphDB, one named graph per source snapshot.
  - Nodes and relationships go to Neo4j in batches.
  - The build fails unless the counts per entity type match across the fact set and both stores.

**Status:** Agreed (one pipeline, SHACL gate with self-correction). Stage details are Proposed.

### ④ Ontology contract

The ontology is built in Protégé as OWL 2 and kept as Turtle in git. It is the single source for:
- **Classes and properties:** operator, incident, cause, asset group, manufacturer, enforcement case, CFR section, narrative chunk, investigation, and their relationships (see [Figure 4](#entities-and-relationships)).
- **Reused vocabularies:**
  - PROV-O for provenance
  - SKOS for the cause taxonomy
  - Schema.org or FIBO terms for organizations (chosen during the design phase)
  - alignment to the Open Energy Ontology where it fits
- **SHACL shapes:** data-quality rules (required fields, value ranges, cardinalities) and the significance rules.
- **The IRI scheme** (see [IRI scheme](#iri-scheme)).
- **The Neo4j mapping:** a YAML file mapping each class to a label and each object property to a relationship type. The loader reads it, so the property graph follows the ontology.

**Status:** Agreed (ontology as the contract). The mapping file and reuse list are Proposed.

### ⑤ Rules graph (GraphDB)

GraphDB Free holds what needs precise meaning:
- the ontology (TBox)
- the SKOS cause taxonomy
- 49 CFR 192/195 as a graph of sections, paragraphs, cross-references and defined terms
- the shared entities (operators, incidents, enforcement cases), with the attributes reasoning needs

**Named graphs:** one per source snapshot (for example `…/graph/ecfr/2026-09-25` and `…/graph/phmsa-incidents/2026-08-31`), plus one per extraction run. That gives versioning and provenance at the graph level, and a rebuild can replace one source without touching the others.

**Inference:** a GraphDB ruleset for class and property inference (RDFS-Plus or OWL 2 RL, chosen during the design phase). Numeric threshold rules, such as a cost of at least $50,000 in 1984 dollars, are handled differently:
- **In the pipeline:** they run as SHACL-AF rules in pyshacl, and the results are loaded as asserted facts.
- **In Protégé:** the same definition exists as an OWL 2 class with datatype restrictions, for reasoning demos.

Both outputs are compared with PHMSA's own flag (test 4, at least 98% agreement).

**Access:** a read-only SPARQL endpoint for queries. Only the pipeline can write.

**Status:** Agreed (what lives here). The inference split and the named-graph scheme are Proposed.

### ⑥ Incident network (Neo4j)

Neo4j 5 runs locally, with the Graph Data Science and APOC plugins. It holds what needs pattern-finding:
- operators
- incidents
- causes
- CFR sections (by IRI, with their cross-reference edges)
- asset groups (commodity × material × installation decade)
- resolved manufacturers
- enforcement cases
- narrative chunks with a native vector index
- investigations saved by the agents

Every node carries its `iri`, which has a uniqueness constraint.

- **Why local:** the GDS plugin is not available on AuraDB Free. Neo4j's serverless Aura Graph Analytics now works with AuraDB Free, so a cloud variant stays open for a later comparison with the local deployment.
- **Access:** read-only credentials for the MCP servers. The pipeline and the memory tool are the only writers, and the memory tool may write only `Investigation` nodes and their links.

**Status:** Agreed (what lives here). Local GDS, the vector index and the access roles are Proposed.

### ⑦ Graph analytics and risk scoring

Graph analytics runs after each load, inside Neo4j (GDS), and writes its results back as nodes.

- **Communities:** Leiden or Louvain over operators' failure-cause profiles (CQ5).
- **Similarity:**
  - Node similarity and FastRP embeddings find operators that look like those that later received large penalties (CQ6).
  - Centrality over the rule cross-reference graph shows which sections the rules lean on most.
- **Risk ranking:**
  - **Features:** each unit (operator, system type and, where mileage allows, state) gets features computed *as of* a date. They include incidents per 1,000 miles by cause, significant incidents, enforcement history, asset profile, community and similarity signals.
  - **Model:** an interpretable scoring model, such as a regularized logistic regression or small gradient-boosted trees, whose feature contributions become each operator's "top factors".
  - **Outputs:** scores are stored as `RiskAssessment` nodes with the model version, the `as_of` date and the top factors.
- **Backtest (rolling origin):**
  - Train with features as of 2017-12-31 and labels from 2018–2021.
  - Test with features as of 2021-12-31 and labels from 2022–2026.
  - The two simple baselines (raw incident count, pipe miles) run through the same code.

**Status:** Proposed. The test design itself is Agreed (see ⑪).

### ⑧ MCP tool layer

The MCP layer is the only way agents, and any other MCP client, reach data.

| Server | Source | What it exposes | Access |
|---|---|---|---|
| GraphDB MCP | Built into GraphDB (streamable HTTP at `/mcp` on the GraphDB port; shipped since GraphDB 10.8) | SPARQL queries (SELECT, CONSTRUCT, DESCRIBE), ontology schema, full-text and IRI discovery | Read |
| Neo4j MCP | Official server ([neo4j/mcp](https://github.com/neo4j/mcp)) or the Neo4j Labs servers ([neo4j-contrib/mcp-neo4j](https://github.com/neo4j-contrib/mcp-neo4j)) | Read-only Cypher, schema | Read |
| Domain MCP | Written for this project in Python (the MCP Python SDK) | Parameterized competency-question tools, ranking and explanations, narrative vector search, investigation memory | Read, plus memory writes |

**Why a domain server when generic ones exist?**
- **Reliability:** fixed, tested queries answer the known questions more reliably than text-to-query. They also return results in the evidence format ([Evidence item format](#evidence-item-format)), with the source IRIs attached.
- **Fallback:** the generic servers stay available for questions the fixed tools don't cover (text-to-Cypher, text-to-SPARQL). They also provide the free-form GraphRAG baseline the fixed tools are compared against.
- **Exploration:** Neo4j's [gds-agent](https://github.com/neo4j-contrib/gds-agent) MCP server is an optional extra for running graph algorithms freely.

**Guardrails in every server:**
- read-only database users
- query timeouts
- row limits
- no secrets in tool output

**Status:** Agreed (MCP servers). The reuse-plus-domain-server split is Proposed.

### ⑨ Agent layer

A Python orchestrator calls the Claude API. The roles were agreed in brainstorming:

| Role | Job | Tools |
|---|---|---|
| Supervisor | Breaks the question into steps, assigns specialists, enforces the citation rule, saves the investigation | None for data; `save_investigation` |
| Graph analyst | Rankings, rates, communities, similar operators | Domain tools on Neo4j; read-only Cypher |
| Rules expert | Rule sections, cross-references, definitions | Domain tools on GraphDB; SPARQL |
| Compliance checker | Significance and SHACL checks on the cited records | `check_significance`, validation tools |
| Report writer | Turns evidence into the brief | None. It sees only the evidence ledger |

**How it works:**
- **Supervisor plan:** the supervisor returns a plan as structured output: steps, the specialist for each, their inputs and the dependencies between steps.
- **Execution:** the orchestrator runs the plan, in parallel where steps don't depend on each other. Each specialist is a tool-using loop (the Anthropic SDK's Tool Runner) with only its own tools.
- **Evidence ledger:** the orchestrator wraps every tool call, so each result is recorded in the ledger *before* the model sees it, already labeled with an evidence ID (E1, E2, …). The model cannot invent a source, because sources come from tool results, not from model text.
- **Citation check (code):** the report writer's draft lists evidence IDs for every claim, and code then checks that:
  - every claim has at least one ID, and every ID exists
  - numbers in the claim match the cited values
  - every rule section named appears in the cited evidence

  A failing claim goes back to the writer once. If it still fails, it is removed and listed as unsupported.
- **Memory:** a finished investigation is saved to Neo4j (`Investigation` nodes linked to operators and cited records, with PROV-O metadata), so follow-up questions can build on it.

**Model use (Proposed):**
- **Model:** every role uses Claude Opus 5.5 (`claude-opus-5-5`) by default. Thinking is always on for this model; the depth control is `effort`, which defaults to `medium`.
- **Effort per role:** `high` for the supervisor and report writer, `medium` for specialists.
- **Tool schemas:** strict (`strict: true`) with `tool_choice: auto`. Opus 5.5 rejects *forced* tool choice with an HTTP 400, and some framework helpers force it, which is one reason this design avoids them.
- **Guardrails:**
  - step and tool-call limits per investigation
  - an optional token budget per specialist (the beta task-budget feature)
  - a check of every response's stop reason, including refusals

**Status:** Agreed (roles, MCP, briefs). The orchestrator design and model settings are Proposed. See [D10](#d10-agent-harness) for the harness decision.

### ⑩ Planner app

A small Streamlit app has three parts:
- a question box
- the ranked brief
- an evidence panel where every citation opens the underlying record (incident report, enforcement case or rule text)

It talks only to the supervisor. For exploration without the agents, **other MCP clients** (for example Claude Desktop) connect straight to the MCP layer.

**Status:** Proposed (Streamlit). The planner persona is Agreed.

### ⑪ Evaluation and observability

The harness runs seven tests against the same tools and agents the planner uses:

| # | Test | Answer key | Target |
|---|---|---|---|
| 1 | Risk-ranking backtest (precision@10, NDCG) | 2022–2026 significant incidents and enforcement | Beat raw-count and pipe-miles baselines |
| 2 | Narrative extraction (macro-F1) | PHMSA's coded fields | At least 0.80 on cause category |
| 3 | Entity resolution (precision, recall) | Operator IDs; about 300 hand-labeled manufacturer pairs | Report both |
| 4 | Significance reasoning (agreement) | PHMSA's flag | At least 98% |
| 5 | Citation extraction (F1) | The cited-regulations field | Report F1 |
| 6 | Question answering (accuracy, cost, latency) | About 80 questions with gold SPARQL/Cypher answers | GraphRAG beats plain vector RAG |
| 7 | Brief faithfulness (LLM-as-judge, spot-checked by hand) | The cited records | Report score |

**Configurations compared on test 6:**
- plain vector RAG over narratives and rule text (the baseline)
- single-agent GraphRAG
- the full multi-agent system

**Observability:** every run writes a JSONL trace, one line per step:
- run ID, step and role
- model and effort
- input, output and cache-read tokens
- latency
- tool name, an argument hash and the result size

Build reports and evaluation reports are written from these traces.

**Status:** Agreed (tests 1–6). Test 7 and the trace format are Proposed.

---

## How data moves

### Build time

![Figure 2. Construction pipeline: eight stages; the LLM cache sits in front of the Claude API; the SHACL gate sends failed LLM facts back for re-extraction and source-data problems to a quarantine report; one fact set loads both stores; analytics runs last and writes scores back.](figures/construction-pipeline.png)

*Figure 2. Construction pipeline. The two gates (SHACL and reconcile) are outlined in dark ink.*

| Stage | Input | Output (in `data/build/<build-id>/`) | If it fails |
|---|---|---|---|
| Normalize and parse | Raw snapshots | Clean tables (Parquet); CFR structure tables | Schema check against expected columns stops the build with a report |
| LLM extraction | Narratives; enforcement document text | `extractions.jsonl`: facts with character spans, prompt version, model | Invalid output is retried; errored or expired batch requests are resubmitted by ID |
| Entity resolution | Operator and manufacturer strings | `clusters.csv` with confidence and method | Unclear pairs go to an LLM check; the rest follow rules |
| Facts and IRIs | Tables, extractions, clusters, ontology mapping | `facts.nt` (RDF), `nodes/*.csv`, `rels/*.csv`, chunk embeddings | Type errors stop the build |
| SHACL gate | `facts.nt` plus shapes | Validation report; materialized SHACL-AF results | LLM facts: re-extract (up to 2 tries); source data: quarantine |
| Load both stores | Validated facts | GraphDB named graphs; Neo4j nodes and relationships | Loads are keyed by IRI, so re-running is safe |
| Reconcile | Both stores | Count and sample checks | Any mismatch fails the build |
| Analytics and scores | Neo4j projection | Communities, similarities, `RiskAssessment` nodes | Scores are tagged by model version, so old scores are never mixed with new |

**How the LLM extraction works:**
- **Batching:** all 8,028 narratives go in one Message Batches job. A batch takes up to 100,000 requests, most finish within an hour (24 hours at most), and results are kept for 29 days.
- **Schema:** each request uses structured outputs (a JSON schema), so every answer parses.
- **Caching:** the instructions and schema form a fixed prefix, so prompt caching makes that part cheap.
- **Result keys:** results come back in any order, so each is keyed by `custom_id`, which is set to the incident IRI.
- **Leakage guard:** the extractor sees only the narrative text, never PHMSA's coded cause. Otherwise test 2 would be meaningless.
- **Span check:** every extracted fact carries a character span, and code confirms that the quoted text really appears at that position.

### Query time

![Figure 3. One question end to end: the supervisor plans; the graph analyst, rules expert and compliance checker call MCP tools whose results go straight into the evidence ledger; the report writer sees only the ledger; a code check verifies every citation before the brief returns to the planner.](figures/query-sequence.png)

*Figure 3. CQ8 end to end. Steps 7 and 11 can run in parallel once step 6 returns the top causes.*

The steps in Figure 3, in plain words:

1. **Ask (1).** The planner asks CQ8 in the app.
2. **Plan (2).** The supervisor writes a plan: rank the operators, then find the rules for their main causes, then check the cited incidents, then write the brief.
3. **Rank (3–6).** The graph analyst calls `rank_operators` and `incident_rates` with `state=TX`, `system=hazardous_liquid` and an `as_of` date. The ranked rows, with the IRIs behind each number, go into the ledger as evidence items.
4. **Rules (7–10).** The rules expert asks for the rule sections tied to those causes (for example corrosion control in Part 195) and follows their cross-references. Section IRIs and text excerpts go into the ledger.
5. **Checks (11–14).** The compliance checker confirms which cited incidents count as significant and flags anything inconsistent.
6. **Write (15–16).** The report writer receives only the ledger and returns a draft brief, with evidence IDs on every claim.
7. **Check citations (17).** Code runs the citation check. Failing claims go back once, then are dropped and listed.
8. **Save and return (18–19).** The investigation is saved to the graph, and the brief goes back to the planner.

**Where it can go wrong, and what stops it:**

| Risk | Guard |
|---|---|
| A tool query runs forever or returns too much | Server-side timeouts and row limits; the agent gets an error result instead |
| A specialist loops | Step and tool-call caps; an optional token budget |
| A claim without support | The citation check in code |
| A stale answer | Every brief records `as_of` and the build ID it used |

### Evaluation runs

The harness calls the same entry points as the app:
- the supervisor, for end-to-end questions
- the MCP tools, for component tests

Gold answers come from running each gold SPARQL or Cypher query against a fixed build ID, so answers never shift under a test. Full evaluation runs happen at milestones. During development, small fixed subsets keep the cost down.

---

## Knowledge model and identifiers

### Entities and relationships

![Figure 4. Knowledge model sketch: incidents link to causes, narratives, manufacturers, asset groups and operators; enforcement cases follow incidents, act against operators and cite CFR sections, which refer to one another; investigations record what the agents found.](figures/knowledge-model.png)

*Figure 4. First sketch of the knowledge model. Dark-outlined entities are shared by IRI across both stores. The full model is part of the design phase.*

### What lives in which store

| Entity or data | GraphDB (rules graph) | Neo4j (incident network) |
|---|---|---|
| Ontology (TBox) | Full | Mapping only |
| 49 CFR sections, paragraphs, definitions | Full text and structure | Section nodes (IRI, number, title) and `REFERS_TO` edges |
| Cause taxonomy | SKOS concepts | Cause nodes with `BROADER` edges |
| Operators | Core attributes | Core attributes plus analytics features |
| Incidents | Attributes needed for reasoning (deaths, injuries, cost in 1984 dollars, barrels, fire or explosion, commodity) | All analysis attributes and links |
| Enforcement cases | Case, cited sections, operator | Case, cited sections, operator, linked incident |
| Manufacturers (resolved) | Not needed | Full |
| Asset groups and mileage | Not needed | Full |
| Narratives and chunks | Provenance links to extracted facts | Chunks with embeddings (vector index) |
| Extracted facts | Full, with PROV-O | As properties and relationships with `source` references |
| Risk scores | Not needed | `RiskAssessment` nodes |
| Investigations | Optional PROV-O export | Full |

**Status:** Agreed (the split). The row-by-row details are Proposed.

### IRI scheme

**Proposed.** The base is `https://hemanthrayuduu.github.io/phmsa-knowledge-graph/`, a namespace the project controls through GitHub Pages; it can later redirect through w3id.org.

- Ontology terms: `…/phmsa-knowledge-graph/ontology#`
- Instances: `…/phmsa-knowledge-graph/id/`

IRIs are minted from source keys, so every rebuild produces the same IRIs.

| Entity | Pattern | Example (from the real data) |
|---|---|---|
| Operator | `id/operator/{PHMSA operator ID}` | `id/operator/30829` |
| Incident | `id/incident/{hl or gt}/{report number}` | `id/incident/hl/20260198` |
| Enforcement case | `id/case/{CPF number}` | `id/case/42026020NOPV` |
| CFR section | `id/cfr/49/{part}.{section}` | `id/cfr/49/195.402` |
| CFR paragraph | `id/cfr/49/{part}.{section}/{paragraph path}` | `id/cfr/49/195.402/c/3` |
| Cause | `id/cause/{category}/{detail}` (slugs of PHMSA's codes) | `id/cause/corrosion-failure/external-corrosion` |
| Manufacturer | `id/manufacturer/{slug of resolved name}` | `id/manufacturer/us-steel` |
| Asset group | `id/asset-group/{system}/{material}/{decade}` | `id/asset-group/hl/steel/1950s` |
| Annual mileage record | `id/annual-report/{operator ID}/{year}` (plus `/{state}` if state-level mileage exists, see Q2) | `id/annual-report/30829/2025` |
| Narrative chunk | `{incident IRI}/narrative/{n}` | `id/incident/hl/20260198/narrative/0` |
| Investigation | `id/investigation/{timestamp}-{short hash}` | `id/investigation/20261020T140311Z-a1b2` |
| Build | `id/build/{build ID}` | `id/build/2026-10-12-01` |

### Time, versions and "as of" queries

- **Every fact carries a date:** the incident date, the date an enforcement case was opened, or the report year for annual mileage.
- **Every analytics function and domain tool takes `as_of`** and ignores facts dated after it. The backtest simply calls the same code with `as_of=2017-12-31` and `as_of=2021-12-31`.
- **Rules are versioned by eCFR edition** (a named graph per edition), so a rule lookup can also be "as of".
- **Builds are immutable.** Each has an ID, its snapshot list, prompt versions and model IDs. Briefs and evaluation results record the build they used.

---

## Interfaces

### MCP tools (domain server)

**Proposed.** All tools return the evidence format below. All are read-only except `save_investigation`.

| Tool | Answers | Inputs | Returns |
|---|---|---|---|
| `incident_rates` | CQ4 | material, decade, manufacturer, commodity, state, `as_of` (all optional filters) | Incidents per 1,000 miles by group, with the incidents and mileage records behind each number |
| `operator_communities` | CQ5 | system, `as_of` | Communities with member operators and their shared causes |
| `similar_operators` | CQ6 | operator, k, `as_of` | Look-alike operators, similarity scores, their later penalties |
| `sections_for_topic` | CQ1 | topic (for example "corrosion control"), part | Sections, titles, text excerpts |
| `follow_references` | CQ1 | section, depth | Cross-reference chain |
| `cited_sections` | CQ3 | cause, `as_of` | Sections most cited in cases linked to incidents with that cause |
| `check_significance` | CQ2 | incident | Significant or not, which criterion fired, the values used |
| `narrative_evidence` | CQ7 | incident | Extracted facts with their spans, next to the coded fields |
| `search_narratives` | Fuzzy questions | text, k, filters | Matching chunks with incident IRIs |
| `rank_operators` | CQ8 | state, system, `as_of`, k | Ranked units with scores and model version |
| `explain_score` | CQ8 | operator, `as_of` | Top factors with the facts behind each |
| `save_investigation` / `recall_investigations` | Memory | brief and ledger / operator | Saved IRI / earlier investigations |

### Evidence item format

The format below is illustrative, and its values are made up for the example. Every tool result is wrapped like this before any model sees it:

```json
{
  "evidence_id": "E7",
  "tool": "incident_rates",
  "arguments": {"state": "TX", "system": "hazardous_liquid", "as_of": "2026-06-30"},
  "build_id": "2026-10-12-01",
  "values": {"operator": "id/operator/30829", "incidents_per_1000_miles": 2.4, "incidents": 31},
  "sources": ["id/incident/hl/20230117", "id/incident/hl/20240552", "id/annual-report/30829/2025"],
  "retrieved_at": "2026-10-20T14:03:11Z"
}
```

### Brief format

The report writer returns this as structured output:

```json
{
  "question": "Rank the top 10 liquid pipeline operators in Texas for inspection next quarter...",
  "as_of": "2026-06-30",
  "build_id": "2026-10-12-01",
  "ranking": [
    {
      "rank": 1,
      "operator": "id/operator/30829",
      "reasons": [
        {"text": "2.4 incidents per 1,000 miles since 2022, three times the state median", "evidence": ["E7", "E9"]},
        {"text": "Corrosion caused 9 of its 31 incidents", "evidence": ["E8"]}
      ],
      "rules_to_check": [{"section": "id/cfr/49/195.573", "why": "external corrosion control", "evidence": ["E15"]}]
    }
  ],
  "caveats": ["Mileage for 2026 is not yet reported; rates use 2025 mileage."],
  "removed_claims": []
}
```

The citation check reads `evidence` on every reason and rule. `removed_claims` lists anything that failed the check.

### Extraction output format

One structured-output schema per narrative. The cause enumerations are PHMSA's own 8 categories and about 40 details, which makes test 2 a direct comparison.

```json
{
  "incident": "id/incident/hl/20260198",
  "cause_category": "CORROSION FAILURE",
  "cause_detail": "EXTERNAL CORROSION",
  "contributing_factors": [{"factor": "coating damage", "span": [120, 188]}],
  "event_sequence": [{"step": 1, "event": "leak found during aerial patrol", "span": [0, 64]}],
  "detection_method": {"value": "aerial patrol", "span": [0, 64]},
  "confidence": "high"
}
```

Spans are character offsets into the narrative, and code checks each one.

---

## Key decisions

| ID | Decision | Status | Why | Main alternative |
|---|---|---|---|---|
| D1 | Two stores split by strength, sharing IRIs | **Agreed** | Both paradigms are genuinely needed; this is the project's central question | Neo4j only with n10s; or GraphDB primary with a Neo4j copy |
| D2 | One construction pipeline feeds both stores | **Agreed** | One source of facts, so no drift | Separate loaders per store |
| D3 | The ontology generates shapes, IRI rules and the Neo4j mapping | **Agreed** | Keeps meaning identical in both stores | Hand-maintained Neo4j schema |
| D4 | SHACL gate before load; LLM facts self-correct | **Agreed** | Bad facts never reach a store | Validate after loading |
| D5 | Supervisor plus four specialists | **Agreed** | Required agentic capability; clear roles | One general agent |
| D6 | Agents reach data only through MCP | **Agreed** (MCP); boundary rule **Proposed** | Security, reuse by other clients | Direct database access |
| D7 | Snapshots and build artifacts are the system of record; full rebuilds, no live sync | **Proposed** | Small data; simplest way to stay consistent and reproducible | GraphDB as the system of record, with change sync to Neo4j |
| D8 | Evidence ledger filled by tools; citation check in code | **Proposed** | Makes "every claim is cited" verifiable | Asking the model to cite |
| D9 | Fixed domain tools first; text-to-Cypher/SPARQL as fallback | **Proposed** | Reliability on known questions, flexibility on new ones | Free-form text-to-query only |
| D10 | Plain Python orchestrator with the Anthropic SDK (Tool Runner per specialist) | **Proposed (open)** | Least code and full control of caching, effort and budgets | LangGraph (see below) |
| D11 | Claude Opus 5.5 for every LLM role by default; effort set per role | **Proposed** | Best quality; a cheaper extraction model is an option once test 2 shows the difference | Mixing models from the start |
| D12 | Bulk extraction via Message Batches, structured outputs and a cache | **Proposed** | Half the price, guaranteed-valid output, free reruns | Interactive calls one by one |
| D13 | Local Neo4j with the GDS plugin | **Proposed** | GDS plugin is not on AuraDB Free | AuraDB Free with Aura Graph Analytics |
| D14 | Numeric significance rules as SHACL-AF in the pipeline, plus an OWL 2 class for Protégé | **Proposed** | Rule engines differ in numeric support; both are then checked against PHMSA | SPARQL updates only |
| D15 | Dated facts and `as_of` everywhere; rolling-origin backtest | **Proposed** | No leakage; honest evaluation | Random train/test split |
| D16 | Local embedding model for the vector index (for example BAAI/bge-small-en-v1.5) | **Proposed** | Free, offline, reproducible | Hosted embedding API |
| D17 | Reuse GraphDB's built-in and Neo4j's official MCP servers; write only the domain server | **Proposed** | Less code; the generic servers give the text-to-query path | Write all servers |
| D18 | Streamlit planner app | **Proposed** | Fastest usable UI for one person | React front end; notebook only |
| D19 | IRI base under the project's GitHub Pages domain | **Proposed** | A namespace the project controls; dereferenceable later | w3id.org registration first |

### D7: System of record and rebuilds

- **Context:** two databases hold overlapping facts. Keeping them in sync live (change capture, dual writes) is the classic source of drift and bugs.
- **Decision:** neither database is the source of truth. The dated snapshots plus the versioned build output (`facts.nt`, the node and relationship files, reports) are. A change means a new build that reloads both stores and must pass reconciliation.
- **Consequences:**
  - **Easier:** consistency, reproducibility, and rolling back to an old build.
  - **Harder:** nothing gets updated in real time, which this use case doesn't need.
  - **To revisit:** if the data ever grew to millions of records, consider incremental loads.

### D10: Agent harness

- **Context:** the agents need tool use, parallel steps, an evidence ledger that tools fill, citation checks, budgets and full cost logging. On Claude Opus 5.5, forced tool choice returns an HTTP 400 and thinking cannot be disabled, so a framework's helpers must respect both.

| | Plain Python orchestrator and Anthropic SDK (recommended) | LangGraph |
|---|---|---|
| Code to own | Orchestrator of roughly a few hundred lines; the SDK Tool Runner handles each tool loop | Graph definition plus adapters for models and MCP tools |
| Control over caching, effort, budgets, logging | Direct | Through LangChain wrappers, which can lag new API features |
| Checkpointing and replay | Write it yourself (the trace log covers most needs) | Built in |
| Model-provider flexibility | Claude only unless adapters are added | Swappable providers |
| Ecosystem fit | The Anthropic SDK covers tool use, MCP and agents directly | The LangChain ecosystem and its integrations |
| Main risk | More custom code to test | Helpers that force tool choice fail on Opus 5.5; extra layers to debug |

- **Recommendation:** the plain orchestrator. It keeps the evidence mechanism, the one thing the design depends on most, fully under the project's control.
- **When to choose LangGraph instead:** if its checkpointing and graph visualization are wanted, or providers will be compared. In that case, pin versions and test structured output and tool calls against Opus 5.5 first.

---

## Cross-cutting concerns

### Provenance and citations

**Three levels, each checkable:**
1. **Source to fact.** Every fact has PROV-O metadata: which snapshot, which row or which character span, which extraction run, prompt version and model.
2. **Fact to evidence.** Every tool result lists the IRIs it was computed from.
3. **Evidence to claim.** Every claim in a brief lists evidence IDs, checked in code.

This is what lets CQ7 ("which narrative text supports this cause?") and test 7 (brief faithfulness) work.

### Security and privacy

- **Personal data:**
  - Preparer, contact and authorizer names, emails and phone numbers are dropped at the normalize step.
  - Narratives are scanned for personal names, emails and phone numbers before indexing, and redacted if found (Proposed).
- **Least privilege:**
  - MCP servers use read-only database users.
  - Only the pipeline writes to the stores, and the memory tool writes only investigations.
  - Agents never see database credentials.
- **Untrusted text:** narratives and rule text are data, never instructions. Tool results are passed as data, and no agent has a tool with side effects beyond saving an investigation. There is no web access at query time.
- **Network:** all services bind to localhost. The only outbound connection is to the Claude API.
- **Secrets:** API keys come from the environment or the `ant` CLI login profile, never from files in the repository.

### Failures and retries

| Failure | Where | Handling |
|---|---|---|
| PHMSA blocks a download | ① | Manual browser download; the manifest records it |
| Columns change in a new PHMSA file | ③ normalize | Schema check fails fast with a clear report |
| LLM output doesn't match the schema | ③ extraction | Structured outputs prevent it; validation catches the rest and retries |
| A batch request errors or expires | ③ extraction | Resubmit only those `custom_id`s |
| Rate limits (429) or server errors | ③, ⑨ | The SDK retries with backoff (2 retries by default; configurable) |
| A refusal stop reason | ③, ⑨ | Always check the stop reason. Interactive calls enable server-side fallbacks (not available on the Batches API); batch refusals are logged and retried interactively |
| A fact fails SHACL | ③ gate | Re-extract (LLM facts, up to 2 tries) or quarantine (source data) |
| A partial load | ③ load | Loads are keyed by IRI, so re-running is safe; reconcile fails the build |
| A tool times out | ⑧ | Error result to the agent, which can narrow the query |
| An unsupported claim | ⑨ | Citation check; one revision; then removal |

### Observability

- **Traces:** one JSONL trace per run (fields in ⑪), for builds, questions and evaluations alike.
- **Build reports:** counts per entity type, SHACL violations, quarantined rows, LLM tokens and cost, and the build ID.
- **Evaluation reports:** metric tables per configuration, with cost and latency per question.
- **Hosted tracing:** a service such as LangSmith can be added later, but the design does not depend on it.

### Cost

These are rough planning estimates at Claude Opus 5.5 list prices ($4 input and $20 output per million tokens, $0.20 for cache reads, and half price for batches). Replace them with measured numbers from a 100-item sample before running anything in full.

| Workload | Assumptions | Rough estimate |
|---|---|---|
| Extract all 8,028 narratives once | About 2,000 cached instruction tokens and 300 narrative tokens in; about 700 tokens out, including thinking at low effort; batch price | $50–100 |
| Extract a 500-document enforcement sample | About 3,000 tokens in and 500 out each; batch price | Under $10 |
| One CQ8 investigation | About 6 model calls, 60,000 input tokens (half cached), 12,000 output tokens | $0.25–0.75 |
| One full question-answering evaluation | 80 questions × 3 configurations | $30–80 |

**Levers, cheapest first:**
- the cache (reruns are free)
- prompt caching of fixed prefixes
- batch pricing
- lower effort on routine roles
- small evaluation subsets during development

A cheaper model for bulk extraction is an option once test 2 shows whether quality holds. That choice will be made from the numbers.

---

## Deployment and repository layout

### Local deployment

| Service | How it runs | Default port | Notes |
|---|---|---|---|
| GraphDB Free | Docker Compose or desktop install | 7200 | Built-in MCP endpoint at `/mcp`; confirm it is enabled in the Free edition |
| Neo4j 5 with GDS and APOC | Neo4j Desktop or Docker Compose | 7474 (HTTP), 7687 (Bolt) | Read-only user for MCP; loader user for the pipeline |
| Pipeline | Python command-line tool | Not applicable | `make build` runs all stages; `make load`, `make eval` |
| Domain MCP server | Python process (stdio for local clients) | Not applicable | Started by the orchestrator or by an MCP client |
| Neo4j MCP server | Official binary or Labs server | Not applicable | Read-only Cypher |
| Planner app | Streamlit | 8501 | Talks to the orchestrator |

### Repository layout

This layout is Proposed. Folders appear as each part is built; the setup files (`pyproject.toml`, `Makefile`, `docker-compose.yml`, CI) arrive with the first code, after the design spec and build plan are approved.

```text
phmsa-knowledge-graph/
├── README.md, LICENSE
├── pyproject.toml, uv.lock          package, pinned dependencies, lint and test settings
├── Makefile                         make data | build | load | eval | app | test
├── docker-compose.yml               GraphDB and Neo4j with Graph Data Science, local
├── .env.example                     names of the API key and database settings (.env itself is never committed)
├── .github/workflows/ci.yml         lint, type checks, unit tests on the sample fixtures
├── docs/
│   ├── business-overview.md         the problem and the solution in plain English
│   ├── architecture/                this document and its figures
│   ├── data/                        data profile: sources, joins and findings
│   ├── design/                      the approved design spec and the build plan
│   └── evaluation/                  results of the seven tests, per release
├── data/
│   ├── README.md, SHA256SUMS        sources, dates and the checksum of every snapshot file
│   ├── raw/                         not in git: the snapshot, downloaded from a GitHub release
│   ├── cache/                       not in git: LLM results keyed by input, prompt and model
│   └── build/<build-id>/            not in git: facts, node and relationship files, validation and link-check reports
├── ontology/                        ④ the contract both stores follow
│   ├── phmsa-kg.ttl                 the OWL ontology, edited in Protégé
│   ├── vocab/                       SKOS schemes: PHMSA causes, the 33 violation categories
│   ├── shapes/                      SHACL shapes, including the SHACL-AF significance rules
│   └── mapping/neo4j.yaml           class to label, property to relationship type
├── src/phmsa_kg/
│   ├── cli.py                       phmsa-kg fetch | build | load | eval | serve
│   ├── config.py, ids.py            settings; IRIs minted from source keys (incidents as hl/gt + report number)
│   ├── ingest/                      ③ read and verify snapshots, clean, drop personal columns; operator IDs, manufacturer lookup
│   ├── cfr/                         ⑤ 49 CFR into sections, paragraphs, cross-references, scoped terms and dated versions
│   ├── extract/                     ③ LLM facts from narratives (with spans) and outcomes from final orders
│   │   └── prompts/                 versioned prompts and output schemas
│   ├── facts/                       typed facts, serialized to RDF and to Neo4j rows
│   ├── validate/                    the SHACL gate and the link-rate checks
│   ├── load/                        load GraphDB and Neo4j, reconcile counts
│   ├── analytics/                   ⑦ per-mile rates, as-of features, GDS, risk scores, backtest
│   ├── queries/                     SPARQL and Cypher files used by the tools and the gold answers
│   ├── mcp_server/                  ⑧ the domain MCP server and its 13 tools
│   ├── agents/                      ⑨ supervisor, specialists, evidence ledger, citation check
│   │   └── prompts/
│   ├── app/                         ⑩ Streamlit planner app
│   └── evaluation/                  ⑪ harness and metrics for the seven tests
├── benchmark/                       gold answers for CQ1–CQ8, about 80 QA items, labeled name pairs
└── tests/
    ├── fixtures/                    small redacted samples that keep the joins intact (a few companies with their incidents, cases, mileage and cited sections)
    ├── test_cfr_parser.py           paragraph-label edge cases: (i) as a letter or roman numeral, (xxxiii), the "(A)(iii)" typo in §195.12
    ├── test_ids.py, test_ingest.py, test_categories.py, test_citations.py
    └── integration/                 load into throwaway databases and reconcile counts
```

---

## Size estimates

These are estimates from the profiled data. They show that everything fits comfortably on a laptop.

| Item | Estimate | Basis |
|---|---|---|
| Operators | About 1,030 | 593 in incidents and 778 in enforcement, 344 in both |
| Incidents | 8,062 | Profiled files |
| Enforcement cases | 5,078 | Profiled export |
| CFR sections | 405, plus a few thousand paragraphs | eCFR structure API |
| Cause concepts | About 50 | 8 categories and about 40 details |
| Manufacturer strings before merging | Up to about 400 | 228 hazardous-liquid and 175 gas strings |
| Narrative chunks | 8,000–16,000 | One or two per narrative |
| GraphDB triples | Well under 2 million | About 40 triples per incident plus rules and provenance |
| Neo4j | Tens of thousands of nodes, low hundreds of thousands of relationships | Same basis |

---

## Risks and open questions

| # | Question or risk | Why it matters | Plan |
|---|---|---|---|
| Q1 | How does PHMSA convert costs to 1984 dollars? | The significance rule must match PHMSA's flag (at least 98%) | Read the flagged-file documentation; fall back to the BLS consumer price index |
| Q2 | Do annual reports give mileage by state? | Decides the ranking unit (operator × system × state) | Check after download; fall back to operator × system |
| Q3 | Is GraphDB's built-in MCP server enabled in the Free edition? | Decides part of the tool layer | Test at setup; fall back to a community SPARQL MCP server or the domain server |
| Q4 | What LLM budget is available? | Extraction and evaluation costs | Measure on samples; use the cost levers |
| Q5 | Which agent harness? | D10 | Decide during the design phase |
| Q6 | Do sampled enforcement PDFs have text layers? | Test 5 (citation extraction) | Sample 300–500; OCR is out of scope |
| Q7 | Do narratives contain personal names? | Privacy | Scan and redact before indexing |
| R1 | Too much for one person | Missed milestones | Build the core first (①–⑦); agents after the midpoint; stretch goals last |
| R2 | The two stores drift apart | Wrong answers | D2, D3 and D7, plus the reconcile gate |
| R3 | LLM extraction is not good enough | Weak facts | Test 2 measures it; low-confidence facts stay flagged; coded fields remain the default |

**What to revisit as the system grows:**
- incremental loads instead of rebuilds (if the data grows a lot)
- a hosted deployment, compared with the local one
- more CFR parts: 191, 193, 194 and 199 appear in enforcement citations
- distribution incidents (currently out of scope)

---

## Roadmap

| Milestone | Target | Components | Done when |
|---|---|---|---|
| Prototype | Sep 28 | ①, ②, part of ③, ⑥, a draft of ④ | A slice of data is in Neo4j and two or three CQs are answered live |
| Design | Oct 5 | ④ in full; schemas; tool contracts; evaluation design | This document's proposed decisions are settled and the spec is approved |
| First build | Oct 26 | ② to ⑦ | CQ1–CQ7 are answered from the graphs, the SHACL gate passes, and test 2 is measured |
| Second build | Nov 16 | ⑧ to ⑪ | CQ8 briefs work and test 6 compares GraphRAG with vector RAG |
| Release 1.0 | Dec 7 | Hardening; deployment comparison | All seven tests are reported and the results are published |

---

## References

- GraphDB 11.4 documentation: [Using GraphDB's LLM tools with external clients (built-in MCP server)](https://graphdb.ontotext.com/documentation/11.4/using-graphdb-llm-tools-with-external-clients.html)
- Neo4j: [official MCP server](https://github.com/neo4j/mcp) · [Neo4j Labs MCP servers](https://github.com/neo4j-contrib/mcp-neo4j) · [gds-agent](https://github.com/neo4j-contrib/gds-agent)
- Neo4j Aura: [Graph analytics in Aura](https://neo4j.com/docs/aura/graph-analytics/) · [Aura Graph Analytics on AuraDB Free (changelog)](https://neo4j-aura.canny.io/changelog/aura-graph-analytics-is-now-available-on-auradb-free)
- Community GraphDB MCP server (fallback): [keonchennl/mcp-graphdb](https://github.com/keonchennl/mcp-graphdb)
- eCFR API: [ecfr.gov developer resources](https://www.ecfr.gov/developers/documentation/api/v1)
- PHMSA data: [incident data](https://www.phmsa.dot.gov/data-and-statistics/pipeline/distribution-transmission-gathering-lng-and-liquid-accident-and-incident-data) · [enforcement data](https://primis.phmsa.dot.gov/enforcement-data/) · [annual reports](https://www.phmsa.dot.gov/data-and-statistics/pipeline/distribution-transmission-gathering-lng-and-liquid-annual-data) · [flagged files](https://www.phmsa.dot.gov/data-and-statistics/pipeline/pipeline-incident-flagged-files)
- Claude API (models, Message Batches, structured outputs, prompt caching, tool use): [platform.claude.com/docs](https://platform.claude.com/docs)
