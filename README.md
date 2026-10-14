# PHMSA Knowledge Graph

A knowledge graph of U.S. pipeline safety, built from public data published by the Pipeline and Hazardous Materials Safety Administration (PHMSA): pipeline incidents, the miles of pipe each company operates, enforcement cases, and the federal safety rules those cases cite (49 CFR Parts 192 and 195).

The goal is a tool that helps a safety regulator decide where to inspect next, where every answer traces back to the source records and to the exact rule paragraphs involved.

> **Status: design phase.** The four data sources have been profiled and linked (see [How the data connects](#how-the-data-connects)). The ontology, the two graph stores and the agents come next; see the [roadmap](ROADMAP.md).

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

## Repository layout

```text
docs/
  business-overview.md     the problem and the proposed solution in plain English
  architecture/            architecture document and its figures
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
