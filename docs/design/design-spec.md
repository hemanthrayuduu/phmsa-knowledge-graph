# PHMSA Knowledge Graph: Design Spec

**Status:** Approved on 2026-10-25 · **Date:** 2026-10-25 · **Author:** Hemanth Rayudu
**Related documents:** [Architecture v0.2](../architecture/architecture.md) · [Data profile](../data/data-profile.md) · [Business overview](../business-overview.md) · [Roadmap](../../ROADMAP.md)

> **How this spec relates to the architecture.**
> - The [architecture document](../architecture/architecture.md) describes every component in detail, with figures, formats and the reasoning behind each choice.
> - This spec records what the design review settled, what changed during the review, and what is left to the builder. Where the two disagree, **this spec wins**. The architecture is updated to v0.3 to match.
> - Section numbers in the architecture (① to ⑪) are used here too.

## Contents

1. [Intent](#1-intent)
2. [Goals, non-goals and anti-goals](#2-goals-non-goals-and-anti-goals)
3. [Constraints](#3-constraints)
4. [What changed in the design review](#4-what-changed-in-the-design-review)
5. [The design](#5-the-design)
6. [Evaluation](#6-evaluation)
7. [Decision register](#7-decision-register)
8. [Left to the builder](#8-left-to-the-builder)
9. [Risks and open checks](#9-risks-and-open-checks)
10. [Build order and milestones](#10-build-order-and-milestones)

---

## 1. Intent

**The problem.** PHMSA, the federal regulator for oil and gas pipelines, cannot inspect nearly 3,000 operators all the time. Its planners choose where to look first. The facts that should drive that choice are public but scattered across four sources that don't point to each other:
- incident reports
- enforcement cases
- operators' annual mileage reports
- the federal safety rules (49 CFR Parts 191, 192 and 195)

**The user.** An inspection planner who asks, in plain English, which operators to inspect next and why.

**What the project builds.** A knowledge graph that joins the four sources, and AI agents that answer the planner's questions. Every answer is a ranked brief with reasons and the rule sections to check, and every claim in it links to the record it came from.

**Why it matters.** In 2017, the Government Accountability Office recommended that PHMSA test how well its risk ranking predicts where problems happen. This project asks the same question of a ranking built from connected public records. It trains on data up to 2021 and checks the ranking against what actually happened from 2022 to August 2026.

**What kind of project this is.** An open-source portfolio project with one maintainer, in the public repository `hemanthrayuduu/phmsa-knowledge-graph`, under the Apache-2.0 license. The repository stays private until the first version works.

---

## 2. Goals, non-goals and anti-goals

### Goals

| # | Goal | How we know |
|---|---|---|
| G1 | Answer the eight competency questions (CQ1 to CQ8, listed in the [architecture](../architecture/architecture.md#competency-questions)) from the graphs | Gold SPARQL or Cypher answers for each one |
| G2 | Rank operator × system × state units for inspection as of any date, with reasons and the rule sections to check | CQ8 briefs, and the backtest (test 1) |
| G3 | Make every claim traceable | The citation check passes on every brief that reaches the planner |
| G4 | Prove the value with numbers, not demos | The seven tests in [section 6](#6-evaluation) |
| G5 | Make builds reproducible | The same snapshot and code give the same IRIs, facts and scores |
| G6 | Let any MCP client explore both graphs | Claude Desktop can query both stores through the MCP servers |

### Non-goals

- **Replacing PHMSA's own risk model**, or making enforcement decisions. The system advises a planner.
- **Real-time updates.** The data changes yearly; a new snapshot means a full rebuild.
- **Scope beyond the current data:**
  - gas distribution incidents
  - LNG facilities
  - CFR Parts 190, 193, 194 and 199
  - a pipeline map (the national map is restricted)
  - ownership history when a pipeline is sold (ID changes are flagged, not modeled)
- **OCR** of scanned final orders. Orders without a text layer are skipped.
- **A hosted, multi-user deployment.** Release 1.0 only compares the local deployment with a hosted one.
- **Wikidata enrichment.** It is an optional stretch goal, not needed by any competency question.

### Anti-goals

Any of these makes the project a failure, even if everything else works:
- A brief makes a claim that doesn't trace to a record.
- **Leakage:** the backtest sees the future, or PHMSA's `SIGNIFICANT` flag is used as an input instead of only as an answer key.
- An *alleged* violation is presented as a proven one.
- A per-mile rate mixes in incidents that aren't on onshore line pipe, or combines two mileage dimensions that PHMSA never reports together.
- The core build depends on a language model, or LLM spending goes past $30.
- Personal data appears in the graphs, the indexes or the repository.
- The public repository reads like coursework: no course, professor or assignment framing in public files.

---

## 3. Constraints

| Constraint | What it means for the build |
|---|---|
| **One maintainer** | The build order puts the core first (section 10), and the single agent comes before the multi-agent version |
| **The maintainer's hand-checking time** | About 8 hours over six weeks, budgeted in [section 6.4](#64-hand-checking-budget) |
| **$30 for all LLM use** | Claude Haiku 5.5 for every role, batch jobs at half price, prompt caching, an LLM-free core build, and a spend limit in the Claude Console. The plan projects about $6 (about $13 in a pessimistic case) |
| **An 8 GB Apple M2 laptop** | GraphDB, Neo4j and the pipeline must run together, so both databases get capped memory settings. Everything runs locally except the Claude API |
| **Public data only** | PHMSA's site blocks scripts, so files are downloaded by browser and frozen into a dated snapshot, published as a GitHub release with checksums |
| **Tools** | Python. Neo4j 5 with Graph Data Science (GDS) and APOC, run locally. GraphDB Free. Protégé. rdflib, owlrl and pyshacl. Anthropic's Python SDK (`anthropic`) and the MCP Python SDK. Streamlit |
| **What stays out of git** | `private/`, `docs/concepts/`, `data/raw/`, `data/cache/`, `data/build/` and `.env` are never committed |

---

## 4. What changed in the design review

The review ran from 2026-09-27 to 2026-10-22, section by section. These are its changes to [architecture v0.2](../architecture/architecture.md):

| # | Area | v0.2 said | This spec says |
|---|---|---|---|
| 1 | Narrative extraction output | Contributing factors, an event sequence and a detection method, each with a character span | The cause as the model reads it, plus **findings of five types** that no coded field holds, each with a **verbatim quote**. Code locates each quote in the text and records its position ([5.3](#531-the-optional-llm-layer)) |
| 2 | Spans | The model returns character offsets | The model returns quotes. It can't count characters reliably, so code computes the offsets |
| 3 | Final orders | Outcomes plus the assessed penalty | Outcomes only. Penalties are already in the enforcement data |
| 4 | When to read all narratives | "If the pilot shows they add facts" | A quality bar: read all 8,028 if **at least 90%** of the pilot's findings are correct on a hand check. How common the findings are is reported, with no minimum ([5.3.1](#531-the-optional-llm-layer)) |
| 5 | Agent harness (D10, Q5) | Open: plain Python or LangGraph | **Anthropic's Python SDK in plain Python.** No LangChain or LangGraph |
| 6 | Type C gathering in the backtest (Q8) | Default proposed | Settled: gas gathering is its own system and isn't ranked at all. It has too few incidents: 30 of Type A or B in 16 years, and Type C only since 2022. Its counts and per-mile rates are reported ([6.2](#62-the-backtest)) |
| 7 | Which date picks the rule version (Q9) | Default proposed | Settled: the date the case was opened |
| 8 | Laptop memory | Not stated | Both databases run with capped memory settings, so they fit on 8 GB together |
| 9 | Hand checking | Implied | Budgeted at about 8 hours ([6.4](#64-hand-checking-budget)) |
| 10 | Proposed decisions | 25 marked Proposed | All accepted in review, except those marked as the builder's call in [section 7](#7-decision-register) |
| 11 | Backtest target | "Significant incidents and enforcement", against raw-count and mileage baselines | A unit riskier than its size explains: the top 10% of significant line-pipe incidents per 1,000 miles. A third baseline is added, the past per-mile rate ([6.2](#62-the-backtest)) |
| 12 | Milestones | The first build (setup through the LLM pilot) by Oct 26 | Re-cut: a mini slice for Oct 26, built on `data-2026-10` without narratives; the full core by Nov 9; the agents by Nov 16; and the release by Dec 7 ([section 10](#10-build-order-and-milestones)) |
| 13 | Citations to parts not loaded | Not addressed | Each cited section in another part of Title 49 gets a stub: its number and title from the eCFR outline, with no text. Every citation links somewhere, and the 98.8% link rate holds (D44) |
| 14 | How the databases run | Docker Compose or desktop installs | Docker Compose with capped memory: Neo4j Community, and GraphDB Free, which now needs a free license key that is never committed (D41, D46) |
| 15 | Read-only access | Read-only database users | GraphDB gets a real read-only user. Neo4j Community has no roles, so its official MCP server runs in read-only mode and the domain tools use read transactions (D41) |
| 16 | Names in narratives | Scan and redact before indexing (proposed) | About 50 narratives name people. Names are replaced with `[NAME]` in the published snapshot itself (D45) |
| 17 | Final orders | Downloaded through a browser | Fetched by script. PHMSA's document server allows it, and publishes a text version of each order (D42) |
| 18 | IRI base, significance rule, link-check tolerance | Proposed | Agreed: GitHub Pages IRIs (D19), the rule in both SHACL-AF and OWL (D14), and a 0.5-point tolerance (D39) |

---

## 5. The design

### 5.1 Data and the snapshot

*Components ① and ②.*

| Source | Content | Size | Status |
|---|---|---|---|
| PHMSA's flagged incident files | Coded fields, a narrative, PHMSA's significance flags and 1984-dollar costs | 8,062 incidents since 2010 (6,009 hazardous liquid, 2,053 gas transmission and gathering), as of 2026-08-31 | In release `data-2026-10` |
| Enforcement cases | Cited rules, violation categories, penalties, dates, linked report numbers | 5,089 cases (2002–2026); 4,859 cite rules, 17,852 citations in all; export of 2026-10-02 | In release `data-2026-10` |
| Annual reports | Miles of pipe by state and installation decade, by material, and gas gathering miles by type | 24,286 reports (2010–2025) | In release `data-2026-10` |
| 49 CFR Parts 192 and 195 | Rule text, structure, cross-references, defined terms, and each section's change history since 2017 | 405 sections in force, 1,251 section versions; edition of 2026-10-01 | In release `data-2026-10` |
| 49 CFR Part 191 | Gas reporting rules | 15 sections, 14 in force | **To add** to the next snapshot |
| Earlier wording of changed sections | One full-part download per amendment date | 51 dates for Part 192, 32 for Part 195 | **To add** to the next snapshot |
| Final orders | The documents that decide which alleged violations stood | A sample of the 1,608 cases with a final or consent order | **To download** (sample) |

**The next snapshot:**
- **Part 191 and the earlier rule wording** are fetched by script from the eCFR API, which allows scripts. They are published as release `data-2026-11`, with an updated `SHA256SUMS`.
- **The final-order sample** is fetched by script from PHMSA's document server (`primis.phmsa.dot.gov/enforcement-documents/`). Unlike PHMSA's main site, it allows scripts, and it publishes a text version (`_text.pdf`) of each order. Each case page lists its documents in plain HTML.
- **Names in narratives (D45):** about 50 narratives name people, for example "MR. DOE". Each name is replaced with `[NAME]` in this release, the same way contact details were removed from `data-2026-10`. The list of matches is reviewed once.
- **Timing (D42):** the Oct 26 slice runs on `data-2026-10` and leaves narratives out. `data-2026-11` is built the week after, and the maintainer confirms before the release is published.

**Rules:**
- The pipeline checks every file against `data/SHA256SUMS` before reading anything, and each build records the release tag.
- Nothing downstream reads the web. New data means a new release and a new `SHA256SUMS`.
- The names and contact details of the people who filed reports are removed before publishing. The normalize step checks that those columns are still empty.
- `SIGNIFICANT` is an answer key only (D20).

### 5.2 Knowledge model and identifiers

*Component ④.*

The ontology is OWL 2, built in Protégé and kept as Turtle in git. It is the contract that both stores follow. The shapes, the IRI rules and the Neo4j mapping file all come from it.

**Entities:** operator, incident, cause, narrative chunk, manufacturer, pipe mileage (two kinds), enforcement case, alleged violation, violation category, CFR section, paragraph, section version, defined term, investigation and risk assessment. Figure 4 in the [architecture](../architecture/architecture.md#entities-and-relationships) shows them and their relationships, and its "what lives in which store" table is part of this spec.

**Modeling decisions:**
- **Alleged violation (D22):** every citation becomes a node between the case and the paragraph, or the whole section when no paragraph is named. It carries PHMSA's category, its status (alleged until an order decides it) and a link to the section version in force on the date the case was opened.
- **Section versions (D24):** each section has dated versions, in force from one amendment date to the next. A case older than the eCFR history (2017), whose section has changed since, links to the section only, with a "wording may differ" flag.
- **Defined terms (D25):** one SKOS concept per term and the place that defines it. For example, the high consequence areas of §192.903 and §195.450 are two concepts that share one label.
- **Vocabularies:** PHMSA's cause categories and sub-causes become a SKOS taxonomy, and PHMSA's 33 violation categories become a SKOS scheme. Every scheme declares its top concepts with `skos:topConceptOf` and `skos:hasTopConcept`.
- **Mileage (D23):** two measures, because PHMSA reports both but never crossed with each other:
  - decade by state, per operator, system and year
  - material by company, per operator, system and year
- **Systems (D26, D38):** a ranking unit's system is hazardous liquid, gas transmission or gas gathering. Gas gathering mileage and incidents also carry their gathering type (A, B, C or offshore). Gas gathering units aren't ranked, because there are too few incidents: 30 of Type A or B in 16 years, and Type C only since 2022. Gathering is reported as counts and per-mile rates instead.
  - **Underground storage incidents** (31 of them) belong to no ranking unit. They count only in operator-level features.
  - **Mileage IRIs** carry the system: `hl`, `gt` (gas transmission), or `gg-a`, `gg-b`, `gg-c` or `gg-offshore` (gas gathering by type). For example, `id/mileage/gt/30829/2025/TX`.
  - **Incident IRIs keep `hl` or `gt` for the file they come from,** because report numbers are unique only within a file. An incident's system and gathering type are attributes.
- **Provenance:** PROV-O on every fact: which snapshot, which row or quote, which extraction run, prompt version and model.

**IRIs (D19):** the base is `https://hemanthrayuduu.github.io/phmsa-knowledge-graph/`. Ontology terms live under `ontology#`, and instances under `id/`. IRIs are minted from source keys, so every rebuild produces the same IRIs. The full pattern table is in the [architecture](../architecture/architecture.md#iri-scheme). Incidents include the system (`id/incident/hl/20100181`), because 1,957 report numbers appear in both the hazardous liquid and the gas files.

### 5.3 Construction pipeline

*Component ③.*

One batch pipeline turns the snapshot into both databases. Every stage reads the previous stage's output from `data/build/<build-id>/` and writes its own, so any build can be rerun and compared with another. A change to the data means a new build, never an edit inside a database (D7).

| # | Stage | What it does | If it fails |
|---|---|---|---|
| 1 | Normalize and parse | Cleans the PHMSA tables and gives each incident its system-plus-report-number key. Parses the eCFR XML into parts, subparts, sections, paragraphs, cross-references, scoped defined terms and dated versions | A checksum mismatch, a missing column or a non-empty contact column stops the build with a report |
| – | LLM layer (optional) | Reads narratives and final orders ([5.3.1](#531-the-optional-llm-layer)) | The core build runs without it |
| 2 | IDs and lookups | Operators resolve by PHMSA operator ID, and their names become aliases; ID changes after a sale are flagged. A reviewed lookup table maps the 337 manufacturer spellings to one name each (D30). Each citation becomes an alleged violation with its paragraph, category (inferable for 99.5% of citations) and section version | Unmapped spellings and unparsed citations are listed in the build report. A citation that maps to nothing keeps its raw text |
| 3 | Facts and IRIs | Typed Python objects (Pydantic) with deterministic IRIs, serialized to RDF (`facts.nt`) and to Neo4j node and relationship files. Narrative chunks are embedded here with a local model (D16) | Type errors stop the build |
| 4 | SHACL gate | pyshacl validates the whole fact graph, and SHACL-AF rules compute significance (D14) | A model-derived fact that fails is re-extracted with the violation text, up to twice. A source-data problem goes to a quarantine report |
| 5 | Link checks | Every build re-measures the join rates from the data profile: for example, 99.1% of line-pipe incidents to mileage, 98.8% of citations to a section, and 86.9% of Part 192/195 citations to an exact paragraph (D29). Baselines are set as described below the table | A rate more than 0.5 percentage points below its baseline fails the build |
| 6 | Load both stores | RDF goes to GraphDB, with one named graph per source. Nodes and relationships go to Neo4j in batches | Loads are keyed by IRI, so rerunning is safe |
| 7 | Reconcile | Compares counts per entity type across the fact set and both stores | Any mismatch fails the build |
| 8 | Analytics | GDS algorithms and risk scores, written back as nodes and tagged by model version ([5.4](#54-stores-and-analytics)) | Old scores are never mixed with new ones |

**How link-check baselines are set (D39):**
- **The first full build re-derives every rate,** using the data profile's definitions. For example, onshore line pipe means `SYSTEM_PART_INVOLVED` starts with "ONSHORE PIPELINE". The build then compares each rate with the profile, in writing.
- **From then on,** the baseline is the last accepted build's rate.
- **A new snapshot may move a baseline** only with a written note in the build report.
- **Citations to other parts of Title 49 (D44)** link to section stubs: the section's number and title from the eCFR outline, with no rule text. These are mostly Part 193 (LNG) and Part 199 (drug testing), 5.6% of citations in all. So the 98.8% rate holds.
- **Citations to the US Code, or to a whole part,** keep their raw text and link to nothing.

#### 5.3.1 The optional LLM layer

The core build makes no LLM calls (D35). This layer adds facts on top, each marked as model-derived.

**Narratives.** PHMSA's forms already code most of what a narrative says (668 fields for hazardous liquid, 638 for gas). So the model looks only for facts that no field holds. For each narrative it returns:
- **The cause, as the model reads it,** chosen from PHMSA's 8 categories and their sub-causes. The model never sees PHMSA's coded cause. This reading is used only for test 2, and to flag incidents where the text and the code disagree. It never replaces PHMSA's value.
- **Findings,** each of one of five types and each with a verbatim quote:

| Type | Meaning |
|---|---|
| `missed_by_inspection` | An inspection, patrol or alarm that should have caught the problem but didn't |
| `prior_failure_here` | A repeat failure at the same place or component |
| `contributing_condition` | Something that helped cause the failure or made it worse |
| `action_taken` | Repairs, tests or prevention the operator reports |
| `cause_uncertain` | The text itself says the cause is undetermined or still under investigation |

The model never sees PHMSA's coded cause. So whether the model's reading disagrees with the code is computed afterwards in code, as a separate flag, and is not a finding (D40).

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

**Final orders.** For a sample of orders, the model returns one outcome per alleged violation: `upheld`, `withdrawn` or `not decided`, each with its quote. The case's own list of cited rules tells the model which alleged violations to look for. Penalties are not extracted.

```json
{
  "case": "id/case/42026020NOPV",
  "document": "final order",
  "outcomes": [
    {"alleged_violation": "id/case/42026020NOPV/violation/195.402-c-3", "outcome": "upheld", "quote": "..."}
  ]
}
```

**How it runs:**
1. **One request per document:** a fixed instruction block, cached so it is billed at the cache rate after the first request, plus the document text.
2. **One Message Batches job** for the whole set, at half price. Each request's `custom_id` is the incident or case IRI, because results come back in any order.
3. **Structured outputs** guarantee that every answer matches its schema.
4. **Code checks every answer:**
   - each quote must appear in the source text, or that finding is dropped and logged
   - the cause must be a valid PHMSA category and sub-cause pair
   - only the five finding types are allowed
5. **Results are cached,** keyed by input, prompt version and model, so a rerun costs nothing unless the prompt changes.

**Request rules for Claude Haiku 5.5:**
- No `temperature`, `top_p` or `top_k`. The API rejects them on every model since 2026-10-21.
- No assistant prefill, and no reliance on forced tool choice.
- Low effort, or thinking off, for extraction.
- Always check the stop reason, including refusals. Haiku 5.5 has no server-side fallback, so a refused record is logged and left for review.

**Guardrails:**
- The text is data: the stage has no tools, and its output is locked to the schema.
- The model is blind to the answer: it never sees the coded cause.

**The 200-narrative pilot comes first (D34):**
- **Sample:** spread across hazardous liquid and gas, and across all 8 cause categories.
- **Measured:**
  - agreement with PHMSA's causes (test 2)
  - the share of narratives with at least one finding
  - the share of findings that are correct, from a hand check
- **Rule (D40):** read all 8,028 narratives if at least 90% of the pilot's findings are correct. Otherwise stop, and answer CQ7 by searching the narratives and reading the one narrative a question is about.
- **Reported, with no minimum:** how many pilot narratives carry a planner signal (`missed_by_inspection`, `prior_failure_here` or `contributing_condition`). A keyword count over all 8,028 narratives suggests about 12–18%, while `action_taken` appears in about 85%.

### 5.4 Stores and analytics

*Components ⑤ to ⑦.*

**GraphDB Free, the rules graph:**
- the ontology and the SKOS vocabularies
- 49 CFR with versions, paragraphs, cross-references and scoped terms
- the shared entities, with the attributes reasoning needs

Named graphs are kept per source. A rule set handles class and property inference. The significance rule exists twice:
- as SHACL-AF in the pipeline
- as an OWL 2 class in Protégé, for reasoning demonstrations

Both are checked against PHMSA's flag (test 4).

**Neo4j Community Edition with GDS Community and APOC, the incident network** (local, D13, D41):
- operators, incidents and causes
- both kinds of mileage
- manufacturers
- cases, alleged violations and categories
- CFR sections, with their cross-reference edges
- narrative chunks, with a vector index
- saved investigations

Every node carries its `iri`, with a uniqueness constraint.

**Shared IDs.** Operators, incidents, cases, alleged violations and rule sections carry the same IRI in both stores. Only the pipeline writes to either one. The agents' memory tool may write only `Investigation` nodes and their links (D6).

**How the databases run (D41, D46).** Both run in Docker Compose on the laptop, with capped memory.

| Database | Edition | Starting memory cap | Notes |
|---|---|---|---|
| GraphDB 11.5 | Free. Since 11.0 every edition needs a license key. The Free key is free by email, for non-production use, and is renewed for each minor version. It is never committed | Heap 1.5–2 GB | arm64 image; security turned on |
| Neo4j, with GDS Community and APOC | Community | Heap 1 GB (1.5 GB while GDS runs); page cache 512 MB | GDS Community includes every algorithm but uses at most 4 CPU cores. The vector index covers embeddings stored as lists of floats |

- **Docker gets about 5 GB.**
- **Validation runs before the databases start.** It needs 1–2.5 GB in Python, because rdflib uses about 1.1 KB per triple.

**How read-only is enforced (D41):**
- **GraphDB:** a real read-only user. Security is turned on, and the MCP and SPARQL clients log in as a user with read rights on the repository only.
- **Neo4j:** Community Edition has no roles, so read-only is enforced by the clients. The official Neo4j MCP server runs with `NEO4J_MCP_READ_ONLY=true`: its write tool is never registered, and its read tool runs `EXPLAIN` first and rejects anything that isn't a read. The domain tools open read transactions only.
- **The memory tool** is the one code path that may write, and only `Investigation` nodes.

**Analytics, run in Neo4j after each load:**
- **Communities** of operators with similar failure-cause profiles (CQ5).
- **Look-alikes:** operators similar to those that later received large penalties, found through node similarity and FastRP embeddings (CQ6).
- **Centrality** over the rule cross-reference graph.
- **The risk score** for each operator × system × state unit, computed as of a date (CQ8). Its features:
  - incidents per 1,000 miles of onshore line pipe, by cause
  - significant incidents
  - enforcement history per 1,000 miles (D32)
  - the mileage profile
  - the gathering type
  - community and similarity signals

  The model is interpretable: its feature contributions become each unit's "top factors". Scores are stored as `RiskAssessment` nodes, with the model version, the as-of date and the top factors.

**Time is explicit (D15).** Every fact carries a date. Every analytics function and every domain tool takes `as_of`, and ignores facts dated after it.

### 5.5 Tools, agents and the app

*Components ⑧ to ⑩.*

**MCP servers:** the only way agents, and any other MCP client, reach data (D6, D17).

| Server | Source | Use |
|---|---|---|
| GraphDB MCP | Built into GraphDB, at `/mcp` | Free-form SPARQL, read-only |
| Neo4j MCP | The official server | Free-form Cypher, read-only |
| Domain MCP | Written for this project with the MCP Python SDK | 15 tested tools for the known questions (D9) |

The domain server's tool contracts are the table in the [architecture](../architecture/architecture.md#mcp-tools-domain-server) and are part of this spec. In short, they cover:
- rates and counts
- communities and look-alikes
- rule sections, cross-references, and rule text on a date
- cited sections
- the significance check
- narrative evidence and narrative search
- rank and explain
- saving and recalling investigations

**Guardrails on every server:**
- read-only access ([5.4](#54-stores-and-analytics))
- query timeouts and row limits
- no secrets in tool output
- services bound to localhost

**Agents: Anthropic's Python SDK in plain Python (D10).**
- **Build order (D31):**
  1. A single agent with all the domain tools, the evidence ledger and the citation check.
  2. A supervisor with four specialists on the same tools: a graph analyst, a rules expert, a compliance checker and a report writer (D5).
- **Supervisor:** returns its plan as structured output: steps, the specialist for each, their inputs and the dependencies between them.
- **Orchestration:** our own code runs the plan, in parallel where steps don't depend on each other. Each specialist is a tool loop (the SDK's Tool Runner) that holds only its own tools.
- **Evidence ledger (D8):** the orchestrator wraps every tool call. Each result is recorded and given an evidence ID (E1, E2 …) *before* the model sees it. The format is in the [architecture](../architecture/architecture.md#evidence-item-format).
- **Citation check (in code):**
  - every claim cites at least one evidence ID, and every ID exists
  - numbers in a claim match the cited values
  - every rule section named appears in the cited evidence

  A failing claim goes back to the writer once, and is then removed and listed under `removed_claims`. The brief format is in the [architecture](../architecture/architecture.md#brief-format).
- **Memory:** a finished investigation is saved to Neo4j, with PROV-O metadata.
- **Model use:**
  - Claude Haiku 5.5 for every role (D11)
  - effort `high` for the supervisor and the report writer, `medium` for the specialists
  - strict tool schemas with `tool_choice: auto`
  - step and tool-call limits per investigation
  - the same request rules as [5.3.1](#531-the-optional-llm-layer)

**The planner app (D18):** a small Streamlit page with three parts:
- a question box
- the ranked brief
- an evidence panel, where every citation opens the underlying record

It talks only to the orchestrator. Other MCP clients, such as Claude Desktop, can connect straight to the MCP servers.

### 5.6 Cross-cutting

- **Provenance at three levels,** each checkable:
  - source to fact (PROV-O)
  - fact to evidence (the IRIs behind each tool result)
  - evidence to claim (evidence IDs, checked in code)
- **Privacy:**
  - Contact details are removed before the snapshot is published.
  - Names in narratives are replaced with `[NAME]` in the published snapshot, so nothing downstream ever sees them (D45).
  - No web access happens at query time.
- **Secrets:** API keys come from the environment or the `ant` login profile, never from files in the repository.
- **Failures and retries:** the table in the [architecture](../architecture/architecture.md#failures-and-retries) is part of this spec.
- **Observability:** one JSONL trace per run, with these fields per step:
  - run ID, step and role
  - model and effort
  - input, output and cache-read tokens
  - latency
  - tool name, an argument hash and the result size

  Build and evaluation reports are written from the traces.
- **Builds are immutable.** Each records its ID, snapshot release tag, prompt versions and model IDs. Briefs and evaluation results record the build they used.

---

## 6. Evaluation

*Component ⑪.*

### 6.1 The seven tests

The tests run against the same tools and agents the planner uses. Gold answers come from running each gold query against one fixed build ID, so answers can't shift under a test.

| # | Test | Checked against | Target |
|---|---|---|---|
| 1 | Risk-ranking backtest (precision@10, NDCG) | Significant line-pipe incidents per 1,000 miles, 2022 to 2026-08-31 ([6.2](#62-the-backtest)) | Beat three baselines: pipe miles, past incident count and past per-mile rate |
| 2 | Narrative reading | PHMSA's coded causes, plus the hand check of findings | Macro-F1 of at least 0.80 on cause category. The pilot also reports the share of narratives with a finding, and the share of findings that are correct |
| 3 | Name resolution (precision, recall) | Operator IDs, and a hand-checked sample of the manufacturer table | Report both |
| 4 | Significance reasoning | PHMSA's flag | 100%, as a regression check; any disagreement fails the build |
| 5 | Final-order outcomes (F1 per outcome) | Hand-labeled outcomes for a sample of orders | Report the scores |
| 6 | Question answering (accuracy, cost, latency) | About 80 questions, each with a gold SPARQL or Cypher answer | Plain vector search, the single agent and the multi-agent system, compared. The graph-based configurations should win |
| 7 | Brief faithfulness | The cited records, scored by a model acting as judge and spot-checked by hand | Report the score |

### 6.2 The backtest

**What counts as a correct pick (D43): a unit that turns out riskier than its size explains.**
- **Scored units:** operator × system × state units with at least 100 miles of onshore line pipe in the as-of year.
- **The outcome:** significant line-pipe incidents per 1,000 miles per year during the outcome window, using the unit's average reported mileage over that window.
- **A positive:** a unit in the top 10% of that rate among all scored units of its system, nationally. NDCG uses the rate itself as the graded relevance.
- **Why not "had any significant incident":** under that target, big units are almost always right because they're big. Ranking Texas liquid units by pipe miles already gets 8 of the top 10 right, and ranking by past incident count gets 10 of 10. Under the per-mile target, the same two rankings get 0 and 1 of 10, leaving room to show what the joined data adds.
- **The "any significant incident" version is still reported** alongside, as a sanity check.

**Windows and baselines:**
- **Training:** features as of 2017-12-31, scored against outcomes from 2018 to 2021.
- **Testing:** features as of 2021-12-31, scored against outcomes from 2022 to 2026-08-31.
- **The three baselines,** run through the same code: pipe miles, past significant-incident count, and past per-mile rate. The past per-mile rate is the toughest simple baseline.
- **Rule wording:** every rule lookup uses the wording in force at its cutoff date. 120 sections in force today changed in 2022 or later.
- **Gas gathering isn't scored (D38).** Type C entered PHMSA's data in 2022, so it has no history before the test window, and Types A and B have too few incidents. Gathering miles and incidents are reported as counts and per-mile rates. Gathering is its own system, so a gas transmission unit never picks up gathering miles.
- **Enforcement isn't part of the target.** Enforcement cases carry a PHMSA region, not a state, so they can't be tied to a state unit. Enforcement history stays a feature.
- **Where the ranking is scored:** within each state and system, as CQ8 asks. The scores are averaged over every state-system pair with at least 10 scored units and at least one positive.

### 6.3 Running the tests

- Full runs happen at milestones. During development, small fixed subsets keep the cost down.
- A full question-answering run costs about $1.40.
- Results are published in `docs/evaluation/` at release 1.0.

### 6.4 Hand-checking budget

These need a person, the maintainer:

| Check | For | Estimate |
|---|---|---|
| The pilot's findings, 200 narratives | Test 2 and the read-all rule | About 2 hours |
| Final-order outcomes, for a sample | Test 5 | 2–3 hours |
| The manufacturer lookup table | D30 and test 3 | About 1 hour |
| Spot checks of briefs | Test 7 | About 1 hour |
| Review of the 80 questions, drafted by the builder | Test 6 | 1–2 hours |

That is about 8 hours in all. The builder sizes the samples to fit this budget.

---

## 7. Decision register

These are the [architecture's](../architecture/architecture.md#key-decisions) decisions after the review. **Agreed** means the maintainer approved it. A date marks a decision settled after 2026-10-22.

| ID | Decision | Status |
|---|---|---|
| D1 | Two stores split by strength, sharing IRIs | Agreed |
| D2 | One construction pipeline feeds both stores | Agreed |
| D3 | The ontology generates shapes, IRI rules and the Neo4j mapping | Agreed |
| D4 | SHACL gate before loading; model facts self-correct | Agreed |
| D5 | A supervisor plus four specialists | Agreed (after the single agent) |
| D6 | Agents reach data only through MCP; only the pipeline writes, plus memory writes | Agreed |
| D7 | Snapshots and build output are the system of record; full rebuilds, no live sync | Agreed |
| D8 | An evidence ledger filled by tools; a citation check in code | Agreed |
| D9 | Fixed domain tools first; free-form queries as the fallback | Agreed |
| D10 | Anthropic's Python SDK in plain Python; no LangChain or LangGraph | Agreed (2026-10-22) |
| D11 | Claude Haiku 5.5 for every role | Agreed |
| D12 | Bulk extraction through Message Batches, structured outputs and a cache | Agreed |
| D13 | Local Neo4j with the GDS plugin | Agreed |
| D14 | Significance rules as SHACL-AF in the pipeline, plus an OWL 2 class in Protégé | Agreed (2026-10-23) |
| D15 | Dated facts and `as_of` everywhere; a rolling-origin backtest | Agreed |
| D16 | A local embedding model for the vector index | Agreed |
| D17 | Reuse GraphDB's and Neo4j's MCP servers; write only the domain server | Agreed |
| D18 | A Streamlit planner app | Agreed |
| D19 | The IRI base under the project's GitHub Pages domain | Agreed (2026-10-25) |
| D20 | The flagged files are the incident source; `SIGNIFICANT` is an answer key only | Agreed |
| D21 | Per-mile rates for onshore line pipe only, one mileage dimension at a time | Agreed |
| D22 | An alleged-violation node between each case and the rule it cites | Agreed |
| D23 | Two mileage measures; mileage IRIs by system, operator, year (and state) | Agreed |
| D24 | Dated versions per section; the case's opened date picks the version | Agreed |
| D25 | One concept per defined term and the place that defines it | Agreed |
| D26 | Gas gathering kept by type | Agreed |
| D27 | Add 49 CFR Part 191 | Agreed |
| D28 | Read final orders for outcomes, not citations; no penalties | Agreed |
| D29 | Link checks as a build gate | Agreed |
| D30 | A reviewed manufacturer lookup table | Agreed |
| D31 | A single agent first | Agreed |
| D32 | Enforcement history per 1,000 miles in the risk model | Agreed |
| D33 | Snapshots as GitHub releases with checksums; contact details removed | Agreed |
| D34 | A 200-narrative pilot before any full run, with the read-all rule in [5.3.1](#531-the-optional-llm-layer) | Agreed |
| D35 | The core build makes no LLM calls; the LLM layer is optional | Agreed |
| D36 | Narrative findings limited to five types, each with a verbatim quote that code locates | Agreed (2026-10-22) |
| D37 | Both databases run with capped memory on the 8 GB laptop | Agreed (2026-10-22) |
| D38 | A ranking unit's system is hazardous liquid, gas transmission or gas gathering; gathering keeps its type and is reported, not ranked; storage incidents are operator-level only | Agreed (2026-10-23) |
| D39 | Link-check baselines are re-derived on the first full build; a drop of more than 0.5 points below the last accepted build fails the build | Agreed (2026-10-25) |
| D40 | Read all narratives if at least 90% of the pilot's findings are correct, with no minimum share; code, not the model, flags disagreement with PHMSA's cause | Agreed (2026-10-23) |
| D41 | Both databases in Docker Compose with capped memory; Neo4j Community, read-only through its MCP server and read transactions; GraphDB with a real read-only user | Agreed (2026-10-23) |
| D42 | The Oct 26 slice runs on `data-2026-10` without narratives; `data-2026-11` (Part 191, the earlier wording, final orders fetched by script, names scrubbed) follows the week after | Agreed (2026-10-25) |
| D43 | The backtest target is per-mile risk (top 10% of significant line-pipe incidents per 1,000 miles), with the past per-mile rate as a third baseline | Agreed (2026-10-22) |
| D44 | Citations to other parts of Title 49 link to section stubs (number and title only) | Agreed (2026-10-23) |
| D45 | Names in narratives are replaced with `[NAME]` in the published snapshot | Agreed (2026-10-23) |
| D46 | Keep GraphDB Free, with a free license key that is never committed | Agreed (2026-10-23) |

---

## 8. Left to the builder

These choices don't change what gets built, so the builder makes them and records them in the build plan or the code:
- **Memory tuning:** adjusting the starting caps in [5.4](#54-stores-and-analytics) after measuring them.
- **The GraphDB rule set:** RDFS-Plus or OWL 2 RL.
- **Organization terms:** Schema.org or FIBO, and how far to align with the Open Energy Ontology.
- **The embedding model and chunking:** for example BAAI/bge-small-en-v1.5, with one or two chunks per narrative.
- **The risk model:** regularized logistic regression or small gradient-boosted trees, chosen with the backtest's training window only, never the test window.
- **Prompt wording and schema details** for extraction and the agents, kept in versioned files.
- **Domain tool details** beyond the contracts, such as defaults, limits and parameter names.
- **The 80 test questions:** the builder drafts them, and the maintainer reviews them ([6.4](#64-hand-checking-budget)).
- **Samples:** the pilot's stratification, and the size and stratification of the final-order sample, within the hand-checking budget.
- **Test fixtures:** a few operators with their incidents, cases, mileage and cited sections, keeping the joins intact.
- **CI:** lint, type checks and unit tests on the fixtures.
- **The app's layout.**

---

## 9. Risks and open checks

| # | Risk or check | Plan |
|---|---|---|
| Q3 | GraphDB's built-in MCP server in the Free edition: the 11.5 documentation sets no edition limit on it, but its edition table doesn't list it either | Confirm at setup. Fall back to SPARQL tools in the domain server |
| Q6 | ~~Final orders may lack text layers~~ | Answered: PHMSA publishes a text version of each order, and orders state a finding for each item |
| Q7 | ~~Narratives may name people~~ | Answered: about 50 do. Names are scrubbed in `data-2026-11` (D45) |
| R1 | Too much work for one person | Core first (section 10); the single agent before the multi-agent system; stretch goals last |
| R2 | The two stores drift apart | One pipeline, one ontology, full rebuilds and the reconcile gate |
| R3 | Narrative reading isn't good enough | The pilot and its read-all rule; coded fields stay the default |
| R4 | Earlier rule wording is missing for 42.3% of citations | Those links go to the section with a "wording may differ" flag, which briefs show |
| R5 | Operator IDs change when pipelines are sold | Flag the changes (5 of the 290 case-to-incident links) |
| R6 | 8 GB of memory for two databases plus the pipeline | Measured: validation needs 1–2.5 GB. The databases are capped ([5.4](#54-stores-and-analytics)) and stopped while validation runs |
| R7 | The schedule: nothing was built before the first milestone | The Oct 26 milestone is a mini slice built on Oct 25; the rest moves into the later milestones (section 10) |
| R9 | GraphDB's license key is requested by email and renewed for each minor version | Request it before setup. Until it arrives, the RDF side runs in Python (rdflib) with the same SPARQL queries |
| R8 | The per-mile target is noisy: few units have more than one significant incident in a window | NDCG on the rate, as well as precision@10; the sanity-check version reported alongside; small-mileage units excluded |

---

## 10. Build order and milestones

**Build order:** each step leaves something that runs and is tested.

1. **Setup:**
   - the package and pinned dependencies
   - a Makefile
   - Docker Compose for GraphDB and Neo4j, with capped memory
   - CI on the sample fixtures
2. **A thin first slice:** a few operators with their incidents, cases, mileage and cited sections, loaded into both stores and answering two or three competency questions end to end.
3. **The full core pipeline:**
   - ingest all sources
   - parse 49 CFR
   - build the ontology, vocabularies, shapes and mapping
   - facts and IRIs
   - the SHACL gate and link checks
   - load and reconcile
4. **Analytics:** rates, as-of features, GDS, the risk score and the backtest (test 1).
5. **The LLM layer:** the 200-narrative pilot (test 2) and the read-all decision; then the final-order sample (test 5).
6. **Tools:** the domain MCP server, and the GraphDB and Neo4j servers set up read-only.
7. **The single agent,** with the evidence ledger and the citation check.
8. **The supervisor and four specialists,** on the same tools.
9. **The planner app.**
10. **The full evaluation:** tests 1 to 7, published in `docs/evaluation/`.

**Milestones.** These replace the [roadmap's](../../ROADMAP.md) dates.

| Milestone | Target | Steps | Done when |
|---|---|---|---|
| Design | Oct 25 | This spec, and the plan for the slice | Done: approved on Oct 25 |
| First build: a mini slice | Oct 25, for the Oct 26 defense | 1 and 2, on `data-2026-10` without narratives | 3–4 operators, including Enbridge and the 2010 Marshall spill, with their incidents, cases, mileage and cited sections, are loaded under the first ontology and the SHACL gate. CQ1 to CQ3 are answered end to end |
| Core complete | Nov 9 | 3, 4, and the narrative pilot from 5 | All sources are loaded and the gates pass. CQ1 to CQ7 are answered from the graphs, test 1 is run, and test 2 and the read-all decision are done |
| Second build: the agents | Nov 16 | 6 to 8 | CQ8 briefs work from the single agent and the multi-agent system, and a first run of test 6 compares them with plain vector search |
| Release 1.0 | Dec 7 | The final-order sample from 5, then 9 and 10, plus hardening and the deployment comparison | All seven tests are reported, and the results are published |

**The maintainer's hand checks** fall in the "core complete" window (the pilot) and the release window (final orders, the manufacturer table, brief spot checks and the question review).

---

## Approval

Approved by the maintainer on 2026-10-25. Next:
1. A plan is written for each milestone in `docs/design/`, task by task, starting with the slice (`plan-01-slice.md`).
2. The architecture moves to v0.3, with the changes in [section 4](#4-what-changed-in-the-design-review) and the decision register in [section 7](#7-decision-register).
3. The roadmap takes the new milestone dates.
