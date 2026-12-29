# Deployment comparison: local and hosted

This page compares the deployment the project ships, a laptop running Docker, with what a hosted one would cost and allow. The local numbers were measured on the release build on 2026-12-07. The hosted numbers come from the vendors' public pages, checked on 2026-11-16. No hosted deployment was run: hosting is a non-goal of the project ([design spec](../design/design-spec.md)), and this is a written comparison only.

## Summary

- The local deployment runs on an 8 GB laptop, costs nothing but the model calls, and answers a domain tool call in 3 to 32 ms (medians). One tool, the incident-rate table, takes about 0.5 s. All the live runs together cost $6.71 in model calls.
- The graph (132,193 nodes and 182,957 relationships) fits the limits of AuraDB Free (200,000 nodes and 400,000 relationships). It would use about two thirds of the node limit.
- Moving to AuraDB Free is not a drop-in change. The project computes its analytics with the Graph Data Science plugin inside Neo4j, and AuraDB offers graph analytics as separate sessions instead.
- The rules graph has no free hosted home. GraphDB's hosted options are sold through cloud marketplaces and priced for companies.
- **Recommendation: keep the deployment local for Release 1.0.** A hosted one would add cost, a port of the analytics and a security review, and nothing in Release 1.0 needs it: the planner app, the MCP servers and the evaluation all run on one machine.

## The local deployment, as measured

All numbers are from the release build on one laptop with 8 GB of memory: build `all-20261201T000822Z`, snapshot `data-2026-11`, code commit `8d77138` (recorded in its `build.json`). The commits since then change no build code, so the current code builds the same graph, and `make verify` passes on it. An earlier measurement, on build `all-20261116T085859Z`, found a 76 s build, a 1,364 MB peak and tool medians of 3 to 15 ms.

| Measure | Value | Where it comes from |
|---|---|---|
| Build time (`make build`, every operator) | 84 s | `build-report.md` of that build |
| Peak memory of the build | 1,130 MB | the same report |
| Disk per build | 326 MB | `du` on `data/build/<build-id>/` |
| Python environment | 715 MB | `du` on `.venv` |
| Official Neo4j MCP server environment | 22 MB | `du` on `.venv-neo4j-mcp` |
| Neo4j heap and page cache | 1.5 GB and 0.5 GB | `docker-compose.yml` |
| GraphDB heap (it has a license key since 2026-11-30) | 1.5 GB | `docker-compose.yml` |
| Neo4j container memory in use, idle | 2.6 GiB of the 3.8 GiB Docker gives it | `docker stats` |
| Both stores at once | no: Neo4j (about 2.5 GB) and GraphDB (about 2 GB) don't fit in Docker's 3.8 GiB together, so one runs at a time, and the rule tools fall back to rdflib when GraphDB is down | `docker stats` |
| Graph size loaded in Neo4j | 132,193 nodes, 182,957 relationships, including the 40 investigations the agents saved | a read-only count |
| RDF triples in the build | 1,157,819 | `build-report.md` |

Builds are about 326 MB each, so `phmsa-kg prune` keeps the latest and the pinned ones, and `make demo-db` ends with it.

### Setup steps

From the [README](../../README.md#run-it):

1. Install Python 3.12 and Docker, and download the data snapshot.
2. `cp .env.example .env` and set `NEO4J_PASSWORD`.
3. `make setup` (the virtual environment from the lock file) and `make neo4j-mcp` (the official Neo4j MCP server, optional).
4. `make up` starts Neo4j, which downloads the Graph Data Science and APOC plugins when the container is first created. GraphDB starts too when a license key is in `secrets/graphdb.license`.
5. `make build` builds, validates and loads the graph. `make demo-db` also runs the backtest and saves the analytics.
6. `make app` serves the planner app on `127.0.0.1:8501`. `phmsa-kg mcp serve` starts the domain MCP server over stdio.

Every service binds to `127.0.0.1`, and the MCP servers speak stdio and open no port.

### Query and tool latency

The test called the domain tools' query layer (`GraphTools`) directly, read-only, against the loaded graph. Each call ran once to warm up, then seven times. The table gives the median and the slowest. It was taken when no test or build was running, and the graph's build marker was the release build. Other applications held about 5 GB of swap at the time, so the slowest calls in particular are on the high side.

| Tool, with arguments | Median | Slowest |
|---|---|---|
| `rank_operators` (a state and system, 10) | 5 ms | 6 ms |
| `cypher` (one count) | 5 ms | 10 ms |
| `operator_communities` (one system) | 5 ms | 9 ms |
| `section_text` (one rule section) | 3 ms | 7 ms |
| `similar_operators` (one operator, 5) | 3 ms | 10 ms |
| `enforcement_history` (one operator) | 7 ms | 26 ms |
| `explain_score` (one unit) | 8 ms | 9 ms |
| `operator_community` (one operator) | 8 ms | 49 ms |
| `operator_profile` (one unit) | 11 ms | 27 ms |
| `cited_sections` (one cause, one system) | 14 ms | 29 ms |
| `find_operator` (a company name) | 21 ms | 42 ms |
| `incident_counts` (by manufacturer) | 32 ms | 54 ms |
| `incident_rates` (by decade, gas) | 485 ms | 636 ms |

What the table leaves out:

- The MCP stdio round trip, and the model's own time. A model call takes seconds and dwarfs every number here.
- The tools that read the rules graph (`sections_for_topic`, `follow_references`, `check_significance`, `sparql`) and the vector search (`search_narratives`). They need the rules store and the local embedding model, which this run did not load.

The one slow tool aggregates over all of the pipe mileage by decade. Every other tool is a lookup. The tool-level timeout is 10 seconds.

### LLM spend

Every live run used Claude Haiku 5.5, logged by purpose in [costs.md](costs.md) (`phmsa-kg costs --write`). Up to the release, all of them together cost $6.71 over 8,108 model calls, under a spend guard that stops the project at $25.

| What | Cost |
|---|---|
| One inspection brief | about $0.02 (20 briefs for test 7 cost $0.43) |
| One test 6 run of 80 questions, per agent setup | about $0.35 |
| The narrative pilot (test 2, 200 narratives) | $0.03 |
| Reading 30 final orders (test 5) | $0.05 |
| Judging every claim in 20 briefs (test 7) | about $0.10 a pass |

These costs are the same wherever the app runs.

## The hosted side

Prices are in US dollars unless marked, and were read on 2026-11-16 from the pages named. Where a page gave no figure, the cell says so.

| Part | Option | Price | Limits that matter here | Source |
|---|---|---|---|---|
| Incident graph | AuraDB Free | $0 | 200,000 nodes, 400,000 relationships, 1 GB storage, one database; no backups; vector index optimization is not included | [Neo4j Aura quotas and limits](https://neo4j.com/docs/aura/quotas-and-limits/), [Neo4j pricing](https://neo4j.com/pricing/) |
| Incident graph | AuraDB Professional, smallest instance | from $0.09 per GB per hour, 1 GB minimum (about $65 a month) | 1 GB memory, 1 vCPU, 2 GB storage at the smallest size | [Neo4j pricing](https://neo4j.com/pricing/), [quotas and limits](https://neo4j.com/docs/aura/quotas-and-limits/) |
| Analytics | Aura Graph Analytics sessions | included on every tier; Free allows 1 session of up to 2 GB and 4 hours | the project's Louvain, FastRP and PageRank would run in sessions, not in the database | [Neo4j Aura quotas and limits](https://neo4j.com/docs/aura/quotas-and-limits/) |
| Rules graph | GraphDB Free | $0, needs a license key | local only: the documentation describes cloud deployment on AWS and Azure for paid editions, with no hosted free tier | [GraphDB 11.5 documentation](https://graphdb.ontotext.com/documentation/11.5/) |
| Rules graph | GraphDB as a managed service | AWS Marketplace lists a non-production managed service at $3,990 a month; the Azure listing for a 12-core cluster gives no public price | far larger than 3,687 paragraphs need | [AWS Marketplace listing](https://aws.amazon.com/marketplace/pp/prodview-es5xupioynhd4), [Azure Marketplace listing](https://azuremarketplace.microsoft.com/en-us/marketplace/apps/ontotextad1692361256062.graphdb_enterprise_12_core_cluster) |
| App and MCP server | a small shared-CPU virtual machine, for example Hetzner Cloud | from EUR 5.49 a month before VAT for the cheapest regular shared plan; the page lists no price per memory size | 4 GB of memory is too small for a build (1.4 GB peak) beside Neo4j (2 GB of heap and cache) and the app; plan for 8 GB, whose price was not read | [Hetzner Cloud](https://www.hetzner.com/cloud/) |
| Model | Claude Haiku 5.5 | $0.10 in and $0.50 out per million tokens up to 100,000 prompt tokens; $0.50 and $2.50 above; batch half price; cache reads $0.01 per million | the project's tool results are capped at 20,000 bytes to stay under the long-prompt price | [Claude API pricing](https://platform.claude.com/docs/en/about-claude/pricing) |

A note on sources: Neo4j's pricing page does not state node limits, and an older Neo4j FAQ page still shows 50,000 nodes and 175,000 relationships for the free tier. The quotas page, which is the current documentation, says 200,000 and 400,000. Check it again before relying on the number.

### Comparison

| | Local (as built) | Hosted (Aura plus a virtual machine) |
|---|---|---|
| Money, besides the model | none | $0 on Free for the graph, plus a virtual machine, or about $65 a month or more on Professional |
| Graph size | no limit but the disk | Free fits today (132,193 of 200,000 nodes, 182,957 of 400,000 relationships); Free has one database, so a rebuild replaces the graph and two builds can't sit side by side |
| Graph Data Science | the plugin, in the database | sessions, which means rewriting `analytics/graph.py` and its saved results |
| Vector search | local embedding model and a vector index | the same model on the virtual machine; Free has no vector index optimization |
| Rules graph | GraphDB Free beside the app, or rdflib without a key | no free hosted option; rdflib on the virtual machine works |
| MCP access | stdio, so no port | the stdio servers run on the same machine as a client, so a remote client needs a gateway the project does not have |
| Security | everything binds to `127.0.0.1`; Neo4j has one admin user and no roles | public endpoints, a password in each client, and roles the project never wrote |
| Privacy | no data leaves the machine except prompts to the Claude API | the graph and narratives sit with a third party |
| Operations | `make up`, `make demo-db`, `prune` by hand | the vendor handles backups and upgrades; the build still runs wherever the data is |

### Findings

1. **The size fits the free tier, with room to spare on nodes.** 132,193 nodes is 66% of 200,000, and 182,957 relationships is 46% of 400,000. Adding more CFR parts, as the roadmap lists, would use that room.
2. **The analytics are the obstacle, not the size.** The project's communities, look-alikes and rule centrality call the Graph Data Science procedures in the database. A hosted version needs them rewritten for Aura Graph Analytics sessions, and the Free session limits (2 GB, 4 hours) have not been tested against these graphs.
3. **Not checked here:** whether AuraDB supports APOC's schema procedures that the official Neo4j MCP server's `get-schema` uses, and what a rebuild would cost to upload. Neither was in the pages read.
4. **The rules graph stays local.** It holds 3,687 paragraphs and 1,163 section versions, and `rdflib` serves it from 40 MB in memory. Paying for managed GraphDB would add thousands of dollars a year to hold a small graph.
5. **The main running cost is the same in both worlds.** The model calls cost the same wherever the app runs.

### Recommendation

Keep the deployment local, and keep hosting a non-goal for Release 1.0. A user who wants a shared copy can use a single virtual machine with 8 GB of memory and Docker Compose: the same `make` commands work there, and it needs no port of the analytics. AuraDB Free is a possible later step for the incident graph, once the analytics are rewritten and tested against its session limits.
