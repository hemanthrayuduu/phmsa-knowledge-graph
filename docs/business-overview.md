# PHMSA Knowledge Graph: Business Overview

*Hemanth Rayudu · Updated 2026-10-13*

This document explains the project in plain language: the problem, who has it, what the project builds, and how we will know it works. It skips the technical detail, which lives in the [architecture document](architecture/architecture.md). All numbers were checked on 2026-10-08 against the data snapshot described in [data/README.md](../data/README.md).

## The short version

The United States has more than 2.7 million miles of oil and gas pipelines, run by nearly 3,000 companies (GAO's 2018 count). The federal safety regulator, PHMSA, cannot inspect all of them all the time. It has to choose where to look first.

The facts needed to make that choice already exist, but they are spread across separate records that do not connect: incident reports, enforcement cases, company annual reports, and the safety rules themselves. This project connects them into one **knowledge graph** and puts AI assistants on top. An inspection planner asks a question in plain English. The system answers with a ranked list of where to inspect, the reasons for each pick, and the rules to check, and every claim links back to the record it came from.

To prove it works, the ranking is built only from data up to 2021, then checked against what actually happened in 2022–2026.

## Who has the problem

PHMSA (the Pipeline and Hazardous Materials Safety Administration) writes the safety rules for gas and hazardous-liquid pipelines. It also inspects the companies that run them, called **operators**. Its inspectors work out of five regional offices, and state agencies share the work.

The main user of this project is an **inspection planner**: the person who decides which operators and which kinds of pipe get inspected first, and what inspectors should focus on when they arrive.

## How inspection targets are chosen today

According to GAO's 2018 report, PHMSA uses a tool called the Risk Ranking Index Model (RRIM) as one input to its yearly plan. RRIM puts each pipeline system into a high, medium or low risk tier. It looks at factors such as the pipe material and the time since the last inspection. The tier sets how often a system should be inspected: at least every 3 years for high risk, every 5 for medium and every 7 for low.

In 2017, the Government Accountability Office (GAO) recommended that PHMSA document how RRIM works and regularly test how well it performs. That points to the question this project tests directly: does a risk ranking actually predict where problems happen next?

This project does not replace RRIM. It asks whether connecting all the public records can give planners a clearer, better-explained picture, and it measures the result against real outcomes.

## Why choosing is hard: the facts are scattered

Four public sources hold what a planner needs. Each is useful alone, but the answers are in the connections between them.

| Source | What it holds | Size |
|---|---|---|
| **Incident reports** | What failed, where, when, the cause PHMSA coded, and a written account from the operator | 8,062 reports since 2010 (6,009 on hazardous-liquid lines, 2,053 on gas transmission and gathering lines) |
| **Enforcement cases** | Which rules PHMSA says an operator broke, and the outcome: a warning, an order to fix or a fine | 5,089 cases since 2002; 4,859 cite specific rules (17,852 citations); about $102 million in fines assessed |
| **Annual reports** | How many miles each operator runs, what the pipe is made of, and when it was installed | 24,286 reports from 2010 to 2025, with miles by state and decade installed, and by material |
| **The rules** (49 CFR Parts 191, 192 and 195) | Federal safety rules for gas pipelines (Part 192) and hazardous-liquid pipelines (Part 195), and the gas reporting rules (Part 191) | 259 sections in Part 192, 146 in Part 195 and 14 in Part 191, with each section's changes since 2017 |

The incidents in these reports caused 50 deaths, 182 injuries and about $6.6 billion in reported costs since 2010.

Here is why the pieces are hard to connect today:

- **Records do not point to each other.** Only 453 of the 5,089 enforcement cases name a specific incident report. Everything else has to be matched by hand, using operator IDs, dates and causes.
- **The same company goes by many names.** In the hazardous-liquid reports, U.S. Steel is written at least 11 different ways, from "US STEEL" and "USS" to "US STEELE" and "UNITED STATES STEEL CORPORATION". Any count by manufacturer is wrong until those names are merged, and only about one incident in six names a manufacturer at all.
- **The best details are in free text.** Each incident has a coded cause, but the written account (usually a paragraph or two) often holds facts that no field captures, like the order of events or what made things worse.
- **Raw counts mislead.** An operator running 10,000 miles of pipe will have more incidents than one running 100 miles. A fair comparison needs the mileage from the annual reports.
- **The rules point to other rules.** A corrosion rule in Part 195 refers to other sections and to defined terms. Knowing which rules apply to a problem means following those references.
- **The rules change.** More than half of all enforcement citations were made against wording that has since been amended, so "what did the rule say at the time?" needs each rule's history.
- **A citation is not a verdict.** The rules listed in a case are what PHMSA alleged when it opened the case. Which ones held up is written only in the final order.

A question that sounds simple, such as *"Which operators have corrosion problems on older steel pipe, and which corrosion rules have they been cited under before?"*, needs all four sources joined together. Today that is slow manual work.

## What the project builds

### 1. A knowledge graph that connects everything

A knowledge graph stores facts as a network. Each thing (an operator, an incident, a pipe manufacturer, a rule section) is a point. Each relationship ("operates", "was caused by", "was cited under", "refers to") is a line between two points. Once the data is stored this way, a question like the one above becomes one query that follows the lines.

The project uses two kinds of graph, because each is good at a different job:

| | The rules graph | The incident network |
|---|---|---|
| **Holds** | The 49 CFR rules, their cross-references, defined terms and dated versions, plus a formal description of pipeline concepts (an *ontology*) | Operators, incidents, causes, manufacturers, pipe mileage, enforcement cases and the violations they allege |
| **Good at** | Precise meaning and rule checking. For example, it can decide on its own whether an incident counts as "significant" under PHMSA's definition, and show why. | Finding patterns, such as groups of operators with similar failure histories, or operators that look like ones that later received large fines |
| **Think of it as** | A precise reference book that can check its own rules | A detective's pin board, with string between the clues |
| **Technology** | RDF and OWL (built in Protégé), SPARQL, SHACL, GraphDB | Neo4j, Cypher, Graph Data Science |

Both graphs use the same ID for the same thing, so an operator or a rule section is the same item on both sides.

This split also answers the project's central question: when does a problem need a formal ontology, and when does it need a property graph? In this project, the rules are an ontology problem and the risk patterns are a network problem.

### 2. AI that helps build the graph

The core of the graph is built straight from the records, with no AI involved. AI models then add what only free text holds. They read PHMSA's final orders to record which alleged violations were upheld. They can also read the operators' written incident accounts and pull out facts the coded fields miss; a trial on 200 accounts decides whether that is worth doing for all of them. Their output is checked against the graph's rules, and facts that fail go back to be fixed. Duplicate names, like the many ways of writing U.S. Steel, are merged with a reviewed lookup table. Every fact keeps a record of where it came from, so anyone can trace it back to the original report.

### 3. AI assistants that answer questions and write inspection briefs

The planner types a question in plain English. A lead assistant breaks it into steps and gives each step to a specialist:

- a **data analyst** that queries the incident network and runs the pattern-finding,
- a **rules expert** that looks up regulations and follows their cross-references,
- a **compliance checker** that tests facts against the rules,
- a **report writer** that puts the answer together.

The result is a short **inspection brief**: a ranked list, the reasons behind each pick, and the rule sections to check. Every claim links to the records it came from.

A single assistant with the same tools and the same citation checks is built first. The team of specialists is built on top of it, and the tests show what the team adds.

The graphs are also available through MCP (Model Context Protocol), an open standard for plugging data tools into AI apps. Other AI tools, such as Claude Desktop, can then use the graphs too, not only this project's assistants.

## An example

A planner in PHMSA's Southwest region is setting next quarter's schedule. They ask:

> "Rank the top 10 liquid pipeline operators in Texas for inspection next quarter, with reasons and the rules to check."

Texas is a good test case: about a third of all the incidents in the data (2,782 of 8,062) happened on land in Texas.

Behind the scenes, the system:

1. counts each operator's incidents per 1,000 miles of pipe, instead of using raw totals;
2. looks at each operator's causes, pipe materials and pipe age;
3. finds operators whose history looks like that of companies that later received large fines;
4. looks up the rules most often cited for those causes;
5. writes the brief, linking to every incident report and enforcement case it used.

The planner reads the brief and makes the call. The system recommends and explains. People decide.

## How we will know it works

Each goal has a test with a known right answer.

| Question | How it is tested | Target |
|---|---|---|
| **Does the ranking predict real problems?** | Build the ranking from 2010–2021 data only. Then check it against what actually happened in 2022–2026, when there were 1,909 incidents and 841 enforcement cases. For example: of its top 10 picks, how many really had a significant incident or an enforcement case? | Beat two simple methods: ranking by raw incident count, and ranking by miles of pipe |
| **Does the AI read the reports correctly?** | Compare the causes it pulls from the written accounts with the causes PHMSA already coded | A score of at least 0.80 on F1, a 0-to-1 measure that balances wrong answers against missed ones |
| **Does it merge duplicate names correctly?** | Operator IDs give the right answer for company names. For manufacturers, a sample of the reviewed lookup table is checked by hand. | Report how many merges were correct and how many true duplicates were found |
| **Does the rule checker agree with PHMSA?** | Compare its "significant incident" decisions with PHMSA's own label | 100%: it already matches PHMSA on all 8,062 incidents, so this test guards against mistakes creeping in |
| **Does it read final orders correctly?** | Compare the outcome it pulls from each final order (upheld or withdrawn) with outcomes labeled by hand | Report the F1 score |
| **Is it better than a plain AI chatbot?** | About 80 test questions with known answers, run through the graph-based assistant and through a plain document-search assistant | Compare accuracy, cost and speed |

## What this project is not

- **Not a replacement for PHMSA's model or its inspectors.** It is a decision-support tool. It recommends and explains, and people decide.
- **Public data only.** PHMSA's own planning also uses inspection records that are not public, so this project cannot be compared directly with PHMSA's internal results.
- **No pipeline map.** The detailed national pipeline map is restricted. "Which kinds of pipe" therefore means pipe by material or by decade installed, using the miles in the annual reports, plus incident counts by manufacturer. It never means specific stretches of pipe on a map.
- **Transmission, gathering and hazardous-liquid lines only, for now.** Local gas distribution, meaning the smaller pipes under streets that serve homes, has its own reports and is mostly overseen by states. It is left out of the first version.

## Why it matters

- **Inspection time goes where the risk is.** There are far more pipelines than inspectors, so better targeting counts.
- **Every recommendation can be explained.** A regulator's decisions have to be defensible, so the reasons matter as much as the ranking.
- **Patterns across companies become visible.** A problem with one manufacturer's pipe or one kind of equipment can show up at many operators. Reading one report at a time, it is easy to miss.
- **Hard questions get one-step answers.** Questions that today mean joining several datasets by hand become a single request.

## Where things stand

- **Domain chosen with evidence.** Seven candidate domains were compared on data availability before this one was picked.
- **Data checked and published.** All four sources are downloaded, profiled and linked (see the [data profile](data/data-profile.md)). A cleaned snapshot, with the contact details of the people who filed reports removed, is published as a release.
- **Problem framed.** The business question, the test questions and the success measures above are agreed.
- **Architecture revised from the data.** The [architecture](architecture/architecture.md) is at version 0.2.
- **Next steps.** Settle the detailed design, then build a first version that answers a few of the questions end to end.

## Words used in this document

- **Operator**: a company that runs a pipeline.
- **Incident**: a release or failure that an operator must report to PHMSA. For liquid lines PHMSA calls it an *accident*.
- **Significant incident**: PHMSA's label for an incident that meets any of these:
  - someone died or was admitted to hospital;
  - it cost $50,000 or more in 1984 dollars;
  - it released at least 5 barrels of highly volatile liquid, or 50 barrels of another liquid;
  - a liquid release caused an unintended fire or explosion.
- **Enforcement case**: a formal PHMSA action against an operator. It can be a warning letter, a notice of a probable violation (often with a proposed fine), or an order to fix a problem.
- **Alleged violation**: a rule PHMSA says an operator broke, listed when a case is opened. It stays an allegation until a final order decides it.
- **49 CFR**: Title 49 of the Code of Federal Regulations, which holds U.S. federal transportation rules. Part 192 covers gas pipelines, Part 195 covers hazardous-liquid pipelines, and Part 191 covers gas pipeline reporting.
- **Knowledge graph**: data stored as a network of things and the relationships between them.
- **Ontology**: a formal, shared description of a field's concepts and how they relate. It is precise enough for a computer to reason with.
- **Property graph**: a type of graph database built for fast pattern-finding and network analysis. This project uses Neo4j.
- **GraphRAG**: a way for AI to look up facts in a knowledge graph before answering, instead of relying only on what the model remembers or on text search.
- **Agent**: an AI assistant that can plan steps and use tools, such as running a database query.
- **MCP (Model Context Protocol)**: an open standard for connecting data sources and tools to AI applications.

## Sources

- GAO-18-461, *Interstate Pipeline Inspections: Additional Planning Could Help DOT Determine Appropriate Level of State Participation* (May 2018). Source for the 2.7 million miles, the nearly 3,000 companies, the RRIM risk tiers and the 3/5/7-year intervals: <https://www.gao.gov/products/gao-18-461>
- GAO-17-639, *Pipeline Safety: Additional Actions Could Improve Federal Use of Data on Pipeline Materials and Corrosion* (August 2017). Source of the recommendation to document RRIM and test how well it works, as summarized in GAO-18-461: <https://www.gao.gov/products/gao-17-639>
- PHMSA flagged incident files (data as of 2026-08-31), the incident source and PHMSA's definition of a significant incident: <https://www.phmsa.dot.gov/data-and-statistics/pipeline/pipeline-incident-flagged-files>
- PHMSA enforcement data (as of 2026-10-02): <https://primis.phmsa.dot.gov/enforcement-data/>
- PHMSA annual report data: <https://www.phmsa.dot.gov/data-and-statistics/pipeline/distribution-transmission-gathering-lng-and-liquid-annual-data>
- 49 CFR Parts 191, 192 and 195 on eCFR (edition of 2026-10-01): <https://www.ecfr.gov/current/title-49/part-191>, <https://www.ecfr.gov/current/title-49/part-192> and <https://www.ecfr.gov/current/title-49/part-195>

Costs are the totals operators reported, in the dollars of each year, not adjusted for inflation. The 2026 figures cover only part of the year.
