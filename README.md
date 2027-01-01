# PHMSA Knowledge Graph

A knowledge graph of U.S. pipeline safety, built from public data published by the Pipeline and Hazardous Materials Safety Administration (PHMSA): pipeline incidents, the miles of pipe each company operates, enforcement cases, and the federal safety rules those cases cite (49 CFR Parts 191, 192 and 195).

The goal is a tool that helps a safety regulator decide where to inspect next, where every answer traces back to the source records and to the exact rule paragraphs involved.

**[Try the live planner](https://hemanthrayuduu.github.io/phmsa-knowledge-graph/).** Open a state's inspection brief, or ask a question in plain English, and see the records behind the answer as a graph. No sign-up; each visitor can ask 5 questions a day. The first visit after a quiet spell takes about 20 seconds to start.

> **Status: Release 1.0, built and measured.** Every incident, enforcement case and mileage record is built and loaded into RDF and Neo4j, and the rules graph into GraphDB (or rdflib without a license key). A risk ranking is backtested; communities, look-alikes and central rules are computed in Neo4j; and a domain MCP server, agents that write cited inspection briefs, and a planner app run live on Claude Haiku 5.5. All seven tests are measured, and test 6 again on fresh questions, for $7.36 of model calls in all. The rules are parsed to the paragraph, with defined terms and dated versions, every fact carries its source's provenance, and builds are gated on eight join rates. The numbers are in [Results](#results), the design is in [docs/design](docs/design/design-spec.md), and later work is on the [roadmap](ROADMAP.md).

## Why a knowledge graph

PHMSA publishes four datasets that were never designed to work together. Linked through shared keys, they answer questions that none of them answers alone:

- Which companies have the most corrosion incidents per mile of pipe laid in the 1950s and 1960s?
- Which rules are cited most often after incidents, and had the company been cited under them before?
- What did a rule say on the day an enforcement case was opened?

## How the data connects

![How the four data sources connect](docs/data/data-connections-map.png)

| Link | Join key | Match rate |
|---|---|---|
| Incident to the company's pipe mileage that year | company + year + state | 99.1% of onshore line-pipe incidents |
| Incident to a company that files annual reports | operator ID | 99.9% |
| Enforcement case to the incident it names | report number | 290 links to 257 incidents |
| Cited rule to a section of today's 49 CFR | citation text | 98.8% of 17,852 citations (94.4% to a section with its rule text, 4.4% to one known only by its title) |
| Cited rule (Parts 192 and 195) to an exact paragraph | citation text | 86.9% |

The [data profile](docs/data/data-profile.md) covers each source and the findings that shape the design, from repeated incident numbers to rule changes inside the test window.

## Architecture

- **Rules graph (RDF and OWL in GraphDB):** 49 CFR sections, paragraphs, cross-references, defined terms and dated versions, validated with SHACL.
- **Incident network (Neo4j):** companies, incidents, pipe mileage, enforcement cases and alleged violations, with graph data science for patterns and similarity.
- **One ontology** shared by both stores through common identifiers (IRIs).
- **GraphRAG, MCP tools and agents** that answer questions and draft inspection briefs, citing the records behind every claim.
- **An evaluation harness** with seven tests, including a backtest that ranks companies using data up to 2021 and scores the ranking against what happened in 2022–2026.

Details: the [architecture](docs/architecture/architecture.md) and a plain-English [business overview](docs/business-overview.md).

## Results

### The seven tests

Every test has a report in [docs/evaluation](docs/evaluation/), and each report names its build, model and prompt versions. The live runs used Claude Haiku 5.5 and cost $7.36 in all ([costs](docs/evaluation/costs.md)).

| Test | What it measures | Result |
|---|---|---|
| [1](docs/evaluation/test-1-backtest.md) | The risk ranking, made with data known at the end of 2021 and scored on 2022 to 2026-08-31 | nDCG@10 0.496: ahead of pipe miles (0.463) and the past per-mile rate (0.486), behind the past significant count (0.500) |
| [2](docs/evaluation/test-2-narratives.md) | The model reading 200 incident narratives | Cause category macro F1 0.71; 84 of 94 checked findings correct (89.4%), under the 90% bar, so no finding enters the graph |
| [3](docs/evaluation/test-3-names.md) | Name resolution | Operators: 95.2% recall at 100% precision on PHMSA's own spellings. Manufacturers: the rule-based draft keeps 76.3% of its names against the reviewed table, at 100% recall |
| [4](docs/evaluation/test-4-significance.md) | Significance reasoning | The SHACL-AF rule and the OWL class agree with PHMSA's flag on 8,062 of 8,062 incidents |
| [5](docs/evaluation/test-5-final-orders.md) | The model reading 30 final orders, against 130 hand labels | Macro F1 0.60 (upheld 0.80); the graph keeps the hand labels |
| [6](docs/evaluation/test-6-questions.md) | 80 competency questions: the agents against text search | Single agent 0.92, multi-agent 0.91 (each the mean of two runs), hybrid search 0.05, vector search 0.01 |
| [6, fresh](docs/evaluation/test-6-fresh.md) | 40 new questions, fixed before one run, with nothing changed afterward | 32 standard questions: single agent 0.87, multi-agent 0.81, hybrid search 0.00, vector search 0.05. 8 hard ones: 0.63, 0.69, 0.00 and 0.00 |
| [7](docs/evaluation/test-7-faithfulness.md) | Each brief claim against the evidence it cites, read by a judge model | Supported: multi-agent 86.1%, single agent 76.1%; the judge matched 13 of the maintainer's 17 blind marks |

The scores of tests 6 and 7 are optimistic: general fixes were made after reading the first runs on the same questions and briefs, and each report says which. The fresh questions are the fairer measure of the agents, though a small one. Two things to know about them: the API refused 20 questions at a spending limit and they were asked again (counted as 0, the agents' standard scores are 0.78 and 0.69), and the scoring code has a mistake that lowers some hard scores (by the written rule, 0.88 and 0.75). The report explains both. The [deployment comparison](docs/evaluation/deployment-comparison.md) sets the local deployment, measured on the release build, beside a hosted one.

### The full graph

`make build` reads every incident, enforcement case and mileage record in the snapshot, checks the facts with SHACL and loads Neo4j.

| What | Count |
|---|---|
| Incidents | 8,062 (6,009 hazardous liquid, 2,053 gas) |
| Enforcement cases | 5,089 |
| Alleged violations (rule citations in those cases) | 17,852 |
| Pipe-mileage records, by installation decade | 50,937 |
| Pipe-mileage records, by material | 33,214 |
| Operators (named from their latest filing, other names kept as aliases) | 2,942 |
| Pipe manufacturers (from the reviewed lookup: drafted by Claude, checked by the maintainer) | 201 |
| Rule sections of Parts 191, 192 and 195, with their paragraphs | 419 sections, 3,687 paragraphs |
| Defined terms, and dated versions of the sections | 169 terms, 1,163 versions |
| Text chunks for vector search (8,028 narratives, and the rule paragraphs) | 8,628 narrative chunks, 3,813 rule chunks |
| RDF triples, in one named graph per source with PROV-O provenance | 1,157,819 |
| Neo4j | 132,193 nodes (including the chunks, a build marker and 40 saved investigations), 182,957 relationships |

PHMSA's written definition of a significant incident runs as SHACL-AF rules. Its result agrees with PHMSA's own flag on all 8,062 incidents, and the build stops on any disagreement. Every build also measures eight join rates (incidents to mileage, citations to sections, paragraphs and rule versions, and others) and fails when one drops more than half a point below its accepted baseline; `build-report.md` explains each rate's difference from the data profile. The release build took 84 s and peaked at 1,130 MB of memory on an 8 GB laptop. [The deployment comparison](docs/evaluation/deployment-comparison.md) sets that and the tool latencies beside what a hosted deployment would cost.

### The risk ranking, backtested

A unit is an operator, a system and a state, with at least 100 miles of onshore pipe. The risk model scores each unit from its history: its significant incidents per mile, its incidents per mile of any kind (both pulled toward the national rate, so a short pipeline with one incident doesn't top the list), and the share of its pipe laid before 1970. The weights were chosen by a search scored on 2018 to 2021 only, and that search gave enforcement history and the old-pipe share no weight.

The backtest scores the model on what it didn't see. It ranks units using data known at the end of 2021 (for miles, the latest annual report already due then, 2020's: gas files by March 15 and hazardous liquid by June 15 of the next year), then checks the ranking against 2022-01-01 to 2026-08-31. A correct pick is a unit in the top 10% nationally for significant incidents per 1,000 miles per year in that window. "Significant" is the project's own rule, never PHMSA's flag. Each ranker orders the units within every state and system, and the scores average over 21 state and system pairs with at least 10 scored units and at least one correct pick (10 hazardous liquid, 11 gas transmission). P@10 is the share of a state's top 10 that are correct picks. nDCG@10 also rewards putting the units with the highest rates first.

| Ranker | Liquid P@10 | Liquid nDCG@10 | Gas transmission P@10 | Gas transmission nDCG@10 | Both P@10 | Both nDCG@10 |
|---|---|---|---|---|---|---|
| Risk model | 0.150 | 0.433 | 0.145 | 0.554 | 0.148 | 0.496 |
| Pipe miles | 0.070 | 0.328 | 0.127 | 0.586 | 0.100 | 0.463 |
| Past significant count | 0.120 | 0.387 | 0.136 | 0.603 | 0.129 | 0.500 |
| Past per-mile rate | 0.140 | 0.405 | 0.155 | 0.559 | 0.148 | 0.486 |

The model leads on hazardous liquid and trails on gas transmission. On hazardous liquid it beats all three baselines on nDCG@10 (0.433, against 0.405 for the past per-mile rate, the best of them) and on P@10. On gas transmission it trails all three on nDCG@10 (0.554, against 0.559 for the past per-mile rate). Across both systems it beats pipe miles and the past per-mile rate on nDCG@10 by a small margin (0.496 against 0.486) but not the past significant count (0.500), and its P@10 ties the past per-mile rate. An earlier version of this backtest used each cutoff year's mileage as if it were known on December 31, before the annual reports were due; correcting that narrowed the model's lead over the past per-mile rate from 0.036 to 0.010.

On the easier question of whether a unit has any significant incident at all, pipe miles and the past significant count do better than the model and the past per-mile rate ties it (for both systems, P@10 of 0.376 for pipe miles, 0.410 for the past significant count and 0.343 for the past per-mile rate, against 0.343 for the model; on hazardous liquid alone the model, at 0.340, beats the past per-mile rate, at 0.300). A large unit is usually right just by being large, which is why this is not the main target. This is one test window and no significance test was run, so small differences shouldn't be over-read. Nothing was tuned on the test window. The full method and every table are in [docs/evaluation/test-1-backtest.md](docs/evaluation/test-1-backtest.md).

### Name resolution and significance (tests 3 and 4)

[Test 3](docs/evaluation/test-3-names.md) looks up every operator name PHMSA writes, through the `find_operator` tool the agents use, and scores it against the operator ID the name was filed under. A lookup that finds several operators is called ambiguous and never picks one. These are the exact spellings the graph indexes, so its 95.2% recall at 100% precision is a ceiling; the report's variants (a legal suffix dropped, "&" for "and") try other spellings. The manufacturer half scores the rule-based draft table against the reviewed one, which Claude drafted and the maintainer checked: 76.3% precision and 100% recall.

[Test 4](docs/evaluation/test-4-significance.md) compares the project's two definitions of a significant incident, the SHACL-AF rule and the OWL class `kg:SignificantIncident`, with PHMSA's flag. Both agree on all 8,062 incidents.

### One ranking: hazardous liquid units in Texas

`--system` takes `hl` (hazardous liquid) or `gt` (gas transmission).

```bash
.venv/bin/phmsa-kg rank --state TX --system hl -k 5
```

```text
risk-v0.1 (prior 5), hl units in TX as of 2026-08-31
rank  operator                         operator_id  miles  sig  sig/1000mi-yr  enforcement  score  top factors
----  -------------------------------  -----------  -----  ---  -------------  -----------  -----  -------------------------------------
1     WESTERN MIDSTREAM PARTNERS, LP   473          415    6    1.90           2.53         8.19   shrunk_incident_rate, shrunk_sig_rate
2     MARATHON PIPE LINE LLC           32147        592    7    1.86           1.10         5.55   shrunk_sig_rate, shrunk_incident_rate
3     SUNOCO PIPELINE L.P.             18718        935    35   0.82           1.61         5.51   shrunk_sig_rate, shrunk_incident_rate
4     HARVEST MIDSTREAM COMPANY        30782        485    9    1.32           1.82         5.23   shrunk_sig_rate, shrunk_incident_rate
5     KINDER MORGAN WINK PIPELINE LLC  31957        433    6    0.84           0.00         4.30   shrunk_sig_rate, shrunk_incident_rate
```

`miles` is the unit's onshore pipe in its 2025 annual report, and `sig` is its significant line-pipe incidents since 2010, with the same count per 1,000 miles per year beside it. `enforcement` is the operator's cases opened in the last five years per 1,000 miles, shown for context because the model gave it no weight. The top factors are the two features that add the most to the score. Here both are incident rates, shrunk toward the national rate.

These rankings are inspection priorities, a place to look first. They are not findings that any operator did something wrong.

### Incident rates by installation decade (CQ4)

`phmsa-kg ask cq4 --system gt` (or `hl`) answers the decade part of CQ4 in Cypher: line-pipe incidents per 1,000 mile-years, by the decade the item involved was installed, nationally for 2010 to 2025. A mile-year is one onshore mile of pipe in one report year, in the decade that pipe was installed. The same table is computed separately in Python, and a test checks that the two agree.

Gas transmission:

| Installed | Incidents | Mile-years | Rate |
|---|---|---|---|
| pre-1940 | 57 | 122,049 | 0.467 |
| 1940s | 92 | 333,690 | 0.276 |
| 1950s | 195 | 1,053,428 | 0.185 |
| 1960s | 205 | 1,102,905 | 0.186 |
| 1970s | 75 | 471,848 | 0.159 |
| 1980s | 44 | 398,363 | 0.110 |
| 1990s | 38 | 477,255 | 0.080 |
| 2000s | 36 | 457,600 | 0.079 |
| 2010s | 54 | 253,419 | 0.213 |
| 2020s | 12 | 35,512 | 0.338 |

808 of 862 line-pipe incidents have an installation year.

Hazardous liquid:

| Installed | Incidents | Mile-years | Rate |
|---|---|---|---|
| pre-1940 | 65 | 120,697 | 0.539 |
| 1940s | 111 | 243,702 | 0.455 |
| 1950s | 234 | 539,045 | 0.434 |
| 1960s | 228 | 536,543 | 0.425 |
| 1970s | 149 | 469,621 | 0.317 |
| 1980s | 97 | 274,688 | 0.353 |
| 1990s | 94 | 287,480 | 0.327 |
| 2000s | 75 | 243,341 | 0.308 |
| 2010s | 300 | 482,485 | 0.622 |
| 2020s | 45 | 48,712 | 0.924 |

1,398 of 1,793 line-pipe incidents have an installation year.

In both systems the rate is high for the oldest installation years, lowest from the 1970s to the 2000s, and high again for the 2010s and 2020s, a U shape. The newer end of that shape is mostly newer equipment, not newer pipe, and the table doesn't show that newer pipe fails more. PHMSA's installation year is the year the item involved in the incident was installed, and that item can be a valve, pig trap, flange or fitting, while the mileage it is divided by counts pipe only, by the decade the pipe was installed. A check on the raw files found that for hazardous liquid, 89 to 95% of the incidents in the decades before 1970 involve pipe or a weld, against 41% for the 2000s, 34% for the 2010s and 13% for the 2020s, and that counting only pipe and welds, the liquid rates fall steadily, from 0.51 for pre-1940 to about 0.12 to 0.21 for the newest decades. The newer equipment is probably on older lines. Gas transmission uses the same field, so read its newer decades the same way. The 2020s have the fewest mile-years and rest on few incidents (12 gas, 45 liquid). Incidents with no installation year are left out of the tables, and the line under each says how many have one. 

`phmsa-kg ask cq4 --system gt --by material` answers the material part: the same rate for steel, plastic and other pipe (cast iron, wrought iron, composite and other), nationally, with the incidents that name no material counted apart and given no rate. The material is that of the item involved, which is not always the pipe, and the annual reports give material miles with no state.

`phmsa-kg ask cq4 --system gt --by manufacturer` counts the line-pipe incidents by the pipe manufacturer they name, with each one's share. There are no rates, because the annual reports give no miles by manufacturer. The incident files write the same company many ways, so `data/lookups/manufacturers.csv` maps each spelling to one name. It is a draft that `phmsa-kg lookups manufacturers --draft` generates and the maintainer reviews at release.

### Communities of companies with similar failure causes (CQ5)

`phmsa-kg communities --system hl` (or `gt`) profiles each operator with at least 5 incidents of that system by the share of its incidents in each cause category, joins operators whose profiles are alike, and finds the communities with Louvain. `--save` keeps them in Neo4j. Hazardous liquid has 5 communities among 138 profiled operators, and none is left out. Gas transmission has 5 among 58, and 3 operators are in none. These are the two largest communities of each system:

| System | Community | Operators | Top causes (share of the community's incidents) |
|---|---|---|---|
| Hazardous liquid | 1 | 45 | CORROSION FAILURE 38%, EQUIPMENT FAILURE 36%, INCORRECT OPERATION 13% |
| Hazardous liquid | 2 | 41 | EQUIPMENT FAILURE 58%, INCORRECT OPERATION 13%, MATERIAL FAILURE OF PIPE OR WELD 10% |
| Gas transmission | 1 | 17 | EQUIPMENT FAILURE 39%, MATERIAL FAILURE OF PIPE OR WELD 14%, EXCAVATION DAMAGE 13% |
| Gas transmission | 2 | 14 | EQUIPMENT FAILURE 63%, INCORRECT OPERATION 10%, CORROSION FAILURE 8% |

Equipment failure is the first or second cause in all four, so the communities differ mostly in what comes with it. A community groups operators by the causes of their incidents. It says nothing about whether any of them did something wrong.

### The most central rule sections

`phmsa-kg central-rules` ranks the sections of 49 CFR Parts 191, 192 and 195 by PageRank over their cross-references: a section is central when central sections refer to it. The top 5 are below, and `-k 10` and `--part` give more. Citations are the alleged violations in enforcement cases that cite the section.

| Rank | Section | Title | Score | Citations |
|---|---|---|---|---|
| 1 | §192.105 | Design formula for steel pipe. | 5.049 | 0 |
| 2 | §192.18 | How to notify PHMSA. | 4.099 | 0 |
| 3 | §195.50 | Reporting accidents. | 3.893 | 14 |
| 4 | §195.52 | Immediate notice of certain accidents. | 3.616 | 82 |
| 5 | §192.3 | Definitions. | 2.477 | 1 |

§192.7 (referred to by 56 sections) and §195.3 (referred to by 32) are left out of the ranking: they incorporate documents by reference, and many sections refer to them. Being central in the rule text is not the same as being cited often: no case cites §192.105 or §192.18, and §195.402, the most cited of the top 10, ranks sixth.

### Look-alike companies (CQ6)

`phmsa-kg lookalikes --operator 11169` lists the companies most like one company, and `lookalikes --save` keeps every company's 5 most similar in Neo4j. A company with at least 5 incidents or 3 enforcement cases is profiled by the causes of its incidents and the violation categories of its alleged violations, and embedded with FastRP; the look-alikes are the companies whose embeddings have the highest cosine similarity, computed exactly. Scores bunch near 1 (Enbridge's top 5 are 0.993 to 0.997), so read the rank, not the score.

`lookalikes --penalized --seeds 10` checks whether that similarity means anything. It profiles every company using only what is dated up to 2021-12-31. A large penalty is an assessed penalty of at least $192,500, the 90th percentile of the penalties above $0 known by then: assessed in cases opened up to then whose final order (or closing) was dated by then. Of 439 profiled companies, 24 were assessed one in a case opened later. For each of the 24, it takes the 5 most similar companies that weren't (86 companies in all), and asks how many of those were assessed any penalty above $0 in a case opened after 2021.

The exact rate depends on FastRP's random start, so the result is a range. Over seeds 1 to 10, the share of look-alikes later penalized was 16% at the lowest, 22% on average and 26% at the highest, against a base rate of 13% for the other companies every time, because the 24 companies and that base rate don't depend on the seed. With the default seed (42), for example, 17 of the 86 (20%) were, against 55 of the other 415 profiled companies (13%). So the look-alikes were penalized more often than other companies under every seed tried, but the size of the gap varies.

The base rate is rough, and its biases run both ways. The 415 include the 86 look-alikes themselves, which narrows the gap, and companies with incidents but no enforcement cases, which are less likely to be penalized and widen it. The likely confounder is a company's own history: a company with earlier cases is both closer to the targets in the embedding and more likely to be penalized again, so the similarity may be picking up past enforcement more than anything else. This is one cutoff date and 24 companies, and no significance test was run.

Results repeat exactly on one loaded database, but FastRP's random vectors also depend on Neo4j's internal node IDs, so after a rebuild the scores, and the order of near-ties, can shift slightly.

Three queries in [queries/browser/](queries/browser/) draw the results as graphs in Neo4j Browser (http://localhost:7474): `communities.cypher` (one community, its members and their causes), `lookalikes.cypher` (a company and its look-alikes) and `central-rules.cypher` (the top sections and their cross-references). Paste one into the query bar. The first two read what `make demo-db` saves.

### The MCP server, the agents and the planner app

The domain MCP server (`phmsa-kg mcp serve`) offers 22 read-only tools over the graphs, and one write, `save_investigation`. Every result is an evidence item with its source IRIs. The free-form `cypher` and `sparql` tools are guarded: one read statement, 50 rows, and no write, no `LOAD CSV`, no `SERVICE`. The [MCP clients page](docs/mcp-clients.md) shows how to connect Claude Desktop to it, to the official Neo4j server and to GraphDB.

Two agent setups draft a cited inspection brief or answer a question, with Claude Haiku 5.5 and the domain tools only: a single agent, and a supervisor with three specialists and a report writer. Every tool result gets an evidence ID before the model sees it. Code then checks each claim against that evidence and removes whatever fails. The caveats are not checked. A spend guard shared by every checkout logs each call and stops at $25 of the $30 budget. The planner app (`make app`) makes a state's inspection brief or asks a question through either setup. It shows the agents' steps as they work, and then the answer with a graph of the records behind it, each of which opens. It also reads saved investigations without an API key. [deploy/README.md](deploy/README.md) says how to host a public copy with limited questions.

Both setups run live on Claude Haiku 5.5; a live run needs `ANTHROPIC_API_KEY` in the environment or in `.env`. On the 80 competency questions of test 6 the single agent scores 0.92 and the multi-agent system 0.91; on 32 fresh ones, 0.87 and 0.81. In test 7 a judge model found 86.1% of the multi-agent system's brief claims, and 76.1% of the single agent's, fully supported by the evidence they cite. A brief costs about $0.02. The agents work from the top 5 units of the ranking, so a brief can be no more accurate than that excerpt: in the backtest, P@10 for hazardous liquid was 0.150, about one correct pick in seven.

Release 1.0 is tagged `v1.0.0`. It was built from the snapshot `data-2026-11`, which `data-2027-01` has replaced: the same data with more names removed ([data/README.md](data/README.md)). The [release notes](docs/release-notes/1.0.md) list what 1.0 holds and its known limits, and the [roadmap](ROADMAP.md) lists later work.

## Safety, privacy and standards

This project is safe to read, run and try as a research demonstration. It is not a certified safety product, and nobody should decide where to inspect, dig or operate a pipeline from its answers alone.

**What keeps it safe:**

- **AI answers are checked and labeled.** Code compares each claim with the records it cites and removes a claim that fails. Every answer on the planner page says that AI wrote it, in words and in a form that programs can read. Answers can still be wrong: on fresh questions the agents scored 0.87 and 0.81 out of 1, and in the backtest about one hazardous liquid pick in seven was right.
- **The AI can only read the graph.** Its free-form query tools accept one read statement and return at most 50 rows. The public copy's database is read-only, and nothing outside its container can reach it.
- **Personal details are removed from the data.** The names, e-mail addresses and phone numbers of the people who filed reports are gone, and so is every name found in two reviews of the incident narratives and orders. The second one looked for names written without a title such as "Mr.". A few names can still remain in the download, as they do in PHMSA's own files. The public site leaves the narratives out. [data/README.md](data/README.md) says what was removed.
- **Visitors are not tracked.** The planner page has no sign-up, ads or analytics. A question goes to Anthropic's API to be answered, so don't type personal information into it. The site keeps the answer for an hour at most, and counts questions by a scrambled form of the visitor's internet address, with a key that changes each day.
- **The code is watched.** GitHub scans the repository for leaked keys and flawed libraries, and a [weekly check](.github/workflows/audit.yml) compares every pinned Python library with the public lists of known flaws. On 31 December 2026 one was open: Pillow 13.0.0 has a flaw with no fix yet, in a function (`ImageMath`) that this project doesn't use.

**Standards it uses:**

| For | Standard |
|---|---|
| The graph and its vocabulary | W3C RDF, RDFS, OWL 2, SKOS and XML Schema datatypes; Dublin Core terms; schema.org |
| Checking the data | W3C SHACL, with SHACL rules |
| Asking questions | W3C SPARQL for RDF; Cypher for Neo4j |
| Where each fact came from | W3C PROV-O |
| Tools for AI agents | Model Context Protocol (MCP) |
| Marking AI-written answers | schema.org's `digitalSourceType`, with the press industry's (IPTC) term for text made by a trained model |
| Checking downloads | SHA-256 checksums |

**Laws people ask about.** This is the author's reading, not legal advice, and no lawyer or auditor has reviewed the project.

- **HIPAA (US health privacy) doesn't apply.** It covers health care providers, health plans, clearinghouses and the companies that handle patient data for them. This project is none of these and holds no patient records.
- **EU AI Act.** This is a free, open-source student project, and it isn't clear that the Act reaches it. The part most likely to matter is Article 50: tell people when they are dealing with AI, and mark AI-written text so that software can detect it. The planner page is built to do both. The Act's high-risk rules cover AI used as a safety component of critical infrastructure, such as a gas supply. This project isn't one and must not be used as one.
- **Not claimed:** the project has no security certification (such as ISO 27001 or SOC 2), no outside audit and no formal accessibility review.

## Run it

You need Python 3.12, Docker, and the data snapshot unzipped into `data/raw/` (see [data/README.md](data/README.md)).

```bash
cp .env.example .env                         # then set NEO4J_PASSWORD
make setup                                   # virtual environment and dependencies, installed from requirements.lock
make neo4j-mcp                               # optional: the official Neo4j MCP server, in its own environment
make up                                      # Neo4j in Docker, with Graph Data Science (downloaded when the container is created)
make build                                   # every operator: build, validate with SHACL, load Neo4j (about 5 minutes)
make verify                                  # check the answers against the raw files without the pipeline's code (and Neo4j's counts)
make app                                     # the planner app at http://127.0.0.1:8501
.venv/bin/phmsa-kg backtest                  # test 1: choose the weights and score the test window (--report also rewrites the committed report)
.venv/bin/phmsa-kg rank --state TX --system hl --save   # rank the units; --save keeps every ranking in Neo4j
.venv/bin/phmsa-kg brief --state TX --system hl         # the agent's brief; needs ANTHROPIC_API_KEY
.venv/bin/phmsa-kg investigate "Which causes lead in TX?"  # the agent answers any question; needs ANTHROPIC_API_KEY
make ask CQ=cq1                              # corrosion-control rules and their cross-references
make ask CQ="cq2 --incident hl/20100181"     # is the 2010 Marshall spill significant, and why?
make ask CQ=cq3                              # rules most cited after corrosion incidents (SPARQL)
make ask CQ="cq3 --store neo4j"              # the same question in Neo4j (Cypher)
make ask CQ="cq4 --system gt"                # incident rates by installation decade (hl for hazardous liquid)
make ask CQ="cq4 --system gt --by material"  # the same, by material
make ask CQ="cq4 --system gt --by manufacturer"  # incident counts and shares by pipe manufacturer
.venv/bin/phmsa-kg communities --system hl --save       # companies with similar failure causes (gt for gas); --save keeps them in Neo4j
.venv/bin/phmsa-kg central-rules -k 10                  # the most central rule sections
.venv/bin/phmsa-kg lookalikes --penalized --seeds 10    # the look-alike check, over ten random starts
.venv/bin/phmsa-kg lookalikes --operator 11169          # the companies most like one company (--save keeps everyone's)
make ask CQ="cq1 --store graphdb"            # the same in GraphDB, once it is set up (see below)
make demo-db                                 # restore the database after the Neo4j tests clear it (build, backtest, rank, analytics)
make test                                    # tests; data and Neo4j tests skip when unavailable
make test-fast                               # the tests that need no data, Neo4j, GraphDB or API key (what CI runs)
make typecheck                               # mypy
make lock                                    # rewrite requirements.lock from a fresh environment
```

The evaluation, the servers and the maintenance commands:

```bash
.venv/bin/phmsa-kg eval test2                # test 2: the model's readings of the pilot narratives against PHMSA's coded causes
.venv/bin/phmsa-kg eval test3                # test 3: operator name lookups (and the manufacturer draft against its review)
.venv/bin/phmsa-kg eval test4                # test 4: the significance rule and the OWL class against PHMSA's flag
.venv/bin/phmsa-kg eval test5                # test 5: the model's readings of the sampled final orders against hand labels
.venv/bin/phmsa-kg eval qa                   # test 6: the 80 questions, answered by a setup and scored against gold answers
.venv/bin/python -m phmsa_kg.evaluation.fresh_run scores   # test 6 again: the scores on the 40 fresh questions (each setup ran once)
.venv/bin/phmsa-kg eval test7                # test 7: a judge scores each claim against the evidence it cites
.venv/bin/phmsa-kg mcp serve                 # the domain MCP server over stdio (what an MCP client starts)
.venv/bin/phmsa-kg mcp neo4j                 # the official Neo4j MCP server, read-only
.venv/bin/phmsa-kg mcp graphdb               # a proxy to GraphDB's /mcp, as the read-only user
.venv/bin/phmsa-kg costs [--write]           # what the model calls have cost, from the shared usage log
.venv/bin/phmsa-kg prune                     # delete the builds that nothing keeps
.venv/bin/phmsa-kg links accept --note "why" # accept the latest build's join rates as the new baselines
.venv/bin/phmsa-kg verify                    # (also `make verify`) check the latest build against the raw files
```

Tests 2, 5, 6 and 7 call the Claude API and need `ANTHROPIC_API_KEY`. Tests 2 and 5 also need the hand-made sheets in `benchmark/`, and test 3's manufacturer half needs the reviewed table.

**GraphDB (optional).** The rules graph can also be loaded into GraphDB, which needs a license key: save it as `secrets/graphdb.license` (gitignored), set `GRAPHDB_ADMIN_PASSWORD` and `GRAPHDB_READER_PASSWORD` in `.env`, and run `make up` (it starts GraphDB only when the key exists). Each `make build` then turns security on, creates the repository and the read-only user `phmsa-reader` if they are missing, loads each graph flagged for GraphDB and checks its statement count. Without the key the build prints `GraphDB skipped: no license key at secrets/graphdb.license` and rdflib answers every SPARQL question. The GraphDB loader has not run against a live GraphDB yet, and whether `GET /mcp` answers is not yet recorded.

The one test that calls the Anthropic API (it spends under $0.10 of the LLM budget) is left out of `make test` and CI. Run it on purpose with `.venv/bin/pytest -m llm`.

`rank` reads the weights the backtest saved, so run `backtest` after each build. The agent reads the saved rankings from Neo4j, so run `rank --save` before `brief`. `make setup` installs the `anthropic` package from the lock file; without the lock, use `pip install -e '.[agents]'`. `make slice` builds the smaller first slice instead, with four hazardous liquid operators (Enbridge, Enterprise Crude, Buckeye and Mid-Valley).

Each build is written to `data/build/<build-id>/`: the facts as Turtle and JSON, the SHACL report and the counts. The backtest adds its weights to the same folder, and a brief is saved there with its evidence ledger. Running the tests clears the local Neo4j database. To restore it, run `make demo-db`, which runs `make build`, `phmsa-kg backtest`, `phmsa-kg rank --state TX --system hl --save`, `phmsa-kg communities --save` for each system and `phmsa-kg lookalikes --save` and `phmsa-kg prune` in turn. `prune` deletes every build in `data/build` except the latest, those listed in `data/build/keep.txt` and those the question set names. The agent's community and look-alike tools read what those last commands save. The Compose project is named `graph_course`, so `make up` manages the same container and volume from any checkout or worktree. The Graph Data Science plugin is downloaded when the container is created, so `make up` after `make down` needs internet access.

## Repository layout

```text
src/phmsa_kg/              ingest, CFR parsing, facts, SHACL gate, Neo4j loader, build, questions, CLI
  analytics/               unit features, risk score, backtest, incident rates, graph analytics
  agents/                  evidence ledger, the single agent, the supervisor and specialists, prompts
  mcp_server/              the domain MCP server: 22 tools, guards, saved investigations
  llm/                     the one path to the API: prices, spend guard, traces, batches, cost report
  evaluation/              the tests: names, significance, narratives, orders, questions, judge
  app/                     the planner app (Streamlit)
deploy/                    a hosted copy of the planner app in one container, and how to put it on Azure
ontology/                  OWL ontology, SHACL shapes (including the significance rule), Neo4j mapping
queries/                   SPARQL and Cypher for the competency questions; browser/ has Neo4j Browser queries
benchmark/                 the 80 questions and the 40 fresh ones with gold answers, the narrative pilot sample, final-order labels
tests/                     unit tests, plus data and Neo4j tests that skip when unavailable
  fixtures/data/           two operators' rows of every source (Enbridge and Equitrans Midstream), so CI builds and verifies
docs/
  business-overview.md     the problem and the proposed solution in plain English
  architecture/            architecture document and its figures
  design/                  the approved design spec and the build plans
  data/                    data profile: sources, joins and findings
  evaluation/              test reports
data/
  README.md                every source, how to download the snapshot, what was removed
  SHA256SUMS               checksum of every snapshot file
ROADMAP.md                 milestones and progress
LICENSE                    Apache License 2.0
```

The full layout the project grows into is in the [architecture document](docs/architecture/architecture.md#repository-layout).

## Data and license

The data is open government data from PHMSA and the Office of the Federal Register (eCFR); the snapshot is published as a [GitHub release](https://github.com/hemanthrayuduu/phmsa-knowledge-graph/releases), and [data/README.md](data/README.md) lists sources, dates and how to download it. Contact details of the people who filed reports were removed before publishing ([Safety, privacy and standards](#safety-privacy-and-standards)). The data is not covered by this repository's license. Code and documentation are licensed under the [Apache License 2.0](LICENSE).

## Author

Hemanth Rayudu ([@hemanthrayuduu](https://github.com/hemanthrayuduu))
