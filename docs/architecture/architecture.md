# PHMSA Knowledge Graph: Architecture

**Status:** v0.3, matching the approved design spec · **Date:** 2026-11-15 · **Author:** Hemanth Rayudu
**Related documents:** [Design spec](../design/design-spec.md) (approved 2026-10-25) · [Business overview](../business-overview.md) · [Data profile](../data/data-profile.md)

> **How to read this document**
> - The circled numbers (① to ⑪) match the numbered badges in Figure 1. Each numbered part has its own section under [Components](#components).
> - **Agreed** means the maintainer approved the decision. In v0.3 every decision is Agreed, as the [design spec's register](../design/design-spec.md#7-decision-register) records. All decisions are collected in the [decision log](#key-decisions).
> - Where this document and the [design spec](../design/design-spec.md) disagree, the spec wins.
> - The figures are PNG images in [`figures/`](figures/).
> - [What changed in v0.3](#what-changed-in-v03) lists where this document follows the spec. [What changed in v0.2](#what-changed-in-v02) lists every change since the first draft and why the data called for it.

## Contents

- [Summary](#summary)
- [What changed in v0.3](#what-changed-in-v03)
- [As built](#as-built)
- [What changed in v0.2](#what-changed-in-v02)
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
- the federal pipeline safety rules (49 CFR Parts 192 and 195, plus Part 191 for gas reporting)

It then answers questions through AI agents that must cite a source for every claim.

The design follows one rule: **one ontology, one pipeline, two stores, each doing what it is best at.**

- **One ontology** (built in Protégé) is the contract. It defines every entity type, gives each entity a stable IRI, and generates the SHACL shapes and the Neo4j mapping.
- **One construction pipeline** turns dated snapshots of the public data into validated facts and writes the same facts to both stores. Its core makes no LLM calls; an optional LLM layer adds facts from the free text.
- **Two stores split by strength.**
  - **GraphDB** holds the rules, the ontology and the reasoning. That side needs precise meaning.
  - **Neo4j** holds the incident network, graph analytics and vector search. That side needs pattern-finding.
  - Operators, incidents, enforcement cases, alleged violations and rule sections carry the same IRI in both.
- **Agents reach data only through MCP tools.** A single agent comes first; the target is a supervisor that delegates to four specialists. Every tool result enters an *evidence ledger*, and code checks that each claim in the brief cites ledger items before the planner sees it.
- **Evaluation is part of the architecture**, not an afterthought. The same tools and agents run against gold question sets, with baselines, so every improvement is measured.

![Figure 1. Architecture overview: public data flows through one validated pipeline into two stores that share IRIs and together form the knowledge graph; an optional LLM layer branches off the pipeline; agents reach the stores only through MCP tools, and the Claude API is the only outbound connection; evaluation scores the pipeline's outputs and runs questions through the tools and agents; gold tags show where controlled vocabulary, metadata schema, taxonomy, thesaurus, ontology and knowledge graph live.](figures/architecture-overview.png)

*Figure 1. Architecture overview.*
- **Blue arrows** are the batch build.
- **Dark arrows** are a planner's question and its answer.
- **Orange arrows** are evaluation runs.
- **Dashed outlines** mark the parts that are optional or external: the LLM enrichment layer and the Claude API.
- **Gold tags** show where each knowledge-organization idea lives:
  - **The ontology contract (④)** holds the controlled vocabularies, taxonomies and thesaurus as SKOS. It also holds the metadata schemas as SHACL shapes, and the OWL ontology itself.
  - **The knowledge graph** spans both stores (⑤ and ⑥).

---

## What changed in v0.3

Version 0.3 brings this document in line with the [design spec](../design/design-spec.md), approved on 2026-10-25. The spec's [section 4](../design/design-spec.md#4-what-changed-in-the-design-review) lists the 18 changes of the design review and why each was made. This section does not repeat them. It lists the places in this document that changed.

- **Status:** v0.3. Every decision is Agreed, as the spec's [decision register](../design/design-spec.md#7-decision-register) records. D36 to D46 join the [decision log](#key-decisions).
- **① and ②:** Part 191 and the earlier rule wording are in the build, and final orders are fetched by script into `data-2026-11` (D42). Names in narratives are replaced with `[NAME]` in the snapshot (D45), which replaces "scanned for personal names before indexing" under [Security and privacy](#security-and-privacy). The rules cover 419 sections.
- **③:** extraction follows [spec 5.3.1](../design/design-spec.md#531-the-optional-llm-layer), the link-check baselines are re-derived on the first full build (D39), and citations to other parts of Title 49 link to title-only stubs (D44).
- **⑤ and ⑥:** GraphDB Free with a license key that is never committed (D46), a real read-only user for GraphDB, Neo4j Community made read-only by its clients (D41), and capped memory for both databases (D37). The ruleset is `rdfsplus-optimized`, as in `ontology/graphdb/repository.ttl`.
- **⑦:** the backtest target is per-mile risk, with the past per-mile rate as a third baseline (D43). Gas gathering is reported and not ranked (D38). The first results are in the [test 1 report](../evaluation/test-1-backtest.md).
- **⑧ and ⑨:** read-only access is enforced as D41 says, and D10 is settled: Anthropic's Python SDK in plain Python.
- **⑪:** the test table follows [spec 6.1](../design/design-spec.md#61-the-seven-tests).
- **[Extraction output format](#extraction-output-format):** replaced by the spec's two formats: findings with verbatim quotes, and outcomes with no penalty.
- **[Cost](#cost):** the order sample is 30 orders.
- **[Deployment](#deployment-and-repository-layout):** Docker Compose with capped memory, and Neo4j Community.
- **[Risks](#risks-and-open-questions):** Q5, Q8 and Q9 are resolved, Q6 and Q7 are answered, and R6 to R9 come from the spec's section 9.
- **[Roadmap](#roadmap):** the spec's milestone dates.

---

## As built

This section records what the code does today, so the rest of the document can be read against it. The version stays v0.3 until Release 1.0.

- **Domain MCP server (⑧):** 22 tools, listed under [MCP tools](#mcp-tools-domain-server). Every one is read-only except `save_investigation`, and the free-form `cypher` and `sparql` tools are guarded.
- **Chunks and vector indexes (⑥):**
  - A build cuts every incident narrative into chunks of at most 350 words (most are one chunk): 8,628 `NarrativeChunk` nodes from 8,028 narratives. It also makes 3,813 `RuleChunk` nodes, one per rule paragraph and one per section for text no paragraph covers.
  - Each chunk carries a 384-dimension embedding from the local model `BAAI/bge-small-en-v1.5`, and Neo4j holds two cosine vector indexes, `narrative_chunks` and `rule_chunks`. Chunk text is in Neo4j only. It is never written to RDF.
  - `search_narratives` and `sections_for_topic` use the indexes when the embedding model is installed. Without it they say there is no vector index.
- **The answer-key graph:** PHMSA's own significance flag is written to its own named graph, `answer-key`. GraphDB never receives that graph, the rdflib rules store never loads it, and the domain tools never read it. Test 4 and `ask cq2` read it from the build's files to check the project's rule against it.
- **Saved investigations:** an `Investigation` node holds the question, the checked result, the evidence ledger and PROV-O properties, and links `ABOUT` its operators and `CITES` the records its claims cite. Each carries `saved_by`: `agent` when the project's agents save it after their own citation check, `client` when an MCP client saves it through `save_investigation`. Recall leaves client saves out unless asked, and flags an investigation made on an earlier build. A rebuild relinks saved investigations from their stored lists.
- **Agents:** a single agent, and a supervisor with three specialists (graph analyst, rules expert, compliance checker) and a report writer. They use the domain server's tools only, and each specialist holds only its own. The official Neo4j MCP server runs read-only and is for people exploring the graph. The agents never use it, because of the limit described under [Security and privacy](#security-and-privacy).
- **Spend guard:** `phmsa_kg.llm` is the one path to the API. One usage log, shared by every checkout, prices each call (cache writes, cache reads, prompts over 100,000 tokens and batches included). Nothing is sent once the logged spend reaches $25, or when a call would pass its purpose's ceiling. See [Cost](#cost).
- **Planner app (⑩):** the Streamlit app serves 127.0.0.1:8501, asks a question through the orchestrator (single or multi-agent), draws the brief or answer with a graph of the records behind it, and lists saved investigations. Every cited record opens from the ledger. Saved investigations read without an API key.

---

## What changed in v0.2

Version 0.1 was written before the data was profiled. Profiling all four sources (see the [data profile](../data/data-profile.md)) confirmed the core of the design: two stores sharing one ontology, one pipeline with full rebuilds, a date on every fact, and answers backed by evidence. It also showed where the draft was wrong, incomplete or heavier than the data justifies. The last column points to the [decision log](#key-decisions).

| # | Area | v0.1 said | v0.2 says | What the data showed | Decision |
|---|---|---|---|---|---|
| 1 | Incident source | Incident files, plus PHMSA's flags as a separate download | PHMSA's flagged files are the incident source; the `SIGNIFICANT` flag is an answer key only | The flagged files hold the same 8,062 incidents plus PHMSA's flags and 1984-dollar costs | D20 |
| 2 | Incident rates | Rates per "asset group" (commodity × material × decade) | Two separate mileage measures: decade by state, and material by company; per-mile rates for onshore line pipe only | Annual reports never cross decade with material and never name manufacturers; 30.6% of liquid and 47.8% of gas incidents are on onshore line pipe | D21, D23 |
| 3 | Enforcement citations | A case "cites" a section | Each citation is an *alleged violation* between the case and the paragraph or section, with PHMSA's category and a status | PHMSA's data dictionary calls citations proposed; 86.9% of Part 192/195 citations name an exact paragraph | D22 |
| 4 | Rule versions | A named graph per eCFR edition | Dated versions per section; each alleged violation links to the version in force when its case was opened | 55.1% of citations come from cases opened before the section's current wording; sections change on different dates | D24 |
| 5 | Defined terms | One meaning per term | One concept per term and the place it is defined | 64 of 141 terms are defined in more than one place | D25 |
| 6 | Mileage IDs | Operator + year | System + operator + year (+ state for decade mileage) | Mileage is reported per system and per state; 99.1% of line-pipe incidents join this way | D23 |
| 7 | Gas gathering | One gathering total | Gathering kept by type (A, B, C, offshore) | Type C lines entered reporting in 2022, and gathering miles went from 17,151 to 112,393 | D26 |
| 8 | Rule coverage | Parts 192 and 195 | Plus Part 191 (gas incident and annual reporting, 15 sections) | Part 191 is cited 271 times in 211 cases | D27 |
| 9 | Enforcement documents | PDFs read to find citations (test 5) | Final orders read for outcomes: which alleged violations stood (test 5 reframed) | The data file already lists citations (98.8% match a section); outcomes are only in the orders, and 1,608 cases have one | D28 |
| 10 | Build gates | SHACL gate and reconciliation | Plus link checks: every join rate must hold its measured value | The whole design rests on these joins; a silent drop means a parsing bug | D29 |
| 11 | Manufacturer names | Entity-resolution pipeline (blocking, embeddings, LLM check) | A reviewed lookup table | Only 15.8% of incidents name a manufacturer (337 spellings, 234 after basic cleanup) | D30 |
| 12 | Significance (test 4) | Target of at least 98% agreement | A regression check at 100% | The rule already reproduces PHMSA's flag on all 8,062 incidents | Test 4 in ⑪ |
| 13 | Agents | Five agents from the start | A single agent first, then the supervisor and specialists on the same tools | Five agents at once is the biggest schedule risk for one person | D31 |
| 14 | Enforcement history | Raw counts as a risk feature | Counts per 1,000 miles | 80.2% of incidents happened at a company with a case in the 5 years before; large companies have more of both | D32 |
| 15 | Snapshots | `data/raw/<source>/<date>/` with a manifest | One GitHub release per snapshot, `SHA256SUMS` in git, contact details removed before publishing | The raw files hold the names and contact details of the people who filed reports; 88 MB of data stays out of git | D33 |
| 16 | LLM model and budget | Claude Opus 5.5 for every role | Claude Haiku 5.5 for every role, within a $30 total budget | All LLM work projects to about $6 on Haiku 5.5; on Opus 5.5, narrative extraction alone would cost $50–100 | D11 |
| 17 | LLM extraction | A required pipeline stage | An optional layer: the core build makes no LLM calls, and all narratives are read only if a 200-narrative pilot shows they add facts | PHMSA already codes every incident's cause; what the narratives add has not been measured | D34, D35 |

**Facts updated in place:**
- 5,089 enforcement cases (export of 2026-10-02)
- eCFR edition 2026-10-01
- every source except the final-order sample now downloaded
- open questions Q1 and Q2 resolved (see [Risks and open questions](#risks-and-open-questions))

---

## What the system must do

### Functional requirements

| ID | The system must | Serves |
|---|---|---|
| FR1 | Answer the eight competency questions (CQ1–CQ8, below) | Business question |
| FR2 | Rank operators for inspection by system type and state, as of a given date | CQ8 |
| FR3 | Explain every ranking with reasons and the 49 CFR sections to check | CQ8 |
| FR4 | Cite a source record (incident, enforcement case, rule section) for every claim in a brief | Trust |
| FR5 | Classify incidents as "significant" by PHMSA's definition, and explain why | CQ2 |
| FR6 | Extract facts from incident narratives and outcomes from enforcement final orders, keeping the source span for each | CQ7 |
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

Two questions were narrowed after profiling the data:
- **CQ3** rests on the 290 links where an enforcement case names an incident (257 incidents). Cited rules count as alleged violations, not proven ones.
- **CQ4:** PHMSA reports mileage by installation decade or by material, never both together, and never by manufacturer. Rates therefore use one dimension at a time and onshore line pipe only, and manufacturer patterns use counts and shares rather than rates.

### Quality attributes

| Attribute | What it means here | How the design delivers it |
|---|---|---|
| Traceability | Every fact and every claim leads back to a public record | PROV-O on every fact, the evidence ledger, and citation checks in code |
| Correctness | Bad data and bad LLM output never reach the stores | The SHACL gate, link-rate checks, count reconciliation and an extraction score against PHMSA's codes |
| Reproducibility | The same inputs give the same graphs and scores | Dated snapshots published as releases with checksums, build IDs, an LLM cache keyed by input, prompt and model, and full rebuilds |
| Explainability | A planner can see why an operator ranks high | Interpretable scoring, recorded top factors, and briefs built only from evidence |
| No leakage | The backtest never sees the future | Time-stamped facts and an `as_of` parameter on every analytics function and tool |
| Privacy | No personal data in the graphs | Contact details removed before the snapshot is published and checked again at ingestion; narratives scanned before indexing |
| Cost control | A $30 total LLM budget | Claude Haiku 5.5 by default, batch extraction at half price, prompt caching, an LLM-free core build, and a 200-narrative pilot before any full run |
| Simplicity | One person must build and run it | Small local services, full rebuilds instead of live sync, and existing MCP servers reused where possible |

### Constraints

- **One maintainer.** Milestones: the design in the week of Oct 5, a first build by Oct 26, GraphRAG and agents by Nov 16, and release 1.0 by Dec 7 (see the [Roadmap](#roadmap)).
- **Public data only.** PHMSA's website blocks scripted downloads, so files are downloaded by browser and published as a dated snapshot (a GitHub release with checksums).
- **Chosen tools:**
  - Neo4j with Graph Data Science (GDS)
  - Protégé, GraphDB Free, rdflib, owlrl and pyshacl
  - the Claude API; LangChain or LlamaIndex only where they help
- **Budget.** $30 in total for all LLM use, enforced with a spend limit in the Claude Console.
- **Laptop scale.** The data is small: about 8,000 incidents, 5,100 cases, 18,000 alleged violations, 73,000 mileage records and 420 rule sections. Everything runs locally except the Claude API.
- **No pipeline map.** The national pipeline map (NPMS) is restricted, so pipe is described by the mileage tables in the annual reports, not by map segments.

---

## Design principles

1. **The ontology is the contract.** The shapes, IRI rules and the Neo4j mapping all come from it, so the two stores cannot drift in meaning.
2. **Each store does one job.** Formal meaning and rule checking go in GraphDB. Network analytics and vector search go in Neo4j. Neither is a mirror of the other.
3. **Nothing unvalidated reaches a store.** Every build passes the SHACL gate, the link checks and a count reconciliation, or it fails loudly.
4. **Rebuild instead of sync.** The data is small. A full rebuild from dated snapshots is simpler and safer than keeping two live databases in step.
5. **Agents touch data only through tools.** The MCP layer is the single, read-mostly boundary. Agents never hold database credentials.
6. **Evidence first, prose second.** Tools produce evidence, the report writer turns evidence into prose, and code checks the result.
7. **Time is explicit.** Every fact has a date, and every analytics call takes `as_of`, which is what makes the backtest honest.
8. **Measure before you optimize.** Cheaper models, lower effort or new retrieval tricks are adopted only when the evaluation harness shows they hold quality.
9. **Claim only what the data supports.** Cited rules are alleged until an order decides them. Per-mile rates use only line pipe and only the mileage dimensions PHMSA reports. PHMSA's significance flag is an answer key, never an input.

---

## Components

### ① Public data sources

The [data profile](../data/data-profile.md) describes each source and how they join.

| Source | Content | Size | Access | Status |
|---|---|---|---|---|
| Incident reports with PHMSA's flags (the "flagged files"; forms F7000-1 and F7100.2) | Coded fields (cause, material, manufacturer, costs, including PHMSA's 1984-dollar cost), a narrative, and PHMSA's significant and serious flags | 8,062 reports since 2010: 6,009 hazardous liquid, 2,053 gas transmission and gathering; data as of 2026-08-31 | Browser download | Downloaded |
| Enforcement cases | Case type, cited rules, violation categories, penalties, dates, linked report numbers | 5,089 cases opened 2002–2026; 4,859 cite rules, 17,852 citations in all; export of 2026-10-02 | Export from PHMSA's enforcement portal | Downloaded |
| Final orders | The order documents that decide which alleged violations stand, with a text version of each | 1,608 cases have a final or consent order; a sample is enough | Fetched by script from PHMSA's document server ([D42](#key-decisions)) | In `data-2026-11` |
| Annual reports | Miles of pipe by state and installation decade, by material, and gas gathering miles by type | 2010–2025: 24,286 reports; 44,636 operator-year-state records | Browser download | Downloaded |
| 49 CFR Parts 192 and 195 | Rule text, structure, cross-references, defined terms, and each section's change history since 2017 | 259 + 146 sections in force; 1,251 section versions; edition of 2026-10-01 | eCFR versioner API, no key | Downloaded |
| 49 CFR Part 191 | Gas incident, annual and safety-related-condition reporting rules | 15 sections, 14 in force | eCFR versioner API, no key | In the build |

Wikidata is an **optional** enrichment for the parent companies of major operators. It is not needed for any competency question.

**Status:** Agreed (sources, including Part 191, [D27](#key-decisions)). Wikidata is optional and not part of the build.

### ② Dated data snapshot

All sources are frozen together in one dated snapshot, so every build can say exactly which data it used.

- **Distribution:** the snapshot is a zip file published as a GitHub release (the first was `data-2026-10`, then `data-2026-11`, [D42](#key-decisions); the current one is `data-2027-01`). Git holds only [`data/SHA256SUMS`](../../data/SHA256SUMS), the checksum of every file. [`data/README.md`](../../data/README.md) lists each source, its date and how to download it.
- **Verification:** the pipeline checks every file against `SHA256SUMS` before reading anything, and each build records the release tag.
- **Privacy:** the names, titles, e-mail addresses and phone numbers of the people who filed reports are removed before publishing: 12 incident columns, the preparer and senior-executive columns of the annual reports, and contact details written inside 20 narratives. In `data-2026-11`, the names of people written in about 50 narratives are replaced with `[NAME]` too ([D45](#key-decisions)), in `data-2026-12` each reviewed full name is replaced in every record that holds it, and in `data-2027-01` a second review replaced names written without a title in 228 narratives and 15 orders.
- **Nothing downstream reads the web.** New data means a new release and a new `SHA256SUMS`.
- **eCFR:** the API is called with an explicit edition date (2026-10-01). Its version history lists every change to every section since 2017. The wording of each earlier version is fetched once, with one full-part download per amendment date (51 for Part 192, 32 for Part 195), and added to `data-2026-11` together with Part 191. This replaces v0.1's optional second edition.

**Why:** PHMSA's site blocks scripts and its files change over time. Without a frozen snapshot, results can't be reproduced.

**Status:** Agreed (a release plus checksums, contact details and names removed, the earlier rule wording, [D24](#key-decisions)).

### ③ Construction pipeline

A batch pipeline made of idempotent stages. Each stage reads the previous stage's output from `data/build/<build-id>/` and writes its own. [How data moves: build time](#build-time) covers each stage in detail, with Figure 2.

- **Normalize and parse:**
  - PHMSA tables: types, units and codes are cleaned, and each incident gets its system-plus-report-number key. A check confirms that the removed contact columns are still empty. The 1984-dollar cost is PHMSA's own `TOTAL_COST_IN84` field.
  - eCFR XML: parsed into parts, subparts, sections, paragraphs, cross-references, defined terms with the scope they apply to, and dated section versions. Paragraph labels nest as (a), (1), (i), (A) and then two italic levels; the parser decides whether a label like (i) is a letter or a roman numeral by looking at the neighboring labels.
- **LLM enrichment (optional layer):** the core build makes no LLM calls. This layer adds facts on top, each flagged as LLM-derived and tied to a verbatim quote that code locates in the text ([D35](#key-decisions), [spec 5.3.1](../design/design-spec.md#531-the-optional-llm-layer)).
  - **Final orders:** a sample of 30 is read for the outcome of each alleged violation. Penalties are not extracted.
  - **Narratives:** a pilot of 200, scored against PHMSA's coded causes, runs first. The model returns the cause as it reads it and findings of five types, each with a quote ([D36](#key-decisions)). All 8,028 are read only if at least 90% of the pilot's findings are correct on a hand check ([D40](#key-decisions)). Otherwise CQ7 is answered by search over the narratives and by an agent reading the one narrative a question is about.
  - **Model:** Claude Haiku 5.5 through Message Batches (half price, asynchronous), with every result cached.
- **IDs and lookups:**
  - Operators resolve by PHMSA operator ID, and their names become aliases. When an ID changes after a pipeline is sold (5 of the 290 case-to-incident links), the change is flagged, not modeled.
  - Manufacturers: a reviewed lookup table maps the 337 spellings found in incidents to one name each.
  - Citations to sections in other parts of Title 49 link to stubs that hold only the section number and title from the eCFR outline ([D44](#key-decisions)). Every citation then links somewhere.
  - Enforcement citations: each becomes an alleged violation, linked to its paragraph or section, to PHMSA's violation category (which the data lists once per case; matching categories to single citations works for 99.5% of citations), and to the section version in force on the date the case was opened.
- **Facts and IRIs:** typed Python (Pydantic) objects, with IRIs minted deterministically from source keys. Narrative chunks are embedded here for the vector index.
- **SHACL gate:** pyshacl validates the whole fact graph. An LLM-derived fact that fails is sent back to extraction with the violation text, up to two tries. A source-data problem goes to a quarantine report.
- **Link checks:** every build re-measures the join rates in the data profile, for example 99.1% of line-pipe incidents to mileage, 98.8% of citations to a section and 86.9% of Part 192/195 citations to an exact paragraph. A rate more than 0.5 points below the last accepted build fails the build, because it means a parsing or join bug. The baselines are re-derived on the first full build ([D39](#key-decisions)).
- **Load and reconcile:**
  - RDF goes to GraphDB, one named graph per source in the snapshot.
  - Nodes and relationships go to Neo4j in batches.
  - The build fails unless the counts per entity type match across the fact set and both stores.

**Status:** Agreed (one pipeline, SHACL gate with self-correction, the optional LLM layer, the link checks and the manufacturer lookup table).

### ④ Ontology contract

The ontology is built in Protégé as OWL 2 and kept as Turtle in git. It is the single source for:
- **Classes and properties:** operator, incident, cause, narrative chunk, manufacturer, pipe mileage, enforcement case, alleged violation, violation category, CFR section, paragraph, section version, defined term, investigation, and their relationships (see [Figure 4](#entities-and-relationships)).
- **Reused vocabularies:**
  - PROV-O for provenance
  - SKOS for the cause taxonomy, PHMSA's 33 violation categories and the defined terms (one concept per term and the place it is defined, so the two "high consequence area" definitions in §192.903 and §195.450 stay separate)
  - Schema.org or FIBO terms for organizations (chosen during the design phase)
  - alignment to the Open Energy Ontology where it fits
- **SHACL shapes:** data-quality rules (required fields, value ranges, cardinalities) and the significance rules.
- **The IRI scheme** (see [IRI scheme](#iri-scheme)).
- **The Neo4j mapping:** a YAML file mapping each class to a label and each object property to a relationship type. The loader reads it, so the property graph follows the ontology.

**Status:** Agreed (ontology as the contract, the mapping file and the reuse list).

### ⑤ Rules graph (GraphDB)

GraphDB Free holds what needs precise meaning. Since version 11.0 every edition needs a license key. The Free key comes by email, and it is never committed ([D46](#key-decisions)).
- the ontology (TBox)
- the SKOS cause taxonomy and violation categories
- 49 CFR Parts 191, 192 and 195 as a graph of sections, paragraphs, cross-references, scoped defined terms and dated section versions
- the shared entities (operators, incidents, enforcement cases, alleged violations), with the attributes reasoning needs

**Named graphs:** one per source in the snapshot (for example `…/graph/ecfr/2026-10-01` and `…/graph/phmsa-incidents/2026-08-31`), plus one per extraction run. That gives provenance at the graph level, and a rebuild can replace one source without touching the others.

**Rule versions are not named graphs.** Sections change on different dates, and a citation needs the wording of one section on one date, so each section has dated version resources instead (see [Time, versions and "as of" queries](#time-versions-and-as-of-queries)).

**Inference:** the `rdfsplus-optimized` ruleset does class and property inference, as set in `ontology/graphdb/repository.ttl`. Numeric threshold rules, such as a cost of at least $50,000 in 1984 dollars, are handled differently:
- **In the pipeline:** they run as SHACL-AF rules in pyshacl, and the results are loaded as asserted facts.
- **In Protégé:** the same definition exists as an OWL 2 class with datatype restrictions, for reasoning demos.

Both outputs are compared with PHMSA's own flag (test 4). Profiling already reproduces the flag on all 8,062 incidents, so any disagreement is a regression and fails the build.

**Access:** a read-only SPARQL endpoint for queries. Security is turned on, and clients log in as a real read-only user with read rights on the repository only ([D41](#key-decisions)). Only the pipeline can write.

**Memory:** Docker runs GraphDB with a heap of 1.5–2 GB ([D37](#key-decisions)).

**Status:** Agreed (what lives here, the inference split, the named graphs per source and the per-section versions).

### ⑥ Incident network (Neo4j)

Neo4j 5 Community runs locally in Docker, with the Graph Data Science (Community) and APOC plugins. It holds what needs pattern-finding:
- operators
- incidents
- causes
- pipe mileage: miles by installation decade per operator, system, year and state, and miles by material per operator, system and year
- manufacturers (one name each, from the lookup table)
- enforcement cases and their alleged violations, with violation categories
- CFR sections (by IRI, with their cross-reference edges)
- narrative chunks and rule chunks, each with a native vector index
- investigations saved by the agents or by an MCP client

Every node carries its `iri`, which has a uniqueness constraint.

- **Why local:** the GDS plugin is not available on AuraDB Free. Neo4j's serverless Aura Graph Analytics now works with AuraDB Free, so a cloud variant stays open for a later comparison with the local deployment.
- **Access:** Community Edition has no roles, so clients enforce read-only ([D41](#key-decisions)). The official Neo4j MCP server runs in read-only mode, and the domain tools open read transactions only. The pipeline and the memory tool are the only writers, and the memory tool may write only `Investigation` nodes and their links.
- **Memory:** heap of 1.5 GB and a page cache of 512 MB ([D37](#key-decisions)). A full build peaks at about 1.4 GB of memory, and the idle container uses about 2.8 GiB.
- **Vector indexes:** `narrative_chunks` and `rule_chunks`, cosine, 384 dimensions, created after the chunks load (see [As built](#as-built)).

**Status:** Agreed (what lives here, local GDS, the vector index and read-only access).

### ⑦ Graph analytics and risk scoring

Graph analytics runs after each load, inside Neo4j (GDS), and writes its results back as nodes.

- **Communities:** Leiden or Louvain over operators' failure-cause profiles (CQ5).
- **Similarity:**
  - Node similarity and FastRP embeddings find operators that look like those that later received large penalties (CQ6).
  - Centrality over the rule cross-reference graph shows which sections the rules lean on most.
- **Risk ranking:**
  - **Unit:** operator × system × state. Annual reports give decade mileage by state, so this unit is possible (Q2, resolved). A system is hazardous liquid, gas transmission or gas gathering. Gathering keeps its type and is reported, not ranked, and storage incidents count at the operator level only ([D38](#key-decisions)).
  - **Features,** computed *as of* a date:
    - incidents per 1,000 miles of onshore line pipe, by cause; station, terminal and tank incidents counted per operator
    - significant incidents
    - enforcement history per 1,000 miles (cases and alleged violations)
    - a mileage profile (shares of pipe by installation decade and by material) and, for gas, gathering type
    - community and similarity signals
  - **Why enforcement history is normalized:** 80.2% of incidents happened at a company that had an enforcement case in the 5 years before. Large companies have more pipe, more incidents and more inspections, so raw case counts mostly measure size.
  - **Model:** an interpretable scoring model, such as a regularized logistic regression or small gradient-boosted trees, whose feature contributions become each operator's "top factors".
  - **Outputs:** scores are stored as `RiskAssessment` nodes with the model version, the `as_of` date and the top factors.
- **Backtest (rolling origin):**
  - Train with features as of 2017-12-31 and labels from 2018–2021.
  - Test with features as of 2021-12-31 and labels from 2022 to 2026-08-31, the incident data's cutoff.
  - **Miles known at the cutoff:** a unit's miles are those of the latest annual report already due on the cutoff date (gas by March 15, hazardous liquid by June 15 of the next year), so at 2021-12-31 both systems use 2020.
  - **Target:** a unit riskier than its size explains: the top 10% of significant line-pipe incidents per 1,000 miles ([D43](#key-decisions)).
  - **Baselines:** pipe miles, past incident count and past per-mile rate run through the same code. The first results are in the [test 1 report](../evaluation/test-1-backtest.md).
  - **Rules move during the test window:** 120 sections in force today changed in 2022 or later, so every rule lookup in the backtest uses the wording in force at its cutoff date.
  - **Type C gathering** entered reporting in 2022, so it has no history before the test window. Gas gathering is its own system and is not ranked. Its counts and per-mile rates are reported (Q8, resolved).

**Status:** Agreed, with the test design (see ⑪).

### ⑧ MCP tool layer

The MCP layer is the only way agents, and any other MCP client, reach data.

| Server | Source | What it exposes | Access |
|---|---|---|---|
| GraphDB MCP | Built into GraphDB (streamable HTTP at `/mcp` on the GraphDB port; shipped since GraphDB 10.8) | SPARQL queries (SELECT, CONSTRUCT, DESCRIBE), ontology schema, full-text and IRI discovery | Read |
| Neo4j MCP | Official server ([neo4j/mcp](https://github.com/neo4j/mcp)) or the Neo4j Labs servers ([neo4j-contrib/mcp-neo4j](https://github.com/neo4j-contrib/mcp-neo4j)) | Read-only Cypher, schema | Read |
| Domain MCP | Written for this project in Python (the MCP Python SDK), stdio only | 22 tools: competency-question tools, ranking and explanations, rule tools, significance checks, narrative and rule vector search, record lookups, guarded `cypher` and `sparql`, investigation memory | Read, plus `save_investigation` |

**Why a domain server when generic ones exist?**
- **Reliability:** fixed, tested queries answer the known questions more reliably than text-to-query. They also return results in the evidence format ([Evidence item format](#evidence-item-format)), with the source IRIs attached.
- **Fallback:** the generic servers stay available for questions the fixed tools don't cover (text-to-Cypher, text-to-SPARQL). They also provide the free-form GraphRAG baseline the fixed tools are compared against.
- **Exploration:** Neo4j's [gds-agent](https://github.com/neo4j-contrib/gds-agent) MCP server is an optional extra for running graph algorithms freely.
- **Who uses which:** the project's agents use the domain server only. The official Neo4j server runs read-only for people, and has a documented limit: Neo4j 5 Community cannot switch off `LOAD CSV` over http, so a read query could make the database fetch a web address ([MCP clients](../mcp-clients.md#a-known-limit-load-csv-over-http)).

**Guardrails in every server:**
- read-only access: a real read-only user on GraphDB, and for Neo4j Community the official server's read-only mode plus read transactions ([D41](#key-decisions))
- query timeouts (10 seconds in the domain server)
- row limits (50 rows, and 20,000 bytes a result)
- no secrets in tool output: passwords and the API key are removed from every error

**Status:** Agreed (MCP servers, and the reuse-plus-domain-server split).

### ⑨ Agent layer

A Python orchestrator calls the Claude API. The roles were agreed in brainstorming:

| Role | Job | Tools |
|---|---|---|
| Supervisor | Breaks the question into steps, assigns specialists, enforces the citation rule, saves the investigation | None for data; `save_investigation` |
| Graph analyst | Rankings, rates, communities, similar operators | Domain tools on Neo4j, and guarded `cypher` |
| Rules expert | Rule sections, cross-references, definitions | Domain rule tools, and guarded `sparql` |
| Compliance checker | Significance checks on the cited records | `check_significance`, `section_text`, `describe_record` |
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
- **Memory:** a finished investigation is saved to Neo4j (`Investigation` nodes linked to operators and cited records, with PROV-O metadata and `saved_by`), so follow-up questions can build on it. No model is given the save tool: the orchestrator saves after the citation check.

**Build order:** a single agent with all the domain tools, the same evidence ledger and the same citation check comes first. It is also the middle configuration of test 6. The supervisor and the four specialists are then built on the same tools and ledger, and test 6 shows what the split adds.

**Model use:**
- **Model:** every role uses Claude Haiku 5.5 (`claude-haiku-5-5`) by default, chosen to fit the $30 budget ([D11](#key-decisions)). Thinking is adaptive and on by default. The depth control is `effort`, which defaults to `medium`, and thinking can be switched off at effort `high` or below.
- **Effort per role:** `high` for the supervisor and report writer, `medium` for specialists, and `low` or thinking off for bulk extraction.
- **Tool schemas:** strict (`strict: true`) with `tool_choice: auto`. Haiku 5.5 accepts forced tool choice, but larger models such as Opus 5.5 reject it with an HTTP 400, so the design doesn't depend on it.
- **Request rules:** no `temperature`, `top_p` or `top_k`, and no assistant prefill, because Haiku 5.5 rejects both. Responses are read by content-block type, because they can begin with thinking blocks.
- **Guardrails:**
  - step and tool-call limits per investigation
  - an optional token budget per specialist (the beta task-budget feature)
  - a check of every response's stop reason, including refusals (Haiku 5.5 has no server-side fallback)

**Status:** Agreed (roles, MCP, briefs, the default model, the orchestrator design, the build order and the per-role settings). The harness is Anthropic's Python SDK in plain Python ([D10](#d10-agent-harness)).

### ⑩ Planner app

A small Streamlit app has three parts:
- a question box
- the ranked brief, or the answer, beside a graph of the records behind it
- an evidence panel where every citation opens the underlying record (incident report, enforcement case or rule text)

It talks only to the orchestrator, which runs the single agent or the supervisor. The first page also opens saved investigations, which need no API key. A live question runs apart from the page, so a reload comes back to it, and stops when the logged spend reaches the cap. A public copy (`PHMSA_KG_PUBLIC=1`) limits questions by visitor, day and month, and saves none ([deploy/README.md](../../deploy/README.md)). For exploration without the agents, **other MCP clients** (for example Claude Desktop) connect straight to the MCP layer.

**Status:** Agreed (Streamlit, [D18](#key-decisions), and the planner persona).

### ⑪ Evaluation and observability

The harness runs seven tests against the same tools and agents the planner uses:

| # | Test | Checked against | Target |
|---|---|---|---|
| 1 | Risk-ranking backtest (precision@10, NDCG) | Significant line-pipe incidents per 1,000 miles, 2022 to 2026-08-31 | Beat three baselines: pipe miles, past incident count and past per-mile rate |
| 2 | Narrative reading | PHMSA's coded causes, plus the hand check of findings | Macro-F1 of at least 0.80 on cause category. The pilot also reports the share of narratives with a finding, and the share of findings that are correct |
| 3 | Name resolution (precision, recall) | Operator IDs, and a hand-checked sample of the manufacturer table | Report both |
| 4 | Significance reasoning | PHMSA's flag | 100%, as a regression check; any disagreement fails the build |
| 5 | Final-order outcomes (F1 per outcome) | Hand-labeled outcomes for a sample of orders | Report the scores |
| 6 | Question answering (accuracy, cost, latency) | About 80 questions, each with a gold SPARQL or Cypher answer | Plain vector search, the single agent and the multi-agent system, compared. The graph-based configurations should win |
| 7 | Brief faithfulness | The cited records, scored by a model acting as judge and spot-checked by hand | Report the score |

The backtest's target and baselines are described in ⑦ and in [spec 6.2](../design/design-spec.md#62-the-backtest). The first results are in the [test 1 report](../evaluation/test-1-backtest.md).

**Why tests 3 to 5 changed in v0.2:** the manufacturer matching pipeline became a lookup table (test 3), the significance rule already matches PHMSA's flag on all 8,062 incidents (test 4), and the cited rules are already listed in the enforcement data, so test 5 now measures what the data lacks: which alleged violations a final order upheld.

**Configurations compared on test 6:**
- plain vector RAG over narratives and rule text (the baseline)
- hybrid RAG: BM25 keyword and vector search merged by rank, with document headers (a second baseline, added to check the first wasn't a straw man)
- single-agent GraphRAG
- the full multi-agent system

**Observability:** every run writes a JSONL trace, one line per step:
- run ID, step and role
- model and effort
- input, output and cache-read tokens
- latency
- tool name, an argument hash and the result size

Build reports and evaluation reports are written from these traces.

**Status:** Agreed (the seven tests and the trace format).

---

## How data moves

### Build time

![Figure 2. Construction pipeline: eight core stages on the main line; an optional LLM enrichment step (dashed) reads free text after normalizing and hands flagged facts to IDs and lookups, with the LLM cache in front of the Claude API; the SHACL gate sends failed LLM facts back for re-extraction and source-data problems to a quarantine report; the link checks compare join rates with their baselines; one fact set loads both stores; analytics runs last and writes scores back.](figures/construction-pipeline.png)

*Figure 2. Construction pipeline. The three gates (SHACL, link checks and reconcile) are outlined in dark ink. The dashed LLM layer is optional: the main line runs without it.*

| Stage | Input | Output (in `data/build/<build-id>/`) | If it fails |
|---|---|---|---|
| Normalize and parse | Raw snapshot | Clean tables (Parquet); CFR section, paragraph, term and version tables | A checksum mismatch, a missing expected column or a non-empty contact column stops the build with a report |
| LLM enrichment (optional) | Final-order text; narratives if the pilot earns it | `extractions.jsonl`: facts with character spans, prompt version, model | Invalid output is retried; errored or expired batch requests are resubmitted by ID. The core build runs without this stage |
| IDs and lookups | Operator IDs, manufacturer spellings, enforcement citations | Operator aliases; alleged violations with paragraph, category and version | Unmapped spellings and unparsed citations are listed in the build report; a citation that maps to nothing keeps its raw text |
| Facts and IRIs | Tables, extractions, lookups, ontology mapping | `facts.nt` (RDF), `nodes/*.csv`, `rels/*.csv`, chunk embeddings | Type errors stop the build |
| SHACL gate | `facts.nt` plus shapes | Validation report; materialized SHACL-AF results | LLM facts: re-extract (up to 2 tries); source data: quarantine |
| Link checks | The fact set | `link-report.csv`: each join's rate next to its baseline | A rate below its baseline fails the build |
| Load both stores | Validated facts | GraphDB named graphs (one per source); Neo4j nodes and relationships | Loads are keyed by IRI, so re-running is safe |
| Reconcile | Both stores | Count and sample checks | Any mismatch fails the build |
| Analytics and scores | Neo4j projection | Communities, similarities, `RiskAssessment` nodes | Scores are tagged by model version, so old scores are never mixed with new |

**How the LLM extraction works:**
- **Batching:** after the 200-narrative pilot, all 8,028 narratives go in one Message Batches job. A batch takes up to 100,000 requests, most finish within an hour (24 hours at most), and results are kept for 29 days.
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
4. **Rules (7–10).** The rules expert asks for the rule sections tied to those causes (for example corrosion control in Part 195), as worded on the `as_of` date, and follows their cross-references. Section IRIs and text excerpts go into the ledger.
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

![Figure 4. Knowledge model: incidents link to causes, narratives, manufacturers, pipe mileage and operators; enforcement cases name incidents, act against operators and allege violations; each alleged violation has a category, cites a paragraph or a whole section, and links to the section version in force; sections have versions, paragraphs, defined terms and cross-references; investigations record what the agents found.](figures/knowledge-model.png)

*Figure 4. Knowledge model. Box styles show where each entity lives: a dark outline means both stores with the same IRI, a violet strip the rules graph only, a green strip the incident network only. The full model is part of the design spec.*

### What lives in which store

| Entity or data | GraphDB (rules graph) | Neo4j (incident network) |
|---|---|---|
| Ontology (TBox) | Full | Mapping only |
| 49 CFR sections | Full text and structure | Section nodes (IRI, number, title) and `REFERS_TO` edges |
| Paragraphs, section versions, defined terms | Full | Not needed; alleged violations keep the paragraph IRI as a property |
| Cause taxonomy and violation categories | SKOS concepts | Cause nodes with `BROADER` edges; category nodes |
| Operators | Core attributes | Core attributes plus analytics features |
| Incidents | Attributes needed for reasoning (deaths, injuries, cost in 1984 dollars, barrels, fire or explosion, commodity) | All analysis attributes and links |
| Enforcement cases | Case, operator, dates, orders | Case, operator, linked incidents |
| Alleged violations | Paragraph or section, category, status, version in force | Section, category, status |
| Manufacturers | Not needed | Full |
| Pipe mileage | Not needed | Full |
| Narratives and chunks | Provenance links to extracted facts | Chunks with embeddings (vector index) |
| Extracted facts | Full, with PROV-O | As properties and relationships with `source` references |
| Risk scores | Not needed | `RiskAssessment` nodes |
| Investigations | Optional PROV-O export | Full |

**Status:** Agreed (the split and the row-by-row details).

### IRI scheme

**Agreed** ([D19](#key-decisions)). The base is `https://hemanthrayuduu.github.io/phmsa-knowledge-graph/`, a namespace the project controls through GitHub Pages; it can later redirect through w3id.org.

- Ontology terms: `…/phmsa-knowledge-graph/ontology#`
- Instances: `…/phmsa-knowledge-graph/id/`

IRIs are minted from source keys, so every rebuild produces the same IRIs. A mileage record sums the operator's annual reports for that system, year and state (PHMSA files separate reports per commodity and for interstate and intrastate pipe) and lists the report numbers it came from.

| Entity | Pattern | Example (from the real data) |
|---|---|---|
| Operator | `id/operator/{PHMSA operator ID}` | `id/operator/30829` |
| Incident | `id/incident/{hl or gt}/{report number}` | `id/incident/hl/20260198` |
| Enforcement case | `id/case/{CPF number}` | `id/case/42026020NOPV` |
| Alleged violation | `{case IRI}/violation/{citation}` (no case cites the same rule twice) | `id/case/42026020NOPV/violation/195.402-c-3` |
| Violation category | `id/violation-category/{slug of PHMSA's name}` | `id/violation-category/corrosion-control` |
| CFR section | `id/cfr/49/{part}.{section}` | `id/cfr/49/195.402` |
| CFR paragraph | `id/cfr/49/{part}.{section}/{paragraph path}` | `id/cfr/49/195.402/c/3` |
| Section version | `id/cfr/49/{part}.{section}/version/{amendment date}` | `id/cfr/49/195.402/version/2023-08-01` |
| Defined term | `id/term/{section that defines it}/{slug of the term}` | `id/term/192.903/high-consequence-area` |
| Cause | `id/cause/{category}/{detail}` (slugs of PHMSA's codes) | `id/cause/corrosion-failure/external-corrosion` |
| Manufacturer | `id/manufacturer/{slug of the name in the lookup table}` | `id/manufacturer/us-steel` |
| Pipe mileage by decade | `id/mileage/{hl or gt}/{operator ID}/{year}/{state}` | `id/mileage/hl/30829/2025/TX` |
| Pipe mileage by material | `id/mileage/{hl or gt}/{operator ID}/{year}` | `id/mileage/hl/30829/2025` |
| Narrative chunk | `{incident IRI}/narrative/{n}` | `id/incident/hl/20260198/narrative/0` |
| Investigation | `id/investigation/{timestamp}-{short hash}` | `id/investigation/20261020T140311Z-a1b2` |
| Build | `id/build/{build ID}` | `id/build/2026-10-12-01` |

### Time, versions and "as of" queries

- **Every fact carries a date:** the incident date, the date an enforcement case was opened, or the report year for annual mileage.
- **Every analytics function and domain tool takes `as_of`** and ignores facts dated after it. The backtest simply calls the same code with `as_of=2017-12-31` and `as_of=2021-12-31`.
- **Rules are versioned per section.** Each section has dated versions (1,251 for Parts 192 and 195 since 2017), each in force from one amendment date to the next. An alleged violation links to the version in force on the date its case was opened. When the case is older than the eCFR's history and the section has changed since (42.3% of citations), the earlier wording isn't available: the link goes to the section only, with a "wording may differ" flag. Rule lookups take `as_of` like everything else.
- **Builds are immutable.** Each has an ID, its snapshot release tag, prompt versions and model IDs. Briefs and evaluation results record the build they used.

---

## Interfaces

### MCP tools (domain server)

**As built.** 22 tools. All return the evidence format below and run read transactions, except `save_investigation`, the one write. Each tool stops after 10 seconds, and a failing tool returns an error result with secrets removed.

| Tool | Answers | Inputs | Returns |
|---|---|---|---|
| `rank_operators` | CQ8 | state, system, k, `as_of` | The top ranked units (operator, system and state) with risk scores and the model version |
| `explain_score` | CQ8 | operator, state, system, `as_of` | The top factors of one saved score, each with its value and the facts behind it |
| `incident_rates` | CQ4 | dimension (`decade` or `material`), system; state, cause, `as_of` | Incidents per 1,000 mile-years for each group, with the incidents and mileage behind each number. Decade rates can be per state; material rates are national |
| `incident_counts` | CQ4 | field (`manufacturer`, `cause` or `material`), system; state, `as_of` | Counts and shares, and how many incidents fill that field at all |
| `operator_communities` | CQ5 | system, `as_of` | The saved communities with size, top causes and up to 10 members |
| `operator_community` | CQ5 | operator, system, `as_of` | The community one operator is in |
| `similar_operators` | CQ6 | operator, k, `as_of` | Look-alike operators and their similarity |
| `cited_sections` | CQ3 | cause (a category or a sub-cause, "NAME (under CATEGORY)" when a name repeats), system (optional: all systems, each case once), `as_of` | Sections most often alleged in cases that name incidents with that cause or its sub-causes |
| `operator_profile` | CQ8 | operator, state, system, `as_of` | Incident counts, top causes, latest significant incidents and onshore miles |
| `enforcement_history` | CQ8 | operator, since year, `as_of` | Cases by type, penalty totals and the most-cited sections, all alleged |
| `find_operator` | name resolution | name, `as_of` | Up to 10 candidates with how each matched. It never picks one |
| `sections_for_topic` | CQ1 | topic, part | Sections by title, then by meaning, with excerpts |
| `follow_references` | CQ1 | section, depth (at most 3) | The cross-reference chain, at most 50 references |
| `section_text` | CQ1, CQ3 | section, date | The wording in force on that date and every dated wording held, or the "wording may differ" flag |
| `check_significance` | CQ2 | incident | Significant or not by the project's rule, which criterion fired, the values used |
| `narrative_evidence` | CQ7 | incident, `as_of` | The coded cause, the narrative chunks, and any findings with quotes and offsets |
| `search_narratives` | fuzzy questions | text, k; system, state, cause, `as_of` | The nearest narrative chunks by meaning, with their incidents |
| `describe_record` | lookups | IRI | An allow-listed set of properties of one incident, case, alleged violation, section or operator |
| `sparql` | free-form rules questions | query | A read-only SPARQL result over the rule graphs. SELECT, ASK, CONSTRUCT and DESCRIBE only; no `SERVICE`, no `FROM`, no unbounded property path; 50 rows. A query on GraphDB that names PHMSA's flag is refused |
| `cypher` | free-form incident questions | query | One read statement in a read transaction, 50 rows. Refused: `LOAD CSV`, `USE`, every write clause, the apoc and gds plugins, more than one statement, and every `CALL` but four schema procedures |
| `recall_investigations` | memory | operator, k, `include_client_saved` | Earlier investigations, newest first, each with `saved_by` and whether it was made on an earlier build |
| `save_investigation` | memory | result, ledger, run | Saves a checked investigation (the one write) and returns its IRI. The citation check runs again, nothing is saved when a claim fails, and every save through the tool is marked `saved_by: client` |

### Evidence item format

The format below is illustrative, and its values are made up for the example. Every tool result is wrapped like this before any model sees it:

```json
{
  "evidence_id": "E7",
  "tool": "incident_rates",
  "arguments": {"state": "TX", "system": "hazardous_liquid", "as_of": "2026-06-30"},
  "build_id": "2026-10-12-01",
  "values": {"operator": "id/operator/30829", "incidents_per_1000_miles": 2.4, "incidents": 31},
  "sources": ["id/incident/hl/20230117", "id/incident/hl/20240552", "id/mileage/hl/30829/2025/TX"],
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

The two formats follow [spec 5.3.1](../design/design-spec.md#531-the-optional-llm-layer). Every quote is checked in code: it must appear in the source text, or the finding is dropped and logged. Code, not the model, computes where each quote sits in the text.

Narratives use one structured-output schema each. The cause enumerations are PHMSA's own 8 categories and about 40 details, which makes test 2 a direct comparison. The model never sees PHMSA's coded cause. Each finding has one of five types, and a verbatim quote:

```json
{
  "incident": "id/incident/hl/20220092",
  "cause_category": "CORROSION FAILURE",
  "cause_detail": "EXTERNAL CORROSION",
  "findings": [
    {"type": "missed_by_inspection", "quote": "NEITHER TOOL RUN IDENTIFIED EXTERNAL METAL LOSS AT THE LEAK SITE"},
    {"type": "contributing_condition", "quote": "PINHOLE LEAK UNDER DIS-BONDED COATING"},
    {"type": "action_taken", "quote": "THE PIPELINE HAS BEEN PURGED WITH NITROGEN"}
  ]
}
```

| Finding type | Meaning |
|---|---|
| `missed_by_inspection` | An inspection, patrol or alarm that should have caught the problem but didn't |
| `prior_failure_here` | A repeat failure at the same place or component |
| `contributing_condition` | Something that helped cause the failure or made it worse |
| `action_taken` | Repairs, tests or prevention the operator reports |
| `cause_uncertain` | The text itself says the cause is undetermined or still under investigation |

Whether the model's reading disagrees with PHMSA's code is computed afterwards in code, as a separate flag. It is not a finding ([D40](#key-decisions)).

Final orders use a second schema, with one entry for each alleged violation the order decides (values illustrative). Penalties are not extracted, because the enforcement data already holds them:

```json
{
  "case": "id/case/42026020NOPV",
  "document": "final order",
  "outcomes": [
    {"alleged_violation": "id/case/42026020NOPV/violation/195.402-c-3", "outcome": "upheld", "quote": "..."}
  ]
}
```

`outcome` is one of `upheld`, `withdrawn` or `not decided`. The case's own list of cited rules tells the extractor which alleged violations to look for, and quotes are checked the same way.

---

## Key decisions

| ID | Decision | Status | Why | Main alternative |
|---|---|---|---|---|
| D1 | Two stores split by strength, sharing IRIs | **Agreed** | Both paradigms are genuinely needed; this is the project's central question | Neo4j only with n10s; or GraphDB primary with a Neo4j copy |
| D2 | One construction pipeline feeds both stores | **Agreed** | One source of facts, so no drift | Separate loaders per store |
| D3 | The ontology generates shapes, IRI rules and the Neo4j mapping | **Agreed** | Keeps meaning identical in both stores | Hand-maintained Neo4j schema |
| D4 | SHACL gate before load; LLM facts self-correct | **Agreed** | Bad facts never reach a store | Validate after loading |
| D5 | Supervisor plus four specialists | **Agreed**; built after a single agent (D31) | Required agentic capability; clear roles | One general agent |
| D6 | Agents reach data only through MCP | **Agreed** | Security, reuse by other clients | Direct database access |
| D7 | Snapshots and build artifacts are the system of record; full rebuilds, no live sync | **Agreed** | Small data; simplest way to stay consistent and reproducible | GraphDB as the system of record, with change sync to Neo4j |
| D8 | Evidence ledger filled by tools; citation check in code | **Agreed** | Makes "every claim is cited" verifiable | Asking the model to cite |
| D9 | Fixed domain tools first; text-to-Cypher/SPARQL as fallback | **Agreed** | Reliability on known questions, flexibility on new ones | Free-form text-to-query only |
| D10 | Anthropic's Python SDK in plain Python, with a Tool Runner per specialist; no LangChain or LangGraph | **Agreed** (2026-10-22) | Least code and full control of caching, effort and budgets | LangGraph (see below) |
| D11 | Claude Haiku 5.5 for every LLM role by default; effort set per role | **Agreed** | Fits the $30 budget (about $6 projected) and supports batches, caching, structured outputs and strict tools | Claude Opus 5.5 throughout (narrative extraction alone would cost $50–100) |
| D12 | Bulk extraction via Message Batches, structured outputs and a cache | **Agreed** | Half the price, guaranteed-valid output, free reruns | Interactive calls one by one |
| D13 | Local Neo4j with the GDS plugin | **Agreed** | GDS plugin is not on AuraDB Free | AuraDB Free with Aura Graph Analytics |
| D14 | Numeric significance rules as SHACL-AF in the pipeline, plus an OWL 2 class for Protégé | **Agreed** (2026-10-23) | Rule engines differ in numeric support; both are then checked against PHMSA | SPARQL updates only |
| D15 | Dated facts and `as_of` everywhere; rolling-origin backtest | **Agreed** | No leakage; honest evaluation | Random train/test split |
| D16 | Local embedding model for the vector index (for example BAAI/bge-small-en-v1.5) | **Agreed** | Free, offline, reproducible | Hosted embedding API |
| D17 | Reuse GraphDB's built-in and Neo4j's official MCP servers; write only the domain server | **Agreed** | Less code; the generic servers give the text-to-query path | Write all servers |
| D18 | Streamlit planner app | **Agreed** | Fastest usable UI for one person | React front end; notebook only |
| D19 | IRI base under the project's GitHub Pages domain | **Agreed** (2026-10-25) | A namespace the project controls; dereferenceable later | w3id.org registration first |
| D20 | PHMSA's flagged files are the incident source; `SIGNIFICANT` is an answer key only | **Agreed** | The same incidents plus PHMSA's flags and 1984-dollar costs; using the flag as an input would leak the answer | Separate incident and flag files |
| D21 | Per-mile rates for onshore line pipe only, one mileage dimension at a time | **Agreed** | Reports never cross decade with material; 69.4% of liquid incidents are not on onshore line pipe | Rates for every incident; estimated joint mileage |
| D22 | Enforcement citations are alleged violations: an alleged-violation node between the case and the paragraph or section, with category and status | **Agreed** | PHMSA's dictionary calls citations proposed; one node holds the paragraph, category, version in force and outcome | A direct case-to-section edge |
| D23 | Two mileage measures (decade by state, material by company) replace asset groups; mileage IRIs are system / operator / year (/ state) | **Agreed** | The only breakdowns PHMSA reports; 99.1% of line-pipe incidents join | Asset groups estimated from both tables |
| D24 | Dated versions per section; each alleged violation links to the version in force when its case was opened | **Agreed** | 55.1% of citations predate today's wording, and sections change on different dates | A named graph per eCFR edition (v0.1) |
| D25 | One concept per defined term and the place it is defined | **Agreed** | 64 of 141 terms have more than one definition | One concept per term |
| D26 | Gas gathering kept by type (A, B, C, offshore) | **Agreed** | Type C entered reporting in 2022, multiplying gathering miles 6.5 times | One gathering total |
| D27 | Add 49 CFR Part 191 | **Agreed** | Cited 271 times in 211 cases; it holds the gas reporting rules | Parts 192 and 195 only |
| D28 | Read final orders for outcomes, not for citations | **Agreed** | Citations are already in the data; outcomes are only in the orders | Citation extraction from notices (v0.1) |
| D29 | Link-rate checks as a build gate | **Agreed** | The design rests on these joins; a silent drop means a parsing bug | Spot checks by hand |
| D30 | A reviewed manufacturer lookup table | **Agreed** | Only 15.8% of incidents name a manufacturer; 337 spellings | Blocking, embeddings and an LLM check (v0.1) |
| D31 | A single agent first; the supervisor and specialists built on the same tools | **Agreed** | Lowest schedule risk for one person; the single agent is also a test 6 configuration | All five agents from the start (v0.1) |
| D32 | Enforcement history per 1,000 miles in the risk model | **Agreed** | Raw counts mostly measure company size | Raw counts |
| D33 | Snapshots published as GitHub releases with `SHA256SUMS` in git; contact details removed first | **Agreed** | Reproducible and private; 88 MB of data stays out of git | Data committed to git; Git LFS |
| D34 | A 200-narrative pilot before extracting all 8,028 | **Agreed** | Prompt problems and the value of the narratives show up for a few cents | One full run |
| D35 | The core build makes no LLM calls. An LLM layer adds final-order outcomes from a sample, and narrative facts only if the pilot shows they add what the coded fields lack | **Agreed** | Keeps the core build repeatable and free; the LLM has to earn its place with numbers | LLM extraction as a required stage (v0.1) |
| D36 | Narrative findings limited to five types, each with a verbatim quote that code locates | **Agreed** (2026-10-22) | The model can't count characters reliably; quotes can be checked | Free-form factors and events with character spans (v0.2) |
| D37 | Both databases run with capped memory on the 8 GB laptop | **Agreed** (2026-10-22) | GraphDB, Neo4j and the pipeline must fit together | Uncapped defaults |
| D38 | A ranking unit's system is hazardous liquid, gas transmission or gas gathering; gathering keeps its type and is reported, not ranked; storage incidents are operator-level only | **Agreed** (2026-10-23) | Gathering has too few incidents: 30 of Type A or B in 16 years, and Type C only since 2022 | Rank gathering, or score only systems present in both periods |
| D39 | Link-check baselines are re-derived on the first full build; a drop of more than 0.5 points below the last accepted build fails the build | **Agreed** (2026-10-25) | The slice's rates are not the full data's rates | Fixed baselines from the profile |
| D40 | Read all narratives if at least 90% of the pilot's findings are correct, with no minimum share; code, not the model, flags disagreement with PHMSA's cause | **Agreed** (2026-10-23) | A quality bar the hand check can test; frequency is reported, not required | "If the pilot shows they add facts" |
| D41 | Both databases in Docker Compose with capped memory; Neo4j Community, read-only through its MCP server and read transactions; GraphDB with a real read-only user | **Agreed** (2026-10-23) | Community Edition has no roles, so the clients enforce read-only | Read-only database users for both |
| D42 | The first slice runs on `data-2026-10` without narratives; `data-2026-11` (Part 191, the earlier wording, final orders fetched by script, names scrubbed) follows | **Agreed** (2026-10-25) | Gets a working build first | One snapshot for everything |
| D43 | The backtest target is per-mile risk (top 10% of significant line-pipe incidents per 1,000 miles), with the past per-mile rate as a third baseline | **Agreed** (2026-10-22) | Raw counts mostly measure company size | Significant incidents and enforcement, against two baselines |
| D44 | Citations to other parts of Title 49 link to section stubs (number and title only) | **Agreed** (2026-10-23) | Every citation links somewhere, and the 98.8% link rate holds | Drop those citations |
| D45 | Names in narratives are replaced with `[NAME]` in the published snapshot | **Agreed** (2026-10-23) | About 50 narratives name people; the fix belongs at the source | Scan and redact before indexing |
| D46 | Keep GraphDB Free, with a free license key that is never committed | **Agreed** (2026-10-23) | Free for non-production use, and renewed for each minor version | A paid edition; another triple store |

Superseded in v0.2: v0.1's named graph per eCFR edition (by D24), its entity-resolution pipeline (by D30) and its asset groups (by D23).

### D7: System of record and rebuilds

- **Context:** two databases hold overlapping facts. Keeping them in sync live (change capture, dual writes) is the classic source of drift and bugs.
- **Decision:** neither database is the source of truth. The dated snapshots plus the versioned build output (`facts.nt`, the node and relationship files, reports) are. A change means a new build that reloads both stores and must pass reconciliation.
- **Consequences:**
  - **Easier:** consistency, reproducibility, and rolling back to an old build.
  - **Harder:** nothing gets updated in real time, which this use case doesn't need.
  - **To revisit:** if the data ever grew to millions of records, consider incremental loads.

### D10: Agent harness

- **Context:** the agents need tool use, parallel steps, an evidence ledger that tools fill, citation checks, budgets and full cost logging. The default model, Claude Haiku 5.5, rejects sampling parameters and assistant prefill, and larger models such as Opus 5.5 also reject forced tool choice, so a framework's helpers must avoid all three.

| | Plain Python orchestrator and Anthropic SDK (chosen) | LangGraph |
|---|---|---|
| Code to own | Orchestrator of roughly a few hundred lines; the SDK Tool Runner handles each tool loop | Graph definition plus adapters for models and MCP tools |
| Control over caching, effort, budgets, logging | Direct | Through LangChain wrappers, which can lag new API features |
| Checkpointing and replay | Write it yourself (the trace log covers most needs) | Built in |
| Model-provider flexibility | Claude only unless adapters are added | Swappable providers |
| Ecosystem fit | The Anthropic SDK covers tool use, MCP and agents directly | The LangChain ecosystem and its integrations |
| Main risk | More custom code to test | Helpers that set sampling parameters, prefill responses or force tool choice fail on current Claude models; extra layers to debug |

- **Decision (2026-10-22):** the plain orchestrator. It keeps the evidence mechanism, the one thing the design depends on most, fully under the project's control.
- **When to choose LangGraph instead:** if its checkpointing and graph visualization are wanted, or providers will be compared. In that case, pin versions and test structured output and tool calls against Haiku 5.5 first.

### D24: Rule versions per section

- **Context:** 55.1% of citations come from cases opened before the cited section's current wording. The eCFR's history starts in 2017, and sections change on different dates: Parts 192 and 195 have 1,251 section versions, from 51 amendment dates in Part 192 and 32 in Part 195. v0.1 planned a named graph per eCFR edition, which stores a full copy of the rules for every edition and still leaves each citation to find the right graph by date.
- **Decision:** each section has dated version resources, each holding that version's text and in force from one amendment date to the next. Each alleged violation links to the version in force on the date its case was opened. A case older than the history whose section has changed since links to the section only, with a "wording may differ" flag.
- **Consequences:**
  - **Easier:** "what did the rule say then" is a single lookup; the backtest reads the rules as they stood at each cutoff; each version's text is stored once.
  - **Harder:** paragraph IRIs follow today's numbering. When an older version numbered a paragraph differently, the alleged violation keeps the citation as written and points to the version, not to today's paragraph.
  - **To revisit:** older wording from the Federal Register, if pre-2017 citations turn out to matter for the evaluation.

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
  - The published snapshot already has the preparer, contact and authorizer columns emptied and the contact details in 20 narratives replaced; the normalize step checks that the columns are still empty.
  - About 50 narratives name people as the operators wrote them. `data-2026-11` replaces those names with `[NAME]` ([D45](#key-decisions)), and the build refuses to read narratives from a snapshot that doesn't.
- **Least privilege:**
  - MCP servers use read-only database users.
  - Only the pipeline writes to the stores, and the memory tool writes only investigations.
  - Agents never see database credentials.
- **Untrusted text:** narratives and rule text are data, never instructions. Tool results are passed as data, and no agent has a tool with side effects beyond saving an investigation. There is no web access at query time.
- **Network:** all services bind to localhost, and the MCP servers use stdio and open no port. The only outbound connection is to the Claude API.
- **The answer key:** PHMSA's significance flag lives in the `answer-key` graph, which GraphDB never receives and no tool reads.
- **The Neo4j server's `LOAD CSV` limit:** Neo4j 5 Community cannot turn off `LOAD CSV` over http. The official Neo4j MCP server could be led, by instructions planted in text, to make the database fetch a web address. The agents therefore use the domain server only, whose free-form `cypher` tool refuses `LOAD CSV`.
- **Spend:** the guard described under [Cost](#cost).
- **Secrets:** API keys come from the environment or the `ant` CLI login profile, never from files in the repository.

### Failures and retries

| Failure | Where | Handling |
|---|---|---|
| PHMSA blocks a download | ① | Manual browser download; the new files go into a new snapshot release |
| Columns change in a new PHMSA file | ③ normalize | Schema check fails fast with a clear report |
| LLM output doesn't match the schema | ③ extraction | Structured outputs prevent it; validation catches the rest and retries |
| A batch request errors or expires | ③ extraction | Resubmit only those `custom_id`s |
| Rate limits (429) or server errors | ③, ⑨ | The SDK retries with backoff (2 retries by default; configurable) |
| A refusal stop reason | ③, ⑨ | Always check the stop reason. Haiku 5.5 has no server-side fallback, so refusals are logged and the record is left for review |
| A fact fails SHACL | ③ gate | Re-extract (LLM facts, up to 2 tries) or quarantine (source data) |
| A join rate drops below its baseline | ③ link checks | The build fails with the link report |
| A partial load | ③ load | Loads are keyed by IRI, so re-running is safe; reconcile fails the build |
| A tool times out | ⑧ | Error result to the agent, which can narrow the query |
| An unsupported claim | ⑨ | Citation check; one revision; then removal |

### Observability

- **Traces:** one JSONL trace per run (fields in ⑪), for builds, questions and evaluations alike.
- **Build reports:** counts per entity type, SHACL violations, quarantined rows, LLM tokens and cost, and the build ID.
- **Evaluation reports:** metric tables per configuration, with cost and latency per question.
- **Hosted tracing:** a service such as LangSmith can be added later, but the design does not depend on it.

### Cost

**Budget:** $30 in total for all LLM use, enforced with a spend limit in the Claude Console and by a spend guard in the code. The guard keeps one usage log for every checkout, prices cache writes, cache reads, long prompts and batches, stops everything at $25 of logged spend, and holds each purpose to its own ceiling. `phmsa-kg costs` reports the log. The plan below projects about $6, or about $13 if outputs run three times longer than planned.

These are planning estimates at Claude Haiku 5.5 list prices: $0.10 input and $0.50 output per million tokens, $0.01 for cache reads, and half price for batches. Token counts are raised by 30% for Haiku 5.5's newer tokenizer, and thinking is kept low for extraction. The 200-narrative pilot replaces them with measured numbers before anything runs in full.

| Workload | Assumptions | Estimate |
|---|---|---|
| Pilot on 200 narratives | The same assumptions as the full run | Under $0.05 |
| Read all 8,028 narratives (only if the pilot earns it) | About 1,500 instruction tokens (cacheable) and 260 narrative tokens in, about 300 out; batch price | $1.00–1.70 |
| Extract outcomes from a 30-order sample | About 6,000 tokens in and 400 out each; batch price | About $0.02 |
| One CQ8 investigation | About 6 model calls, 60,000 input tokens (half cached), 12,000 output tokens | About $0.02 |
| One full question-answering evaluation | 80 questions × 3 configurations, plus LLM-as-judge | About $1.40 |
| The whole project | The above, plus about 150 investigations during development and two full evaluations | About $6 |

**Levers, cheapest first:**
- the cache (reruns are free)
- prompt caching of fixed prefixes
- batch pricing
- lower effort on routine roles
- small evaluation subsets during development

A larger model for one role is an option only if the pilot or test 6 shows Haiku 5.5 falling short and the budget allows. That choice will be made from the numbers.

---

## Deployment and repository layout

### Local deployment

| Service | How it runs | Default port | Notes |
|---|---|---|---|
| GraphDB Free | Docker Compose, capped memory (heap 1.5–2 GB) | 7200 | Needs a free license key, never committed. Built-in MCP endpoint at `/mcp`, which works in the Free edition (Q3). Security on, with a read-only user. On an 8 GB laptop with Docker's default 4 GB, it runs in place of Neo4j, not beside it |
| Neo4j 5 Community with GDS Community and APOC | Docker Compose, capped memory (heap 1.5 GB, page cache 512 MB) | 7474 (HTTP), 7687 (Bolt) | No roles in Community: read-only is enforced by the clients |
| Pipeline | Python command-line tool | Not applicable | `make build` runs all stages; `make load`, `make eval` |
| Domain MCP server | Python process (stdio for local clients) | Not applicable | Started by an MCP client with `phmsa-kg mcp serve` |
| Neo4j MCP server | Official server, in read-only mode | Not applicable | Read-only Cypher |
| Planner app | Streamlit | 8501 | Talks to the orchestrator |

### Repository layout

This layout is the plan. Folders appear as each part is built.

```text
phmsa-knowledge-graph/
├── README.md, ROADMAP.md, LICENSE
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
│   ├── ingest/                      ③ verify the snapshot, clean, check contact columns are empty; operator IDs, manufacturer lookup
│   ├── cfr/                         ⑤ 49 CFR into sections, paragraphs, cross-references, scoped terms and dated versions
│   ├── extract/                     ③ LLM findings from narratives (with quotes) and outcomes from final orders
│   │   └── prompts/                 versioned prompts and output schemas
│   ├── facts/                       typed facts, serialized to RDF and to Neo4j rows
│   ├── validate/                    the SHACL gate and the link-rate checks
│   ├── load/                        load GraphDB and Neo4j, reconcile counts
│   ├── analytics/                   ⑦ per-mile rates, as-of features, GDS, risk scores, backtest
│   ├── queries/                     SPARQL and Cypher files used by the tools and the gold answers
│   ├── mcp_server/                  ⑧ the domain MCP server and its 22 tools
│   ├── agents/                      ⑨ supervisor, specialists, evidence ledger, citation check
│   │   └── prompts/
│   ├── app/                         ⑩ Streamlit planner app
│   └── evaluation/                  ⑪ harness and metrics for the seven tests
├── benchmark/                       gold answers for CQ1–CQ8, about 80 QA items, hand-labeled final-order outcomes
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
| Operators | 2,948 | Every operator ID in incidents, enforcement cases and annual reports; 342 appear in all three |
| Incidents | 8,062 | Flagged files, data as of 2026-08-31 |
| Enforcement cases | 5,089 | Export of 2026-10-02 |
| Alleged violations | 17,852 | One per cited rule |
| Pipe mileage records | 44,636 by decade and state; 28,431 by material | Annual reports 2010–2025 |
| CFR sections | 419 in force (259 in Part 192, 146 in Part 195, 14 in Part 191) | eCFR edition 2026-10-01 |
| Paragraphs, cross-references, defined terms (Parts 192 and 195) | 3,629; 1,730; 141 | Same |
| Section versions | 1,251 since 2017 (Parts 192 and 195) | eCFR version history |
| Cause concepts and violation categories | About 50; 33 | PHMSA's codes |
| Manufacturer spellings | 337, 234 after basic cleanup | The 15.8% of incidents that name one |
| Narrative chunks | 8,000–16,000 | One or two per narrative |
| GraphDB triples | Well under 2 million | About 40 triples per incident, plus cases, alleged violations, rules and provenance |
| Neo4j | 120,000–130,000 nodes and a few hundred thousand relationships | Mostly mileage records and alleged violations |

---

## Risks and open questions

| # | Question or risk | Why it matters | Plan |
|---|---|---|---|
| Q3 | Is GraphDB's built-in MCP server enabled in the Free edition? | Decides part of the tool layer | Answered at setup with GraphDB 11.5.2 Free: yes. Through the proxy, as the read-only user, it offers seven tools (SPARQL query, IRI discovery, similarity search and lookups); a query runs and an update is refused (`test_graphdb_mcp_answers_the_reader_and_refuses_updates`). The agents keep the domain server's SPARQL tools, which answer from rdflib when GraphDB is down |
| R1 | Too much for one person | Missed milestones | Build the core first (①–⑦); a single agent before the multi-agent layer (D31); stretch goals last |
| R2 | The two stores drift apart | Wrong answers | D2, D3 and D7, plus the reconcile gate |
| R3 | LLM extraction is not good enough | Weak facts | Test 2 measures it; low-confidence facts stay flagged; coded fields remain the default |
| R4 | Earlier rule wording is unavailable for 42.3% of citations | Wrong "what did the rule say" answers | Those links go to the section with a "wording may differ" flag, which briefs show |
| R5 | Operator IDs change when pipelines are sold | Split company histories | Flag the changes (5 of the 290 case-to-incident links); model ownership history only if needed |
| R6 | 8 GB of memory for two databases plus the pipeline | Builds and loads could fail | Measured: validation needs 1–2.5 GB. The databases are capped ([D37](#key-decisions)) and stopped while validation runs |
| R7 | The schedule: nothing was built before the first milestone | Missed milestones | The first milestone is a mini slice; the rest moves into the later milestones (see [Roadmap](#roadmap)) |
| R8 | The per-mile target is noisy: few units have more than one significant incident in a window | Unstable backtest scores | NDCG on the rate as well as precision@10; the sanity-check version reported alongside; small-mileage units excluded |
| R9 | GraphDB's license key is requested by email and renewed for each minor version | The RDF side can't start without it | Request it before setup. Until it arrives, the RDF side runs in Python (rdflib) with the same SPARQL queries |

**Resolved since v0.1:**
- **Q1, 1984 dollars:** the flagged files carry PHMSA's own `TOTAL_COST_IN84`, and the significance rule built on it reproduces PHMSA's flag on all 8,062 incidents.
- **Q2, mileage by state:** annual reports give decade mileage by state, so the ranking unit is operator × system × state; material mileage is per company.
- **Q4, LLM budget:** $30 in total. Claude Haiku 5.5 brings the projected spend to about $6 (D11).
- **Q5, agent harness:** Anthropic's Python SDK in plain Python (D10).
- **Q6, final-order text:** PHMSA publishes a text version of each order, and orders state a finding for each item.
- **Q7, names in narratives:** about 50 name people. They are replaced with `[NAME]` in `data-2026-11` (D45).
- **Q8, Type C gathering:** gas gathering is its own system and is not ranked (D38).
- **Q9, which date picks the rule version:** the date the case was opened, which every case has (171 have no notice date, and inspection dates aren't published).

**What to revisit as the system grows:**
- incremental loads instead of rebuilds (if the data grows a lot)
- a hosted deployment: the [written comparison](../evaluation/deployment-comparison.md) recommends staying local
- more CFR parts: 193 (LNG, cited 448 times), 199 (drug and alcohol testing, 213), 194 (oil spill response plans, 90) and 190 (enforcement procedures, 30)
- distribution incidents (currently out of scope)

---

## Roadmap

| Milestone | Target | Components | Done when | Status |
|---|---|---|---|---|
| Data foundation | Oct 8 | ①, ② | All four sources are downloaded, profiled and linked, and the snapshot is published as a release | Done |
| Design | Oct 25 | This document and the design spec | The spec is approved | Done: approved on Oct 25; this document is v0.3 |
| First build: a mini slice | Oct 25 | ② to ⑥, on `data-2026-10` without narratives | 3–4 operators with their incidents, cases, mileage and cited sections are loaded under the first ontology and the SHACL gate. CQ1 to CQ3 are answered end to end | Done |
| Core complete | Nov 9 | ② to ⑦, and the narrative pilot | All sources are loaded and the gates pass. CQ1 to CQ7 are answered from the graphs, test 1 is run, and test 2 and the read-all decision are done | In progress |
| Second build: the agents | Nov 16 | ⑧ to ⑪ | CQ8 briefs work from the single agent and the multi-agent system, and a first run of test 6 compares them with plain vector search | In progress |
| Release 1.0 | Dec 7 | The final-order sample, the app and the full evaluation, plus hardening and the deployment comparison | All seven tests are reported, and the results are published | Planned |

Progress against each milestone, item by item, is tracked in [ROADMAP.md](../../ROADMAP.md).

---

## References

- GraphDB 11.4 documentation: [Using GraphDB's LLM tools with external clients (built-in MCP server)](https://graphdb.ontotext.com/documentation/11.4/using-graphdb-llm-tools-with-external-clients.html)
- Neo4j: [official MCP server](https://github.com/neo4j/mcp) · [Neo4j Labs MCP servers](https://github.com/neo4j-contrib/mcp-neo4j) · [gds-agent](https://github.com/neo4j-contrib/gds-agent)
- Neo4j Aura: [Graph analytics in Aura](https://neo4j.com/docs/aura/graph-analytics/) · [Aura Graph Analytics on AuraDB Free (changelog)](https://neo4j-aura.canny.io/changelog/aura-graph-analytics-is-now-available-on-auradb-free)
- Community GraphDB MCP server (fallback): [keonchennl/mcp-graphdb](https://github.com/keonchennl/mcp-graphdb)
- eCFR API: [ecfr.gov developer resources](https://www.ecfr.gov/developers/documentation/api/v1)
- PHMSA data: [incident data](https://www.phmsa.dot.gov/data-and-statistics/pipeline/distribution-transmission-gathering-lng-and-liquid-accident-and-incident-data) · [enforcement data](https://primis.phmsa.dot.gov/enforcement-data/) · [annual reports](https://www.phmsa.dot.gov/data-and-statistics/pipeline/distribution-transmission-gathering-lng-and-liquid-annual-data) · [flagged files](https://www.phmsa.dot.gov/data-and-statistics/pipeline/pipeline-incident-flagged-files)
- Claude API (models, Message Batches, structured outputs, prompt caching, tool use): [platform.claude.com/docs](https://platform.claude.com/docs)
