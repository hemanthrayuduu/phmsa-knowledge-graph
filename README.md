# PHMSA Knowledge Graph

A knowledge graph of U.S. pipeline safety, built from public data published by the Pipeline and Hazardous Materials Safety Administration (PHMSA): pipeline incidents, the miles of pipe each company operates, enforcement cases, and the federal safety rules those cases cite (49 CFR Parts 192 and 195).

The goal is a tool that helps a safety regulator decide where to inspect next, where every answer traces back to the source records and to the exact rule paragraphs involved.

> **Status: first slice working.** Four operators' incidents, enforcement cases, pipe mileage and the rules they were cited under are loaded under the ontology and its SHACL checks, and answer the first three competency questions (see [Try the slice](#try-the-slice)). The design is in [docs/design](docs/design/design-spec.md), and the rest is on the [roadmap](ROADMAP.md).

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
| Cited rule to a section of today's 49 CFR | citation text | 98.8% of 17,852 citations |
| Cited rule (Parts 192 and 195) to an exact paragraph | citation text | 86.9% |

The [data profile](docs/data/data-profile.md) covers each source and the findings that shape the design, from repeated incident numbers to rule changes inside the test window.

## Planned architecture

- **Rules graph (RDF and OWL in GraphDB):** 49 CFR sections, paragraphs, cross-references, defined terms and dated versions, validated with SHACL.
- **Incident network (Neo4j):** companies, incidents, pipe mileage, enforcement cases and alleged violations, with graph data science for patterns and similarity.
- **One ontology** shared by both stores through common identifiers (IRIs).
- **GraphRAG, MCP tools and agents** that answer questions and draft inspection briefs, citing the records behind every claim.
- **An evaluation harness** with seven tests, including a backtest that ranks companies using data up to 2021 and scores the ranking against what happened in 2022–2026.

Details: the [architecture](docs/architecture/architecture.md) and a plain-English [business overview](docs/business-overview.md).

## Try the slice

The first slice covers four hazardous liquid operators: Enbridge, Enterprise Crude, Buckeye and Mid-Valley. It needs Python 3.12, Docker, and the data snapshot unzipped into `data/raw/` (see [data/README.md](data/README.md)).

```bash
cp .env.example .env                         # then set NEO4J_PASSWORD
make setup                                   # virtual environment and dependencies
make up                                      # Neo4j in Docker
make slice                                   # build, validate with SHACL, load Neo4j
make ask CQ=cq1                              # corrosion-control rules and their cross-references
make ask CQ="cq2 --incident hl/20100181"     # is the 2010 Marshall spill significant, and why?
make ask CQ=cq3                              # rules most cited after corrosion incidents (SPARQL)
make ask CQ="cq3 --store neo4j"              # the same question in Neo4j (Cypher)
make test                                    # tests; data and Neo4j tests skip when unavailable
```

Each build is written to `data/build/<build-id>/`: the facts as Turtle, the SHACL report and the counts. Running the tests clears the local Neo4j database, so run `make slice` again afterwards.

## Repository layout

```text
src/phmsa_kg/              ingest, CFR parsing, facts, SHACL gate, Neo4j loader, build, questions, CLI
ontology/                  OWL ontology, SHACL shapes (including the significance rule), Neo4j mapping
queries/                   SPARQL and Cypher for the competency questions
tests/                     unit tests, plus data and Neo4j tests that skip when unavailable
docs/
  business-overview.md     the problem and the proposed solution in plain English
  architecture/            architecture document and its figures
  design/                  the approved design spec and the build plans
  data/                    data profile: sources, joins and findings
data/
  README.md                every source, how to download the snapshot, what was removed
  SHA256SUMS               checksum of every snapshot file
ROADMAP.md                 milestones and progress
LICENSE                    Apache License 2.0
```

The full layout the project grows into is in the [architecture document](docs/architecture/architecture.md#repository-layout).

## Data and license

The data is open government data from PHMSA and the Office of the Federal Register (eCFR); the snapshot is published as a [GitHub release](https://github.com/hemanthrayuduu/phmsa-knowledge-graph/releases), and [data/README.md](data/README.md) lists sources, dates and how to download it. Contact details of the people who filed reports were removed before publishing. The data is not covered by this repository's license. Code and documentation are licensed under the [Apache License 2.0](LICENSE).

## Author

Hemanth Rayudu ([@hemanthrayuduu](https://github.com/hemanthrayuduu))
