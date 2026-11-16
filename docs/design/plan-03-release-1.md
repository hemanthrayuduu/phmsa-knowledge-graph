# Plan 3: Release 1.0

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Take the project from plan 2d to Release 1.0, as the spec defines it ([section 10](design-spec.md#10-build-order-and-milestones)):
- the architecture at v0.3
- the domain MCP server, with the Neo4j and GraphDB servers read-only, and Claude Desktop able to query both stores (G6)
- the single agent on the MCP tools, the supervisor with four specialists, and saved investigations
- the Streamlit planner app
- the optional LLM layer: the narrative pilot and the final-order outcomes
- all seven tests reported in `docs/evaluation/`
- hardening: failure handling, a spend guard in code, traces and cost reports
- the published snapshot and results, release notes, and a written comparison of the local deployment with a hosted one

Everything runs on the laptop. There is no hosted service.

**Architecture:** Every task extends the code on `open-items` (plans 2a–2d). Where a document already fixes a contract, the task points to it and states only what this codebase adds:
- the domain tools: the architecture's [MCP tools](../architecture/architecture.md#mcp-tools-domain-server) table
- the evidence item and the brief: [Evidence item format](../architecture/architecture.md#evidence-item-format) and [Brief format](../architecture/architecture.md#brief-format)
- the extraction outputs: [spec 5.3.1](design-spec.md#531-the-optional-llm-layer) (findings and outcomes with verbatim quotes, no penalties), which replaces the architecture's span-based format
- failure handling: [Failures and retries](../architecture/architecture.md#failures-and-retries)
- the trace fields: [spec 5.6](design-spec.md#56-cross-cutting)

Every task that calls a model is built and tested with a stand-in client first. The live runs are separate tasks (15–17) that wait for the API key.

**Tech Stack:** what `open-items` uses (Python 3.12, pandas, openpyxl, rdflib, pyshacl, Pydantic v2, the neo4j driver with GDS, PyYAML, defusedxml, pypdf, `anthropic` 2.3.0, pytest, ruff, mypy), plus:
- the MCP Python SDK (`mcp`, through `anthropic[mcp]`), for the domain server and the agents' client side
- Streamlit, for the planner app
- a local embedding runtime and model (Decision 1)
- the official Neo4j MCP server (`neo4j-mcp-server` on PyPI), in a virtual environment of its own
- GraphDB 11.5, once its license key arrives (Task 18)
- Claude Haiku 5.5 (`claude-haiku-5-5`) for every model call

**Spec:** [`design-spec.md`](design-spec.md), approved 2026-10-25: sections 2, 3, 5.3.1, 5.5, 5.6 and 6, and the "Second build" and "Release 1.0" milestones. The maintainer's decisions of 2026-11-14 are folded into Global Constraints.

**Branch:** `release-1`, cut from `open-items` at 615d02e in the worktree `.claude/worktrees/full-data`. `open-items` stays unchanged.

## Global Constraints

- **What Release 1.0 means** (the maintainer, 2026-11-14): the spec's definition and nothing more. It runs locally and reproducibly, all seven tests are reported, the hardening is done, the planner app works, the data and results are published, and a written comparison sets the local deployment beside a hosted one. Nothing is hosted.
- **The answer key:** `SIGNIFICANT` is an answer key only (D20). No rule, feature, prompt or agent reads it. After Task 7, neither store that an agent can query holds it.
- **IRIs:** the base and the existing patterns stay as they are (D19). New entities follow the architecture's [IRI table](../architecture/architecture.md#iri-scheme) where it has a row, and these patterns where it doesn't:
  - narrative chunk: `id/incident/hl/20100181/narrative/0` (the table's row)
  - rule chunk: `id/cfr/49/195.402/c/3/chunk/0` (a paragraph's chunk, or a section's when the section has no paragraphs)
  - narrative finding: `id/incident/hl/20100181/finding/narrative-v1/0` (the prompt version, then the order)
  - final order: `id/case/320155009/order`
  - investigation: `id/investigation/20261120T140311Z-a1b2` (the table's row)
  - one model run: `id/run/20261120T140311Z-a1b2`
  - named graphs: `graph/answer-key` (Task 7), `graph/extraction/narrative-v1` (Task 13), `graph/order-outcomes/…` (Task 12)
- **The build:** no LLM call and no web read (D35).
  - Model results reach a build only from the result cache, and only once their gate is passed: the read-all decision for narrative findings (D40), and Decision 4 for order outcomes.
  - The build never downloads the embedding model. `phmsa-kg embed fetch-model` does that once (Task 4), and a build without the model skips the embeddings and says so.
  - Nothing writes to `data/raw/` except `phmsa-kg snapshot install`.
- **Privacy** (spec 5.6, D45): no personal data in the graphs, the indexes, the repository, the traces or the cache.
  - Narratives are read only from a snapshot whose names are scrubbed (`data-2026-11` or later). A build on `data-2026-10` refuses to read them.
  - Traces hold hashes and sizes, never the text of a prompt, a tool argument or a result.
  - The count-only privacy check (Task 2) runs, and finds nothing new, before any text leaves the machine for the API (Tasks 15–17) and before anything is published (Task 19). Never print a name it finds.
- **Secrets:** `.env`, `secrets/` and Claude Desktop's config file (in the user's Library folder) are never committed. The MCP launchers read passwords from `.env`, so no client config holds one. API keys come from the environment or the `ant` login profile.
- **Network:** every service binds to `127.0.0.1`. The Streamlit app listens on `127.0.0.1:8501`. The domain and Neo4j MCP servers speak stdio and open no port. GraphDB's `/mcp` is on `127.0.0.1:7200`. The only outbound connection is to the Claude API.
- **Read-only** (D6, D41): every domain tool runs a read transaction. `save_investigation` is the one write, and it writes `Investigation` nodes and their relationships only.
- **Alleged, never proven:** every citation in an enforcement case stays "alleged". An order outcome is shown as what the final order decided, with its source (Decision 4), never as the project's finding. From Task 8, the citation check fails a claim that says a rule was violated without saying "alleged".
- **Model use** (D11, [spec 5.3.1](design-spec.md#531-the-optional-llm-layer), [5.5](design-spec.md#55-tools-agents-and-the-app)):
  - Claude Haiku 5.5 for every role, the test 7 judge included. A larger model for one role is considered only if a test shows Haiku falling short.
  - No `temperature`, `top_p` or `top_k`, no assistant prefill, and no forced tool choice: strict tool schemas with `tool_choice: auto`.
  - The stop reason is always checked. A refusal is logged for review: Haiku 5.5 has no server-side fallback.
  - Effort `high` for the supervisor and the report writer, `medium` for the single agent's investigator and the specialists, and `low` with thinking off for extraction.
  - Structured outputs for plans, briefs, answers and extractions.
  - Message Batches at half price for extraction and for the judge.
  - Prompt caching on every fixed prefix. Haiku 5.5 caches a prefix of at least 512 tokens and silently ignores a shorter one, so the live tests check `cache_read_input_tokens`.
  - Prompts are versioned files, and the version is part of every cache key and every trace.
- **Spend:** $30 in all.
  - The code stops at $25 of logged spend (`STOP_AT`), and at each purpose's ceiling in [the budget table](#the-llm-budget).
  - One usage log is shared by every checkout (Task 3).
  - The maintainer sets a $30 spend limit in the Claude Console.
  - Every task that calls a model has deterministic stand-in-client tests (marker-free, run in CI), one `llm`-marked live test, a cost estimate against the budget, and the guard.
- **Tests:** markers `data`, `neo4j`, `graphdb` and `llm`. CI runs `-m "not data and not neo4j and not graphdb and not llm"`.
  - Tests that load the real embedding model are marked `data`: they need local files CI doesn't have.
  - Tests that start the official Neo4j MCP server are marked `neo4j`, and skip when its environment is missing.
- **The shared database:** Neo4j tests clear the one local database every checkout uses.
  - Before running them, check that no other session is running pytest or phmsa-kg. After them, run `make demo-db`.
  - Investigations survive a clear, so a test that saves one deletes it afterwards. Test investigations use the IRI prefix `id/investigation/test-`.
- **The machine:** 8 GB of memory, 1–4 GB of free disk at times, and Docker Desktop has wedged on a full disk.
  - Keep transient disk use small. Don't install torch. The new dependencies (the MCP SDK, Streamlit, the embedding runtime and model, the Neo4j MCP environment) stay under about 0.8 GB together: check with `du` after installing.
  - After `make demo-db`, `phmsa-kg prune` (Task 2) keeps the latest build and the pinned ones, under the maintainer's standing approval of Nov 14.
  - Run one database-heavy job at a time, and stop the app and the MCP servers before a full build.
- **Working lean:** implementers stick to the brief, run focused tests while working and the full suite once before a task's last commit, and skip extra verification. They run ruff and mypy before every commit, since CI runs both. Small, related tasks share one agent.
- **Commits:** local on `release-1`. Stage only the task's files, by path. Never push. Pushing, tagging and publishing are the maintainer's steps.
- **Committed files present the project as a standalone open-source project.**

## Review Focus

1. **A spend guard that fails open:**
   - two checkouts, each with its own usage log
   - cache writes and cache reads left out of the cost
   - a prompt over 100,000 tokens priced at the short-prompt rate
   - a batch submitted when the logged spend plus its estimate passes the stop
   - a failed or refused call whose usage is never logged

   Pinned in Task 3.
2. **Evidence that skips the ledger:** an MCP tool result that reaches a model before it is recorded with an evidence ID, a free-form query result with no sources, or a report writer that sees anything but the question and the ledger. Pinned in Tasks 8 and 9.
3. **The answer key on a read path:** `phmsa_significant_flag` read through the Neo4j MCP server with `properties(i)` or `i {.*}`, or `kg:phmsaSignificantFlag` through a GraphDB `DESCRIBE`. Pinned in Task 7.
4. **An alleged violation presented as proven:** a reason that says an operator "violated" a rule, an order outcome shown without its source, or a model-read outcome shown as a checked one. Pinned in Tasks 8 and 12.
5. **Writes beyond investigations:** a save that writes another label or property, investigations that lose their links on a rebuild, or a recall that returns an investigation from an earlier build without saying so. Pinned in Task 8.
6. **Leakage into the evaluation:** gold answers computed on a different build from the one Neo4j holds, look-alikes that shifted after a rebuild (FastRP), the narrative prompt seeing PHMSA's coded cause, or a pilot sample chosen with any model output. Pinned in Tasks 11 and 13.
7. **Quotes that aren't in the text:** a quote that differs in case or whitespace, one that occurs twice, or one that runs across a `[NAME]` token. Pinned in Task 12, and reused by Tasks 13 and 14.

## The LLM budget

Planning estimates at Claude Haiku 5.5's list prices, from the architecture's [Cost](../architecture/architecture.md#cost) section, corrected for this plan: a 30-order sample (the snapshot holds 30, not 500), and briefs from two agent setups. Task 3 confirms the prices against the pricing page before any live run.

| Task | Run | Estimate | Ceiling in code (purpose) |
|---|---|---|---|
| 15–17 | The `llm`-marked live tests of Tasks 3, 8, 9, 11, 12, 13 and 14, once each | about $0.05 | $0.50 (`smoke`) |
| 15 | The narrative pilot: 200 narratives in one batch | under $0.05 | $0.25 (`narrative-pilot`) |
| 15 | All 8,028 narratives, only if the pilot earns it (D40) | $1.00–1.70 | $3.00 (`narrative-all`) |
| 15 | 30 final orders in one batch: about 7,500 tokens in and 400 out each | about $0.02 | $0.25 (`order-outcomes`) |
| 16 | 20 CQ8 briefs for test 7 (10 state and system pairs, two setups), plus about 30 during development and app use | about $1.50 | $4.00 (`investigation`) |
| 16 | The test 7 judge, in one batch | about $0.10 | $0.50 (`judge`) |
| 17 | Test 6: development subsets (16 questions, three setups, a few times) and two full runs (80 questions, three setups) | about $3.30 | $6.00 (`qa`) |
| | **In all** | **about $6–7; about $15 if outputs run 2.5 times longer** | **$25 stop in code; $30 Console limit** |

## Order, and what each task needs

Tasks 1–14 need no key and no license, and each leaves something that runs and is tested. Tasks 15–17 need the API key. Task 18 needs the GraphDB license and can run whenever it arrives. The maintainer's hand checks follow [spec 6.4](design-spec.md#64-hand-checking-budget), about 8 hours in all.

| # | Task | Needs | Maintainer's hand check |
|---|---|---|---|
| 1 | Architecture v0.3 | nothing | – |
| 2 | Cleanup of the deferred findings | nothing | – |
| 3 | Spend guard, traces, result cache, batches, failure handling, cost report | nothing | – |
| 4 | Narrative and rule chunks, local embeddings, vector indexes | nothing (Decision 1) | – |
| 5 | Domain MCP server I: the server, its guardrails, the graph tools | nothing | – |
| 6 | Domain MCP server II: rules, significance, narrative, record and SPARQL tools | nothing | – |
| 7 | The answer key out of reach; the Neo4j and GraphDB servers read-only; MCP client setup (G6) | nothing (Decision 2); GraphDB's part goes live in Task 18 | – |
| 8 | The single agent on the MCP tools, general questions, and saved investigations | nothing | – |
| 9 | The supervisor and four specialists | nothing | – |
| 10 | The planner app | nothing | – |
| 11 | Test 6 scaffolding: 80 questions, gold answers, the harness, the vector baseline | Decision 3 | Review the 80 questions: 1–2 h |
| 12 | The extraction layer, and test 5 scaffolding (final orders) | Decision 4 | Label the 30 orders, before Task 15: 2–3 h |
| 13 | Test 2 scaffolding: the narrative pilot, findings in the graph, CQ7 | nothing | (in Task 15) |
| 14 | The test 7 judge, and the reports for tests 3 and 4 | Decisions 5 and 6 | Review the manufacturer table: 1 h |
| 15 | Live: the narrative pilot and the read-all decision; the final-order outcomes | the key | Check the pilot's findings: 2 h |
| 16 | Live: briefs from both agent setups, and test 7 | the key | Spot-check briefs: 1 h |
| 17 | Live: test 6 | the key | – |
| 18 | GraphDB live: load, reconcile, reader, `/mcp`, CQ1 parity | the license | – |
| 19 | Release | the maintainer's approvals (Decisions 7–9) | – |

---

### Task 1: Architecture v0.3

**Needs:** nothing. The maintainer reads and approves the result.

**Files:**
- Modify: `docs/architecture/architecture.md`
- Modify: `docs/architecture/figures/architecture-overview.png`, `docs/architecture/figures/construction-pipeline.png`
- Modify: `docs/design/design-spec.md:4` (the link label "Architecture v0.2"), `ROADMAP.md` (the "Architecture v0.3" box)
- Create: `tests/test_docs.py`

**What goes in:**
1. **The maintainer's uncommitted edits of Oct 14,** saved in the main checkout's gitignored `private/architecture-oct14/` (the text and the two figures). Against `git show HEAD:docs/architecture/architecture.md` the backup differs in four places:
   - the Figure 1 caption, and two new legend bullets: dashed outlines for the optional or external parts, and gold tags for where each knowledge-organization idea lives
   - the Figure 2 caption, and the note that the dashed LLM layer is optional
   - the date line
   - the rules-graph bullet of ⑤, which in the backup says Part 191 is still to be added. Keep HEAD's "Parts 191, 192 and 195": Part 191 is in the build now.

   Copy both PNGs from the backup's `figures/`.
2. **The spec's changes, in place.** The spec says it wins where the two disagree, and that v0.3 takes [its section 4](design-spec.md#4-what-changed-in-the-design-review) and [its decision register](design-spec.md#7-decision-register). Add a "What changed in v0.3" section that points to spec section 4, rather than restating its 18 rows, and lists the places in this document that changed:
   - **Status:** v0.3, matching the approved spec. Every decision becomes Agreed, as spec section 7 records. D36 to D46 join the decision table.
   - **① and ②:** Part 191 and the earlier wording are in the build, and final orders are fetched by script into `data-2026-11` (D42). Names in narratives are scrubbed in the snapshot (D45), which replaces "scanned for personal names before indexing (Proposed)" under Security and privacy. Sections: 419.
   - **③:** extraction per spec 5.3.1, the link-check baselines (D39), and title-only stubs for other parts of Title 49 (D44).
   - **⑤ and ⑥:** GraphDB Free with a license key that is never committed (D46), a real read-only user, Neo4j Community made read-only by its clients (D41), and the memory caps (D37). The ruleset is `rdfsplus-optimized`, as in `ontology/graphdb/repository.ttl`.
   - **⑦:** the backtest target and the third baseline (D43), gathering reported and not ranked (D38), and a pointer to the [test 1 report](../evaluation/test-1-backtest.md).
   - **⑧ and ⑨:** read-only enforcement per D41, and D10 settled: Anthropic's Python SDK in plain Python.
   - **⑪:** the test table from [spec 6.1](design-spec.md#61-the-seven-tests).
   - **Extraction output format:** replaced by spec 5.3.1's two formats: findings with quotes, and outcomes without a penalty.
   - **Cost:** the order sample is 30 orders.
   - **Deployment:** Docker Compose with capped memory, and Neo4j Community.
   - **Risks:** Q5, Q8 and Q9 resolved; Q6 and Q7 answered; R6 to R9 from spec section 9.
   - **Roadmap:** the spec's milestone dates.

   As-built details (the tool list, chunks, the answer-key graph, memory) wait for Task 19, which brings the document to its 1.0 state.
3. **The figure labels.** The figures are drawn by `private/architecture-src/build_diagrams.py`, which is kept outside git. It needs the macOS fonts, reportlab and `pdftoppm`. Change four labels and redraw:
   - "draft v0.2, October 14, 2026" becomes "v0.3" with the date
   - "49 CFR 192 and 195" becomes "49 CFR 191, 192 and 195"
   - "405 sections and their history; Part 191 planned" becomes "419 sections and their history"
   - in ⑤, "49 CFR 192/195 (191 planned)" becomes "49 CFR 191, 192 and 195"

   Leave "Free edition: to confirm" until Task 18. If reportlab or `pdftoppm` is missing, don't install them: keep the backup PNGs, and add the redraw to the maintainer's steps.

- [ ] **Step 1: Write a failing test,** `test_relative_links_and_anchors_resolve`: every relative link and every `#anchor` in `README.md`, `ROADMAP.md` and `docs/**/*.md` resolves, using GitHub's heading slugs.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_docs.py -q`. Expected: it passes today, or lists a few broken links that this task fixes.
- [ ] **Step 3: Write** the changes above.
- [ ] **Step 4: Run** the docs test, then `make test-fast`. Expected: PASS.
- [ ] **Step 5: Commit:** "Architecture v0.3: match the approved spec, with the October 14 figure edits".

---

### Task 2: Cleanup of the deferred findings

**Needs:** nothing.

**Status on 2026-11-14:** a first pass ran while this plan was being written. Commits 4d8e5d9, beec348 and 1e393f8 fixed F1, F3 and F6, and also two items listed below as won't-fix: a malformed `REPORT_YEAR` now sets the row aside, and `cq3_from_raw` leaves out the cases the build sets aside. Its triage is in `.superpowers/sdd/plan-03-release-1/task-2-triage.md`. **Still to do:** F2, F4, F5 and F7–F19.

The rule: fix what can make a build, CI, `verify` or the demo wrong, or let a check fail open, each with a test. Everything else is listed as won't-fix, with a reason. The sources are the "minor (deferred)" lines of `.superpowers/sdd/plan-02d-open-items/progress.md`, plan 2d's "Not in this plan" list, and the slice review's carry-over notes.

**Fixes:**

| # | Finding | Fix | Test |
|---|---|---|---|
| F1 | `_sheet_rows` (`ingest/mileage.py:163`) reads the Part I, J and D sheets in read-only mode without `reset_dimensions()`, so rows past a wrong declared size are dropped | Call `reset_dimensions()` on the data sheet, as `_check_contacts` already does | `test_rows_past_a_wrong_declared_size_are_read` |
| F2 | The sheet-without-PREP-columns branch of `_check_contacts` has no test | None: the code already fails closed | `test_a_contact_sheet_without_prep_columns_is_refused` |
| F3 | Hazardous liquid plastic prints a rate of 0.000, because the liquid form has no plastic value | `material_rates` gives `None` with the reason "the hazardous liquid form has no plastic value", and `ask cq4 --by material` prints "n/a" | `test_hl_plastic_has_no_rate` |
| F4 | The draft manufacturer table keeps NOT AVAILABLE, UKNOWN, TBD and the like as manufacturers, which inflates the named count and every share | Widen `_NO_MANUFACTURER` in `ingest/manufacturers.py` to the non-names found in the draft, and regenerate the draft with `lookups manufacturers --draft` (still a draft: the maintainer reviews it in Task 14) | `test_non_names_mean_no_manufacturer` |
| F5 | `link_manufacturers` (`build.py:78`) groups by name but mints IRIs by slug, so two reviewed names with the same slug would share an IRI | Raise, naming both names, when two names give one slug | `test_two_names_with_one_slug_are_refused` |
| F6 | `apply_rules`' guard (`validate/gate.py`) counts only `WHERE`, so a sub-select or `FILTER NOT EXISTS` passes | Refuse a rule with a nested `SELECT`, `EXISTS` or `NOT EXISTS`; pin the three refusals | `test_rules_that_the_fast_path_cant_run_are_refused` |
| F7 | No test that `write_graphs` raises on a subject no graph takes | None | `test_write_graphs_refuses_an_unrouted_subject` |
| F8 | `parse_paragraphs`' guess fallback can mint duplicate paragraph IRIs, caught only by a `data` test | `build_facts` raises on a duplicate paragraph IRI, naming it | `test_duplicate_paragraph_iris_stop_the_build` |
| F9 | The `kg:versionOf` shape (`ontology/shapes/core.ttl:74`) lacks `sh:class kg:Section` | Add it | `test_a_version_of_a_non_section_fails_the_gate` |
| F10 | The link-rate numerators of `reports_named`/`case_to_incident` (with a named but unresolved report), and of the paragraph, category and version rates, are untested | None | `test_link_rate_numerators` on tiny facts |
| F11 | The significance-mismatch failure path, and a report that lists two failures, are untested | None | `test_a_significance_mismatch_fails_the_build`, `test_the_report_lists_every_failure` |
| F12 | `ask_graphdb` replaces `?incident` as plain text, which would also hit `?incidentDate` | Replace `\?incident\b` only | `test_binding_leaves_longer_variables_alone` |
| F13 | A test that builds with `load_neo4j=True` would reach a live GraphDB once a license file exists | An autouse fixture in `tests/conftest.py` points `config.GRAPHDB_LICENSE` at a missing file, except for `graphdb`-marked tests | `test_unmarked_tests_never_reach_graphdb` |
| F14 | `make_fixtures`' refusal of a filled contact column has no test, and the fixtures are committed | None | `test_fixtures_refuse_a_filled_contact_column` |
| F15 | `PHONE` (`snapshot/scrub.py:48`) misses extensions and numbers broken across a line | Accept `x123`, `ext. 123` and a line break inside the number. Add `phmsa-kg snapshot check-privacy`: counts of e-mail addresses, phone numbers and unreviewed name candidates in the installed narratives and order texts, printed as counts only | `test_phone_shapes`, `test_check_privacy_prints_counts_only` |
| F16 | CI never runs `pip check`, so floor drift in the lock goes unseen | Add `pip check` after the installs in `.github/workflows/ci.yml` | (CI itself) |
| F17 | Nothing tests which snapshot sources `build_slice` verifies | Map every `config` path the readers open to its `data/snapshot.json` source, and require each to be in `config.BUILD_SOURCES` | `test_every_path_the_build_reads_is_verified` (Task 12 adds `final-orders-sample`) |
| F18 | `make demo-db` rewrites the build ID in `docs/evaluation/test-1-backtest.md`, which must be restored by hand each time | `phmsa-kg backtest` writes the report only with `--report`; `make demo-db` leaves it out | `test_backtest_writes_the_report_only_when_asked` |
| F19 | Each full build writes about 290 MB, and the disk filled on Nov 7 | `phmsa-kg prune`: keep the build in `latest.txt`, every build named in `data/build/keep.txt` and in `benchmark/qa/gold.json` (Task 11); delete failed builds (no `build.json`) and the rest, printing what it freed. `make demo-db` ends with it. `keep.txt` starts with `all-20261029T103954Z` | `test_prune_keeps_latest_and_pinned_builds` |

**Won't fix:**

| Finding | Why |
|---|---|
| The release gate reads cells through pandas, so a remnant in an unused shared string is guarded only by a unit test | The scrub empties orphaned entries, the unit test pins that, and `data-2026-11` passed the count-only check |
| A span glued to the next span (`Mr. J.Mrs. Roe`) no longer matches | It fails closed, and no such text exists |
| `HONORIFIC` is a dead export | No output depends on it |
| Capitals outside Latin-1 (Ž) aren't name candidates | Scoped by plan 2d; the pre-publish count found none |
| An overlapped candidate followed directly by a word character can leave a name word | Plan 2d's ruling: the pre-publish count found 0 such overlaps in `data-2026-11` |
| `read_incidents` still returns an operator list that the build discards | Nothing reads it |
| A malformed `REPORT_YEAR` aborts the build instead of quarantining the row | It fails closed, and the frozen snapshot has none |
| No end-to-end test of an operator named only by the annual reports | `collect_operators` is unit-tested, and the `data` test pins every operator named |
| Commit-message counts (271 against 267), and a README count edited in Task 2's commit | History; the README is current |
| Task 4 of plan 2d has no RED evidence; the Task 7 commit was cut from the final tree | History |
| The draft lookup's header cites "spec 6.4" | The spec is the project's own |
| `write_lookup` and `lookups_command` are untested; the round-trip test writes CSV by hand | It writes through the `csv` module; the maintainer's review reads the result |
| `cli.py` imports the private `_line_pipe`; lines over 120 characters; a repeated material tuple; `_plain` copied into three modules; a lazy import in `versions.py`; `terms_in_part` re-parses each part; a `type: ignore` | Style only. Ruff's selected rules pass |
| `graph_iri` re-parses the ontology per call, and `write_graphs` holds a second copy of the triples | Measured: the full build runs in 100 s and 937 MB |
| No synthetic test of the `(A)(iii)` merge or of definition paragraphs; a labeled definition opens no term paragraph | The `data` tests and the link gate cover the real text |
| A failed build's folder has no `build.json` or `graphs.json` | Everything goes through `latest.txt`; F19 prunes such folders first |
| Baselines are stored to four decimals | At most 0.005 points against a 0.5-point tolerance |
| The CLI's SHACL-failure message doesn't print the build folder | Cosmetic |
| `test_clear_keeps_investigations` leaves an Incident `x` | The next fixture clear removes it |
| `cq3_from_raw` keeps a case with an unparsable opened date | It would fail `verify` closed; there is none |
| `make_fixtures` deletes the fixtures before copying | `git restore` recovers them |
| `cq1.sparql`'s numeric order and the test's `_numeric` differ on a lettered section | No such section exists |
| Regenerating the fixtures rewrites xlsx timestamps | Churn only |
| `_dotenv`'s docstring, `code_commit`'s module, `stage` and its private import, `fetch-ecfr` before `stage`, `staged_cases`' repeated arguments, `http_get` without retries or tests, `order_links` on a malformed date, `ecfr._save` not atomic, `next_sources`' hard-coded paths, `scrub.py`'s size, and the snapshot tools' test gaps | Snapshot tooling for the next release. Release 1.0 makes no new snapshot |
| `infer_category`'s early return is untested | The citation-to-category rate gates it |
| The release zip takes every file under `raw/` | Checked before publishing, in Task 19 |
| `data/README.md` on the publisher's file names; the README's missing `make lock`, `typecheck` and `test-fast` | Task 19's documentation pass |
| A test string in `tests/test_snapshot_scrub.py` matches a placeholder surname in the private scrub list | Task 19's privacy pass |

- [ ] **Step 1: Write the failing tests** in the fixes table, in the test file of the module each touches.
- [ ] **Step 2: Run** them. Expected: FAIL, except F2, F7, F10, F11 and F14, which pin behavior that should already hold. If one of those fails, it is a bug: fix it and say so in the report.
- [ ] **Step 3: Implement.** Before regenerating the draft lookup (F4), check that the maintainer hasn't started reviewing `data/lookups/manufacturers.csv`.
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS, `phmsa-kg prune` keeps two builds, and `git status` shows `docs/evaluation/test-1-backtest.md` unchanged.
- [ ] **Step 5: Commit in three parts:**
  - "Read every row of the mileage sheets, rate no material the form can't report, and stop the build on clashing manufacturer slugs or paragraph IRIs" (F1, F3–F5, F8)
  - "Close the gates that could fail open, and pin the untested failure paths" (F2, F6, F7, F9–F14, F17)
  - "Find phone extensions, check privacy by counts, and keep the disk and the evaluation report under control" (F15, F16, F18, F19)

---

### Task 3: Spend guard, traces, result cache, batches, failure handling, and a cost report

**Needs:** nothing. The live test runs in Task 15.

Today `agents/single.py` holds the spend guard: `logged_cost`, `check_budget`, `log_usage`, `STOP_AT = 25.0` and `USAGE_LOG = data/cache/llm-usage.jsonl`. It has three gaps:
- the log sits in each checkout's own `data/cache`, so two worktrees each see half the spend
- the cost ignores `cache_creation_input_tokens` and `cache_read_input_tokens`
- the cost ignores Haiku 5.5's higher price for prompts over 100,000 tokens ($0.50 in and $2.50 out per million tokens), and the batch discount

This task moves the guard into a shared package that every model call goes through.

**Files:**
- Create: `src/phmsa_kg/llm/__init__.py`, `pricing.py`, `spend.py`, `trace.py`, `calls.py`, `cache.py`, `batches.py`, `costs.py`
- Modify: `src/phmsa_kg/config.py` (`cache_dir()`)
- Modify: `src/phmsa_kg/agents/single.py` (use `llm.calls` and `llm.spend`; drop its own guard)
- Modify: `src/phmsa_kg/cli.py` (`phmsa-kg costs [--write]`)
- Test: `tests/test_llm.py`, `tests/test_brief.py` (patch `llm.spend.USAGE_LOG` where it patched `single.USAGE_LOG`)

**Interfaces:**
- `config.cache_dir() -> Path`: `PHMSA_KG_CACHE_DIR` when set; otherwise `data/cache` in the main checkout, found through `git rev-parse --git-common-dir`, so every worktree shares one; otherwise `DATA_DIR / "cache"`.
- `pricing.PRICES`: per model, a short-prompt and a long-prompt `Price(input, output, cache_write, cache_read)` in dollars per million tokens.
  - For `claude-haiku-5-5`: $0.10, $0.50, $0.125 (5-minute writes, 1.25 times input) and $0.01 up to 100,000 prompt tokens, and $0.50 and $2.50 beyond.
  - `LONG_PROMPT = 100_000`, `BATCH = 0.5`.
  - The date the prices were checked against the pricing page sits beside them.
- `pricing.cost(model, usage, batch=False) -> float`: the prompt is `input_tokens + cache_creation_input_tokens + cache_read_input_tokens`; the long-prompt price applies when that exceeds `LONG_PROMPT`.
- `spend`:
  - `USAGE_LOG = cache_dir() / "llm-usage.jsonl"`, `STOP_AT = 25.0`
  - `CEILINGS`: the purposes and ceilings of [the budget table](#the-llm-budget)
  - `spent(purpose=None) -> float`
  - `record(usage, *, model, purpose, run_id, batch=False) -> float`, which logs the four token counts and the cost
  - `estimate(prompt_tokens, max_tokens, model, batch=False) -> float`: the worst case, every output token used
  - `guard(estimate, purpose)` raises `BudgetExceeded` when `spent() + estimate >= STOP_AT`, or when the purpose's spend plus the estimate passes its ceiling. An unknown purpose is refused.
- `trace.Trace(run_id, purpose)`, written to `cache_dir() / "traces" / f"{run_id}.jsonl"`, one line per step with the [spec 5.6](design-spec.md#56-cross-cutting) fields: run ID, step, role, model, effort, the input, output and cache-read tokens, latency, and for a tool call its name, `args_hash` (the first 16 hex digits of the SHA-256 of the sorted JSON) and `result_bytes`. Every line also carries the build ID and the prompt version. It never writes prompt, argument or result text. Run IDs look like `20261120T140311Z-a1b2`.
- `calls.make_client(max_retries=2)`, and `calls.create(client, *, purpose, role, trace, prompt_version, **params)`:
  1. refuses `temperature`, `top_p`, `top_k`, and a last message from the assistant (prefill), before sending
  2. estimates and guards
  3. calls `messages.create`
  4. records usage and traces the step, whatever the stop reason
  5. raises `Refused` on `refusal`, after appending the request's hash, the purpose and the custom ID (never text) to `cache_dir() / "review" / "refusals.jsonl"`; raises `Truncated` on `max_tokens`
  6. returns the message
- `cache.ResultCache(name)`: results keyed by the SHA-256 of the model, the prompt version, the schema and the input text, stored as `cache_dir() / "llm" / name / key[:2] / f"{key}.json"`. A rerun costs nothing unless one of the four changes.
- `batches.run_batch(client, requests: dict[str, dict], *, purpose, cache, prompt_version, poll_seconds=60) -> dict[str, dict]`:
  - skips the custom IDs already in the cache
  - estimates the rest at the batch price and guards before submitting
  - submits, polls, and keys the results by `custom_id`, since they come back in any order
  - records each result's usage at the batch price
  - resubmits only the errored and expired IDs, at most twice
  - logs refusals for review
  - caches every success, and returns the successes
- `costs.cost_report(usage_log, traces_dir) -> str`: Markdown with the spend by purpose, by day and by model, the token counts with cache reads, and each run's model calls, tool calls and latency. `phmsa-kg costs` prints it; `--write` writes `docs/evaluation/costs.md`.
- **Failures and retries,** the architecture's [table](../architecture/architecture.md#failures-and-retries) in code:

| Failure | Handled by | Test |
|---|---|---|
| Rate limits (429) or server errors | The SDK's retries, set by `make_client(max_retries=2)` | `test_client_retries_twice` |
| A refusal | `calls.create` raises `Refused`, logs it for review, and records what it cost | `test_a_refusal_is_logged_for_review_and_costed` |
| Output that doesn't fit the schema | Pydantic validation, one retry with the error, then a review entry | `test_a_schema_miss_is_retried_once` |
| A batch request errors or expires | `run_batch` resubmits only those IDs | `test_only_failed_ids_are_resubmitted` |
| A tool times out | An error result to the agent (Task 5) | `test_a_slow_query_returns_an_error_result` |
| An unsupported claim | One revision, then removal (exists) | `test_run_brief_retries_once_then_strips` |
| A model fact fails SHACL | Re-extraction with the violation text, up to twice (Task 13) | `test_a_finding_that_fails_shacl_is_reasked_twice_then_dropped` |

- [ ] **Step 1: Write failing tests** with a stand-in client and stand-in batches API, as `tests/test_brief.py`'s `FakeClient` does:
  - `test_two_checkouts_share_one_usage_log`: two fake checkouts with one git common directory resolve to one `cache_dir()`.
  - `test_cost_counts_cache_tokens_and_the_long_prompt_price`: a 120,000-token prompt is priced at $0.50 and $2.50; cache reads and writes are counted.
  - `test_guard_refuses_a_batch_that_would_pass_the_stop` and `test_guard_refuses_past_a_purpose_ceiling`
  - `test_a_failed_call_is_still_recorded`
  - `test_forbidden_parameters_and_prefill_never_reach_the_api`
  - `test_trace_lines_hold_no_text`: a sentinel string in the prompt, the tool arguments and the result appears nowhere in the trace file.
  - `test_cached_results_cost_nothing_on_a_rerun`
  - the failure-table tests above
  - `test_cost_report_sums_by_purpose`
- [ ] **Step 2: Write the live test** `@llm test_a_cached_prefix_is_read_and_priced`: two identical calls with a fixed system prompt of about 600 tokens. The second shows `cache_read_input_tokens > 0`, and the logged cost equals `pricing.cost` of its usage. Cost: under $0.001.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_llm.py tests/test_brief.py -q`. Expected: an ImportError.
- [ ] **Step 4: Implement,** and move `single.py` onto `llm.calls` and `llm.spend`.
- [ ] **Step 5: Run** the focused tests, then the full suite. Expected: PASS, with the live test deselected.
- [ ] **Step 6: Commit:** "One spend guard for every checkout, with cache and long-prompt pricing, traces without text, a result cache, batches that resubmit only what failed, and a cost report".

---

### Task 4: Narrative and rule chunks, local embeddings and vector indexes

**Needs:** nothing, once Decision 1 is made. The model is downloaded once, about 0.1–0.2 GB.

The incident reader leaves the `NARRATIVE` column unread on purpose (`ingest/incidents.py:23`). Narrative chunks with a vector index are part of the spec's Neo4j ([5.4](design-spec.md#54-stores-and-analytics)), and `search_narratives`, `narrative_evidence`, `sections_for_topic` and test 6's baseline all need them. Rule text is chunked too, because the baseline searches "narratives and rule text" (architecture ⑪).

**Files:**
- Create: `src/phmsa_kg/ingest/narratives.py`, `src/phmsa_kg/facts/chunks.py`, `src/phmsa_kg/embed.py`
- Modify: `src/phmsa_kg/build.py` (write `chunks.jsonl`, `embeddings.npy` and `embeddings.json`), `src/phmsa_kg/load/neo4j_loader.py` (chunk nodes, the two vector indexes, reconciled counts)
- Modify: `ontology/phmsa-kg.ttl` (`kg:NarrativeChunk`, `kg:RuleChunk`, `kg:hasNarrative`, `kg:hasText`), `ontology/mapping/neo4j.yaml`
- Modify: `src/phmsa_kg/cli.py` (`phmsa-kg embed fetch-model`), `pyproject.toml` (an `embed` extra), `requirements.lock` (`make lock`)
- Test: `tests/test_chunks.py`, `tests/test_embed.py`, `tests/test_neo4j_loader.py`

**Interfaces:**
- `read_narratives(raw_dir, operators=None) -> dict[str, str]`: incident IRI to narrative text, blank ones skipped. It raises `UnscrubbedSnapshot` when `data/snapshot.json`'s tag is earlier than `data-2026-11`.
- `Chunk(iri, parent_iri, kind: Literal["narrative", "rule"], n, text)`:
  - `narrative_chunks(incident_iri, text, max_words=350)`: one chunk, or several split at sentence ends when the narrative is longer. Most narratives are one chunk (about 260 tokens on average).
  - `rule_chunks(facts)`: one chunk per paragraph, from the paragraph's text, or per section when it has no paragraphs, split the same way. Stubs get none.
- `embed.Embedder` (a protocol: `model_id`, `dim`, `embed(texts) -> list[list[float]]`):
  - `LocalEmbedder`: the runtime and model of Decision 1, loaded only from `cache_dir() / "models"`
  - `StubEmbedder`: deterministic vectors from a hash of the text, for tests
  - an embedding cache in `cache_dir() / "embeddings" / f"{model_id}.npz"`, keyed by the SHA-256 of each chunk's text
- The build writes `chunks.jsonl` (IRI, kind, parent, n and text), `embeddings.npy` and `embeddings.json` (model ID and revision, dimension, row order). Without the model it writes the chunks only, and prints `Embeddings skipped: no model at …`.
- Neo4j:
  - `(:Incident)-[:HAS_NARRATIVE]->(:NarrativeChunk {iri, n, text, embedding})`
  - `(:Section)-[:HAS_TEXT]->(:RuleChunk {iri, n, text, paragraph_iri, embedding})`
  - vector indexes `narrative_chunks` and `rule_chunks`, cosine similarity, created after the load
  - chunk counts reconciled against `chunks.jsonl`
  - The chunks' text isn't written to RDF: the architecture's store table keeps chunks in Neo4j, and only provenance links in the rules graph.

- [ ] **Step 1: Write failing tests:**
  - `test_narrative_chunks_split_at_sentence_ends` and `test_chunk_iris_are_stable`
  - `test_rule_chunks_one_per_paragraph_and_none_for_stubs`
  - `test_narratives_are_refused_from_an_unscrubbed_snapshot`
  - `test_fixture_build_writes_chunks_and_stub_embeddings`, on the CI fixtures (operators 11169 and 31604, 136 narratives)
  - `test_a_build_without_the_model_skips_embeddings`
  - `@neo4j test_a_chunk_is_its_own_nearest_neighbour`
  - `@data test_every_narrative_is_chunked`: 8,028 narratives
  - `@data test_the_local_model_puts_a_paraphrase_first`
- [ ] **Step 2: Run** them. Expected: an ImportError.
- [ ] **Step 3: Implement,** then `make lock`, install, and `phmsa-kg embed fetch-model`. Check the disk with `du` (under 0.3 GB for this task).
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS, and `build.json` records the embedding model and revision.
- [ ] **Step 5: Commit:** "Chunk the narratives and the rule text, embed them with a local model, and index them in Neo4j".

---

### Task 5: The domain MCP server, part 1: the server, its guardrails, and the graph tools

**Needs:** nothing.

`agents/tools.py` holds `DomainTools`: seven read-only tools over Neo4j, each a read transaction with a 10-second timeout and 50 rows at most, recording into an `EvidenceLedger` it is given. This task moves them into an MCP server written with the MCP Python SDK, adds the graph tools of the architecture's [tool table](../architecture/architecture.md#mcp-tools-domain-server), and adds `as_of` to every tool (D15).

The ledger moves to the client side. A server answers many clients, so it returns the evidence item without an evidence ID, and the agent's orchestrator gives it one before any model sees it (D8, Task 8).

**Files:**
- Create: `src/phmsa_kg/mcp_server/__init__.py`, `server.py`, `evidence.py`, `guards.py`, `graph_tools.py` (from `agents/tools.py`)
- Delete: `src/phmsa_kg/agents/tools.py`
- Modify: `src/phmsa_kg/cli.py` (`phmsa-kg mcp serve`, stdio), `pyproject.toml` (`anthropic[mcp]` in the `agents` extra), `requirements.lock`
- Test: `tests/test_tools.py` (the new import, and no ledger argument), `tests/test_mcp_server.py`

**Interfaces:**
- `Evidence(tool, arguments, build_id, values, sources, retrieved_at)`: the architecture's [evidence item](../architecture/architecture.md#evidence-item-format) without `evidence_id`. Every tool returns one.
- `build_server(driver, rules=None, embedder=None) -> FastMCP`. `main()` runs it over stdio. The architecture's deployment table says "stdio for local clients", and it opens no port.
- `guards`:
  - `TIMEOUT = 10` seconds, `MAX_ROWS = 50`, `MAX_SOURCES = 20`
  - `MAX_RESULT_BYTES = 20_000`: a longer result keeps its first rows and says `truncated: true`. This also keeps an investigation's context under the 100,000-token long-prompt price.
  - `scrub_secrets(text)` removes the values of `NEO4J_PASSWORD`, `GRAPHDB_ADMIN_PASSWORD`, `GRAPHDB_READER_PASSWORD` and `ANTHROPIC_API_KEY` from any error message
  - a failing or slow query becomes an MCP error result (`isError`) with a scrubbed message, never an exception that ends the session
- `as_of` (a date, default 2026-08-31, `analytics/graph.py`'s `AS_OF_LATEST`):
  - facts dated after it are ignored
  - saved analytics (risk assessments, communities, look-alikes) are read at the latest saved date on or before it, and `values.as_of` says which date. When none is saved, the tool returns `found: false` and the dates that are.
- The graph tools. The contracts are the architecture's table; the details settled here:
  - `rank_operators(state, system, k=10, as_of)`: as today, reading the saved `RiskAssessment` nodes.
  - `explain_score(operator_id, state, system, as_of)`: the unit's top factors, each with its feature value and the facts behind it (its significant incidents and its cases). It takes state and system as well as the operator, because a score belongs to an operator × system × state unit.
  - `incident_rates(dimension: "decade" | "material", system, state=None, cause=None, as_of)`: through `queries/cq4.cypher` and `queries/cq4-material.cypher`, with the incidents and mileage records behind each number as sources. A rate the form can't support is `None` with its reason (Task 2's F3). The material caveat is in the values.
  - `incident_counts(field: "manufacturer" | "cause" | "material", system, state=None, as_of)`: counts and shares, and how many incidents fill the field at all, through `queries/cq4-manufacturer.cypher` for manufacturers.
  - `operator_communities(system, as_of)`, `similar_operators(operator_id, k=5, as_of)`: the saved communities and look-alikes. `operator_community` stays as today, for one operator's community.
  - `cited_sections(cause_category, system, as_of)`: as today, with outcomes where a final order was read (Task 12).
  - Kept from the single agent: `operator_profile` and `enforcement_history`, with `as_of`.
  - Added: `find_operator(name)`. It matches the name, ignoring case and punctuation, against operator names and aliases, then by words. It returns up to 10 candidates with IDs, names and how each matched, and never picks one when several match. Agents need it to turn a company named in a question into an ID; Task 14 measures it.
- Every query returns named properties only, never a whole node, and never `phmsa_significant_flag` (Task 7 removes it from Neo4j).

- [ ] **Step 1: Write failing tests** over the existing `StubDriver`, and through the SDK's in-memory client session (`mcp.shared.memory.create_connected_server_and_client_session`; confirm the name against the installed `mcp`):
  - `test_server_lists_the_graph_tools_with_strict_schemas`
  - `test_every_result_is_an_evidence_item_without_an_id`
  - `test_every_query_runs_in_a_read_transaction`
  - `test_as_of_is_passed_to_every_query`, and `test_saved_analytics_are_read_at_the_latest_date_before_as_of`
  - `test_a_slow_query_returns_an_error_result`
  - `test_no_secret_reaches_a_result_or_an_error`: sentinel passwords and a sentinel key in the environment, and a driver that raises with the URI and password in its message
  - `test_a_long_result_is_truncated_and_says_so`
  - `test_find_operator_never_guesses_between_two_matches`
  - `@neo4j test_tools_return_evidence` (extended to the new tools) and `test_as_of_hides_later_incidents`
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_mcp_server.py tests/test_tools.py -q`. Expected: an ImportError.
- [ ] **Step 3: Implement,** and keep the single agent working on the moved tools until Task 8 changes it.
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS. `phmsa-kg mcp serve` starts and waits on stdin.
- [ ] **Step 5: Commit:** "The domain MCP server: the graph tools as evidence items, with as-of dates, timeouts, row and size limits, and no secrets in any result".

---

### Task 6: The domain MCP server, part 2: rules, significance, narrative, record and SPARQL tools

**Needs:** nothing. GraphDB answers once the license arrives; until then rdflib does, as the spec's Q3 and R9 fallbacks say.

**Files:**
- Create: `src/phmsa_kg/mcp_server/rules.py`, `rules_tools.py`, `narrative_tools.py`, `record_tools.py`
- Modify: `src/phmsa_kg/mcp_server/server.py` (register them), `src/phmsa_kg/load/graphdb.py` (`select_as_reader(query)`)
- Test: `tests/test_mcp_rules.py`, `tests/test_mcp_narratives.py`

**Interfaces:**
- `RulesStore` (a protocol with `select(query, bindings) -> list[dict]`):
  - `RdflibRules(build_dir)` loads only the `ecfr`, `vocabularies` and `ontology` graphs of the latest build: about 37,000 triples and 40 MB, against about 450 MB for every GraphDB-flagged graph
  - `GraphDBRules()` runs as the read-only user `phmsa-reader`
  - `open_rules()` picks GraphDB when `graphdb_unavailable()` is None and GraphDB holds the latest build's provenance, and rdflib otherwise, and says which in every result's values
  - Bindings go in as a `VALUES` clause with escaped IRIs and literals, never by text replacement.
- Rules tools, per the architecture's table:
  - `sections_for_topic(topic, part=None)`: sections whose title or subpart title matches the topic, then the nearest rule chunks from the `rule_chunks` index, merged. It returns section numbers, titles and 2,000-character excerpts.
  - `follow_references(section, depth=1)`: the `kg:refersTo` chain, depth 3 at most.
  - `section_text(section, on=None)`: the wording in force on that date and its version dates. Before the eCFR's history, or when the section's amendment record is incomplete (`Section.amendments_complete`), it gives the `wording_may_differ` flag and no wording. It uses the rule of `cfr/versions.py`'s `version_in_force`.
- `check_significance(incident)`: significant or not, the criteria that fired (`significance_reasons` in Neo4j, from the SHACL-AF rules), and the values used. Never PHMSA's flag.
- Narrative tools:
  - `narrative_evidence(incident)`: the coded cause, the narrative chunks, and any findings with their quotes and offsets. When the model's reading of the cause disagrees with the coded one, it says so; code computes the flag (D40).
  - `search_narratives(text, k=8, system=None, state=None, cause=None, as_of)`: the nearest narrative chunks, embedded with the same local model. It needs the model in the server process (about 0.1–0.2 GB of memory), and without it says "no vector index".
- `describe_record(iri)`: an incident's, case's, alleged violation's, section's or operator's properties, from an allow-list of property names. It is the evidence panel's "open the record" (Task 10).
- `sparql(query)`: the free-form fallback (D9; spec Q3).
  - Only `SELECT`, `ASK`, `CONSTRUCT` and `DESCRIBE`. A query without a `LIMIT` gets `LIMIT 50`.
  - It runs over GraphDB as the reader when it is available, and otherwise over the rules graphs in rdflib.
  - rdflib's query runs in a worker thread with the 10-second timeout. While a timed-out query is still running, the tool refuses new ones.

- [ ] **Step 1: Write failing tests:**
  - `test_rules_tools_on_tiny_facts` (rdflib), including `section_text` before 2017 and on an incomplete amendment record
  - `test_bindings_are_values_clauses_not_text`
  - `test_sparql_refuses_updates_and_adds_a_limit`, and `test_a_slow_sparql_query_returns_an_error_result`
  - `test_check_significance_never_reads_the_flag`
  - `test_describe_record_returns_allow_listed_properties_only`
  - `test_narrative_evidence_flags_a_disagreement_in_code`
  - `@neo4j test_search_narratives_with_the_stub_embedder`
  - `@graphdb test_rules_tools_agree_on_both_stores` (it runs in Task 18)
- [ ] **Step 2: Run** them. Expected: an ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS.
- [ ] **Step 5: Commit:** "The rules, significance, narrative, record and SPARQL tools, on GraphDB when it is there and rdflib when it isn't".

---

### Task 7: The answer key out of reach; the Neo4j and GraphDB servers read-only; MCP client setup

**Needs:** nothing, once Decision 2 is made. GraphDB's part is written and tested here, and runs live in Task 18.

Today PHMSA's flag reaches both stores: `phmsa_significant_flag` on Neo4j's incidents (`load/neo4j_loader.py:82`), and `kg:phmsaSignificantFlag` in the `phmsa-incidents` graph, which goes to GraphDB (`facts/rdf.py:176`). The domain tools never read it, but a free-form Cypher or SPARQL query could. Nothing in Neo4j needs it: the build's agreement check uses the facts, and `verify` reads the raw files.

**Files:**
- Modify: `src/phmsa_kg/load/neo4j_loader.py` (drop the property), `src/phmsa_kg/facts/rdf.py` (`graph_name` routes `kg:phmsaSignificantFlag` to `answer-key`, which is flagged `graphdb: false`), `src/phmsa_kg/ask.py` (`QUESTION_GRAPHS["cq2"]` adds `answer-key`), `queries/cq2.sparql` (the flag becomes `OPTIONAL`, so GraphDB answers CQ2 without it)
- Create: `src/phmsa_kg/mcp_server/launchers.py` (`phmsa-kg mcp neo4j`, and `phmsa-kg mcp graphdb` per Decision 2)
- Modify: `Makefile` (`neo4j-mcp`: `.venv-neo4j-mcp` with `neo4j-mcp-server` pinned to the version checked at setup), `docker-compose.yml` (add `apoc` to `NEO4J_PLUGINS` if the server's `get-schema` needs it; the spec names APOC beside GDS)
- Create: `docs/mcp-clients.md` (Claude Desktop's config for the three servers, with no secrets in it)
- Test: `tests/test_answer_key.py`, `tests/test_mcp_clients.py`, `tests/test_graphs.py`

**Interfaces:**
- No Neo4j node carries the answer key. GraphDB never receives the `answer-key` graph. CQ2 over rdflib still shows PHMSA's flag beside the rule's answer, as the answer key.
- `phmsa-kg mcp neo4j` runs the official server over stdio from `.venv-neo4j-mcp`. It sets `NEO4J_MCP_URI`, `NEO4J_MCP_USERNAME`, `NEO4J_MCP_PASSWORD` (from `.env`) and `NEO4J_MCP_READ_ONLY=true`, so `write-cypher` is never registered. Confirm the variable names in the server's README at the pinned version.
- `phmsa-kg mcp graphdb`: per Decision 2.
- `docs/mcp-clients.md` gives Claude Desktop's `mcpServers` entries for `phmsa-kg mcp serve`, `phmsa-kg mcp neo4j` and the GraphDB server. Each entry is a command with absolute paths and no password. The page also says how to check that each is read-only.

- [ ] **Step 1: Write failing tests:**
  - `test_neo4j_rows_carry_no_answer_key`, and `@neo4j test_no_node_carries_the_answer_key`
  - `test_the_answer_key_graph_is_not_for_graphdb`, and `test_cq2_still_compares_with_the_answer_key`
  - `test_neo4j_launcher_sets_read_only_and_keeps_the_password_out_of_argv`
  - `@neo4j test_the_official_server_refuses_writes`: it lists no `write-cypher`, and a `CREATE` through `read-cypher` is refused. It skips without `.venv-neo4j-mcp`.
  - `@graphdb test_graphdb_mcp_answers_the_reader_and_refuses_updates` (it runs in Task 18)
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Run `make neo4j-mcp` and check its size with `du`.
- [ ] **Step 4: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS. `make verify` still passes, and the link gate is unchanged.
- [ ] **Step 5: Commit:** "Take PHMSA's flag out of both queryable stores, run the official Neo4j server read-only, and document Claude Desktop's setup".

---

### Task 8: The single agent on the MCP tools, general questions, and saved investigations

**Needs:** nothing. The live test runs in Task 16.

Today `agents/single.py` runs one investigator loop (`client.beta.messages.tool_runner`, effort medium, 12 iterations at most) over seven `@beta_tool` functions that call `DomainTools`. A second call writes a `BriefDraft`, `check_citations` checks it, one revision follows, and `strip_failing` moves what still fails into `removed_claims`. The writer runs at the model's default effort, which on Haiku 5.5 is medium, where the spec says high.

**Files:**
- Create: `src/phmsa_kg/agents/mcp_client.py`
- Create: `src/phmsa_kg/agents/prompts/investigator-v2.md`, `answerer-v1.md`, `writer-v2.md` (the prompts move out of `single.py`)
- Modify: `src/phmsa_kg/agents/single.py` (async, over MCP, writer effort high), `src/phmsa_kg/agents/brief.py` (`Answer`, and the shared claim check), `src/phmsa_kg/agents/ledger.py` (`record(evidence)`)
- Create: `src/phmsa_kg/mcp_server/memory.py` (`save_investigation`, `recall_investigations`)
- Modify: `src/phmsa_kg/load/neo4j_loader.py` (`relink_investigations`), `src/phmsa_kg/build.py` (call it after the Neo4j load), `ontology/phmsa-kg.ttl` (`kg:Investigation` as a `prov:Entity`, `kg:about`, `kg:cites`), `ontology/mapping/neo4j.yaml` (`ABOUT`, `CITES`)
- Modify: `src/phmsa_kg/cli.py` (`brief` over MCP; `phmsa-kg investigate "question" [--as-of]`)
- Test: `tests/test_brief.py`, `tests/test_ledger.py`, `tests/test_memory.py`, `tests/test_mcp_client.py`

**Interfaces:**
- `mcp_client.open_tools() -> ToolBox`, an async context manager that starts the domain server (`phmsa-kg mcp serve`) over stdio. The agents never use the official Neo4j server: its `read-cypher` can run `LOAD CSV` over http, which Neo4j 5 Community can't switch off (Task 7, `docs/mcp-clients.md`). Free-form Cypher goes through the domain server's own `cypher` tool instead (below).
  - `ToolBox.runner_tools(ledger, names, trace)` gives tool-runner tools that call the MCP tool, record the result in the ledger, and return the ledger item, evidence ID included. A model can only ever see what the ledger holds.
  - Use the SDK's `anthropic.lib.tools.mcp.async_mcp_tool` over a session wrapper that does the recording, or a hand-written async tool if the helper can't wrap.
  - The domain server gains `cypher(query)`, the guarded free-form fallback beside `sparql`: a read transaction with the usual timeout and row, size and secret guards; it refuses `LOAD CSV`, any `CALL` except `db.labels`, `db.relationshipTypes`, `db.propertyKeys` and `db.schema.visualization`, and anything that isn't a read (checked on the query text after comments and string literals are removed). Its rows are the values (50 at most), and every string in them that starts with the project's IRI base is a source.
  - `MAX_TOOL_CALLS = 40` per investigation. Past it, a tool returns an error result.
  - Each tool call is traced: its name, argument hash and result size.
- `run_brief(question, state, system, ...)` (CQ8) keeps its behavior, now over MCP. New: `answer(question, as_of=None, ...) -> Answer`, for any question, with every domain tool, `cypher` and `sparql` included. The prompt says to prefer the domain tools (D9).
- `Answer(question, as_of, build_id, claims: list[Claim], result: AnswerResult, caveats, removed_claims)`:
  - a `Claim` is text with evidence IDs
  - `AnswerResult(kind: "list" | "number" | "yes_no" | "ranking", items: list[str], value: float | bool | None)` is the structured part that test 6 scores (Decision 3)
- `check_claims(claims, ledger)` holds the checks that `check_citations` runs on each reason and rule today: the IDs exist, the numbers match, and the rule sections appear in the cited evidence. Both `Brief` and `Answer` use it.
- New check: a claim that says a rule was violated (`violat…`) without "alleged" fails. Saying the final order upheld it passes only when the cited evidence holds that outcome (Task 12).
- Memory, the one write (D6, D41):
  - `save_investigation(result: dict, ledger: list[dict], run: dict) -> {"iri": …}` writes one `Investigation` node through `execute_write` with one fixed query. Its properties: `question`, `setup`, `as_of`, `build_id`, `created_at`, `brief_json`, `ledger_json`, `operators` and `sources` (lists of IRIs), and the PROV-O properties `prov_generated_at`, `prov_was_generated_by` (the run IRI, with model and prompt versions) and `prov_used` (the build IRI). `ABOUT` links go to its operators and `CITES` links to its sources.
  - `recall_investigations(operator_id, k=5)`: the latest ones about an operator, each with its build, and `earlier_build: true` when that differs from the loaded build.
  - `relink_investigations(driver)` recreates `ABOUT` and `CITES` from the stored lists after each load, since a rebuild deletes every node they pointed at.
  - Code saves an investigation after the citation check. The model never calls `save_investigation`; other MCP clients may.

- [ ] **Step 1: Write failing tests,** with `FakeClient` made async and the real server over `StubDriver` through the in-memory session:
  - `test_every_tool_result_is_in_the_ledger_before_the_model_sees_it`: what the runner returns equals the ledger item.
  - `test_cypher_rows_become_evidence_with_iri_sources`, and `test_cypher_refuses_load_csv_and_procedure_calls` (including `load csv` in lower case, split across lines, and after a comment)
  - `test_tool_calls_stop_at_the_cap`
  - `test_writer_runs_at_high_effort`
  - `test_a_claim_of_a_violation_without_alleged_fails`
  - `test_answer_returns_a_checked_structured_result`
  - `test_save_runs_one_write_after_the_check` and `test_recall_says_when_the_build_differs`
  - `@neo4j test_save_writes_only_an_investigation_and_its_links`: label and relationship counts before and after.
  - `@neo4j test_investigations_keep_their_links_through_a_rebuild`
  - the existing tests of `tests/test_brief.py`, moved to the async client
- [ ] **Step 2: Update the live test** `@llm test_brief_end_to_end`: over MCP, every claim checked, and an investigation saved and then deleted. Cost: under $0.10.
- [ ] **Step 3: Run** them. Expected: FAIL.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS.
- [ ] **Step 6: Commit:** "The single agent on the MCP tools, for briefs and any question, with the ledger in front of every result and investigations saved with PROV-O".

---

### Task 9: The supervisor and four specialists

**Needs:** nothing. The live test runs in Task 16.

The design is the spec's [5.5](design-spec.md#55-tools-agents-and-the-app) and architecture ⑨: a supervisor's structured plan, our own code running it in parallel where steps don't depend on each other, each specialist a tool loop holding only its own tools, and a writer that sees only the ledger.

**Files:**
- Create: `src/phmsa_kg/agents/supervisor.py`, `specialists.py`, `orchestrator.py`
- Create: `src/phmsa_kg/agents/prompts/supervisor-v1.md`, `graph-analyst-v1.md`, `rules-expert-v1.md`, `compliance-checker-v1.md`
- Modify: `src/phmsa_kg/cli.py` (`brief` and `investigate` take `--setup single|multi`, default `multi`)
- Test: `tests/test_orchestrator.py`

**Interfaces:**
- `Plan(steps: list[Step])`, where `Step(id, specialist: Literal["graph_analyst", "rules_expert", "compliance_checker"], task, inputs: dict[str, str], depends_on: list[str])`. `make_plan(question, client) -> Plan` uses a structured output at effort high.
- `validate(plan)`: known specialists, no cycles, at most `MAX_STEPS = 8`. An invalid plan goes back to the supervisor once, with the error; then `AgentFailed`.
- The specialists' tools (the architecture's ⑨ table, on this plan's tools):
  - graph analyst: `rank_operators`, `explain_score`, `incident_rates`, `incident_counts`, `operator_communities`, `operator_community`, `similar_operators`, `operator_profile`, `enforcement_history`, `find_operator`, `search_narratives`, `narrative_evidence`, `recall_investigations`, `read-cypher`
  - rules expert: `sections_for_topic`, `follow_references`, `section_text`, `cited_sections`, `sparql`
  - compliance checker: `check_significance`, `section_text` (to flag wording that may differ), `describe_record`. There is no separate SHACL tool: every loaded record has already passed the SHACL gate, so a per-record check would always pass.
  - report writer: none. It sees the question and the ledger, not the specialists' notes.
- `run_investigation(question, setup="multi", as_of=None, client=None) -> Brief | Answer`:
  1. plan
  2. run the steps in waves with `asyncio.gather`, each specialist on `AsyncAnthropic`'s tool runner at effort medium with 8 iterations at most, all recording into one ledger (one event loop, so evidence IDs follow completion order). A step's dependents receive its notes.
  3. write at effort high
  4. check the citations, revise once, strip what still fails
  5. save the investigation
  - The limits: `MAX_STEPS`, Task 8's `MAX_TOOL_CALLS` for the whole investigation, and each specialist's iterations. Specialists get no token budget: the step and call caps cover what the spec's optional budget would.

- [ ] **Step 1: Write failing tests** with a stand-in client that returns a fixed plan, and stand-in specialists:
  - `test_independent_steps_run_in_parallel`: both start before either ends.
  - `test_dependent_steps_wait_and_receive_notes`
  - `test_an_invalid_plan_is_returned_once_then_fails`
  - `test_each_specialist_holds_only_its_tools`
  - `test_the_writer_sees_only_the_question_and_the_ledger`
  - `test_the_caps_stop_a_looping_specialist`
  - `test_a_multi_agent_brief_is_checked_and_saved`
- [ ] **Step 2: Write the live test** `@llm test_multi_agent_brief_end_to_end`: TX hazardous liquid, every claim checked. Cost: under $0.15.
- [ ] **Step 3: Run** them. Expected: an ImportError.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run** the focused tests, then the full suite. Expected: PASS.
- [ ] **Step 6: Commit:** "A supervisor that plans, three specialists that run in parallel on their own tools, and a writer that sees only the ledger".

---

### Task 10: The planner app

**Needs:** nothing. It shows saved briefs without a key, and asks live questions once the key is there.

The spec's [5.5](design-spec.md#55-tools-agents-and-the-app): a question box, the ranked brief, and an evidence panel where every citation opens the underlying record. The app talks only to the orchestrator. The architecture already fixes how it runs: `make app`, Streamlit on port 8501, and here on `127.0.0.1` only.

**Files:**
- Create: `src/phmsa_kg/app/__init__.py`, `src/phmsa_kg/app/planner.py`, `src/phmsa_kg/app/views.py` (pure functions that render a brief, an answer, an evidence item and a record)
- Modify: `src/phmsa_kg/cli.py` (`phmsa-kg app`), `Makefile` (`app`), `pyproject.toml` (an `app` extra), `requirements.lock`
- Test: `tests/test_app.py`

**Interfaces:**
- `phmsa-kg app` runs `streamlit run src/phmsa_kg/app/planner.py --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false`.
- The page:
  - **Ask:** a question box, the setup (multi-agent by default, or single), and an optional as-of date. It shows the logged spend and the stop. `BudgetExceeded` shows as a message, not an error page.
  - **The brief or answer:** ranked units with reasons, rules to check marked as alleged violations, caveats, and removed claims.
  - **Evidence:** each evidence ID opens its tool, arguments, build and sources. Each source opens the record through `describe_record`.
  - **Saved:** recalled investigations, readable without a key.
- `planner.py` imports from `phmsa_kg.agents.orchestrator` (which also exposes the logged spend) and `phmsa_kg.app.views` only.

- [ ] **Step 1: Write failing tests** with Streamlit's `AppTest` and a stand-in orchestrator:
  - `test_a_saved_brief_renders_with_its_evidence`
  - `test_a_source_opens_its_record`
  - `test_the_spend_stop_shows_as_a_message`
  - `test_rules_to_check_are_labeled_alleged`
  - `test_the_app_imports_nothing_but_the_orchestrator`
  - `test_the_launcher_binds_localhost`
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement,** then `make lock`, and check the disk with `du`.
- [ ] **Step 4: Run** the focused tests, then the full suite. Expected: PASS. `make app` serves on `http://127.0.0.1:8501` and opens a saved brief.
- [ ] **Step 5: Commit:** "The planner app: ask, read the brief, and open every cited record".

---

### Task 11: Test 6 scaffolding: 80 questions, gold answers, the harness, and the vector baseline

**Needs:** Decision 3. The maintainer then reviews the questions (1–2 hours, spec 6.4).

The spec's [6.1](design-spec.md#61-the-seven-tests): about 80 questions with gold SPARQL or Cypher answers from one fixed build, and three setups compared on accuracy, cost and latency: plain vector search, the single agent and the multi-agent system.

**Files:**
- Create: `benchmark/qa/questions.jsonl`, `benchmark/qa/queries/*.sparql` and `*.cypher`, `benchmark/qa/gold.json` (generated)
- Create: `src/phmsa_kg/evaluation/__init__.py`, `qa.py`, `baseline.py`, `scoring.py`, `src/phmsa_kg/evaluation/prompts/baseline-v1.md`
- Modify: `src/phmsa_kg/cli.py` (`phmsa-kg eval qa --setup vector|single|multi --subset dev|full`, and `eval qa --pin`)
- Test: `tests/test_qa.py`, `tests/test_scoring.py`

**Interfaces:**
- **Questions:** 10 for each of CQ1 to CQ8. Each holds `id`, `cq`, `question`, `kind` (Task 8's `AnswerResult` kinds), the gold query file and its parameters, and `review` (the maintainer's keep, fix or drop).
  - They are drafted from the gold query templates, with parameters drawn from the pinned build by a fixed seed. No model writes them.
  - CQ2 items are balanced between significant and not, by the project's rule. No question mentions PHMSA's flag.
  - CQ7 items ask for an incident's coded cause and the narrative text behind it; the gold is the cause and the chunk IRIs.
  - The development subset is 16 questions, two per CQ, chosen by hash.
- **Pinning:** `eval qa --pin` runs every gold query and writes `gold.json` with the build ID, Neo4j's build marker, and checksums of the saved look-alikes, communities and assessments. A run refuses when Neo4j holds anything else.
  - Look-alikes shift a little with every rebuild (FastRP). After a rebuild, re-pin, and the maintainer re-reviews only the questions whose gold changed.
  - The pinned build is kept by `phmsa-kg prune`.
- **`baseline.vector_answer(question, k=8)`:** embed the question with the local model, take the nearest narrative and rule chunks, and make one model call at effort medium. The retrieved chunks are the ledger, so the answer has the same `Answer` schema and the same citation check. No graph tool is used.
- **`qa.run(setup, questions) -> results.jsonl`:** for each question, its answer, accuracy, cost (the usage logged under the run ID) and latency, under the purpose `qa`.
- **`scoring.score(result, gold)`:** per Decision 3.

- [ ] **Step 1: Write failing tests:**
  - `test_questions_file`: 80 items, 10 per CQ, unique IDs, every query file present, valid kinds, no mention of the answer key
  - the scoring rules, on hand-made pairs
  - `test_a_run_refuses_a_different_build`
  - `test_runs_record_cost_and_latency`, with the stand-in client
  - `test_the_baseline_cites_only_retrieved_chunks`
  - `@data @neo4j test_gold_answers_compute_on_the_pinned_build`
- [ ] **Step 2: Write the live test** `@llm test_one_question_per_setup`. Cost: under $0.05.
- [ ] **Step 3: Run** them. Expected: an ImportError.
- [ ] **Step 4: Implement,** draft the questions, then `make demo-db` and `eval qa --pin`.
- [ ] **Step 5: Run** the focused tests, then the full suite. Expected: PASS.
- [ ] **Step 6: Commit:** "Test 6: 80 questions with gold answers pinned to one build, a plain vector-search baseline, and a harness for accuracy, cost and latency".

---

### Task 12: The extraction layer, and test 5 scaffolding (final orders)

**Needs:** Decision 4. The maintainer then labels the orders (2–3 hours, spec 6.4), before Task 15 runs the model, so the labels can't lean on the model's answers.

The snapshot holds 30 final and consent orders as text, with a manifest (`raw/final_orders_sample/`). Hand-labeling one takes about 5 minutes (plan 2a), which fits the budget. The spec's [5.3.1](design-spec.md#531-the-optional-llm-layer) fixes the output (one outcome per alleged violation, `upheld`, `withdrawn` or `not decided`, each with a quote) and how it runs (one request per document with a cached instruction block, one batch, structured outputs, every answer checked in code, results cached).

**Files:**
- Create: `src/phmsa_kg/extract/__init__.py`, `quotes.py`, `schemas.py`, `orders.py`, `src/phmsa_kg/extract/prompts/order-outcomes-v1.md`
- Create: `src/phmsa_kg/evaluation/test5.py`, `benchmark/final-orders/labels.csv` (the blank sheet, generated)
- Modify: `src/phmsa_kg/config.py` (`FINAL_ORDERS_DIR`, and `final-orders-sample` in `BUILD_SOURCES`), `src/phmsa_kg/build.py`, `src/phmsa_kg/facts/rdf.py`, `src/phmsa_kg/load/neo4j_loader.py`, `ontology/phmsa-kg.ttl` and `ontology/shapes/core.ttl` (`kg:FinalOrder`, `kg:orderOutcome`, `kg:outcomeSource`, `kg:outcomeQuote`)
- Modify: `src/phmsa_kg/cli.py` (`phmsa-kg extract orders`, `phmsa-kg eval test5 [--sheet]`)
- Test: `tests/test_extract.py`, `tests/test_test5.py`

**Interfaces:**
- `quotes.locate(quote, text) -> Span | None`: matched ignoring case and runs of whitespace. It gives the first occurrence and how many there are. A quote that would run across a `[NAME]` token is refused. This is the one quote rule for orders, narratives and the judge.
- `OrderOutcomes(case, document, outcomes: list[Outcome])`, where `Outcome(alleged_violation, outcome: Literal["upheld", "withdrawn", "not decided"], quote)`.
- `orders.order_request(case, text, violations, prompt) -> dict`:
  - the system prompt, cached
  - the case's alleged violations (IRIs and citations as written), then the order's text
  - `output_config.format` with the schema; effort low, thinking off
  - `custom_id` is the case IRI
- `orders.check_outcomes(result, text, violations) -> (kept, dropped)`: an outcome for a violation the case doesn't list, or with a quote `locate` can't find, is dropped and logged. Each kept quote is checked with the scrub's `find_names`, and a candidate is counted for Task 19's privacy pass.
- `extract orders` runs `llm.batches.run_batch` under the purpose `order-outcomes`.
- `eval test5 --sheet` writes `labels.csv` with one row per alleged violation of the 30 cases: case, violation IRI, citation as written, and empty `outcome` and `where` (page or paragraph) columns. `eval test5` reports precision, recall and F1 per outcome, and writes `docs/evaluation/test-5-final-orders.md`.
- Into the graph, per Decision 4. The build reads only the labels file or the result cache, never the API.
  - A `kg:FinalOrder` with the IRI `id/case/{CPF}/order` for each order, from the manifest.
  - On each decided alleged violation: `kg:orderOutcome`, `kg:outcomeSource` (the order) and `kg:outcomeQuote`, in the named graph `graph/order-outcomes/…`, with PROV-O saying who decided the outcome: the maintainer's label, or the model run with its prompt version.
  - `kg:status` stays "alleged" (D22): the outcome is what the order decided, shown beside the allegation.
  - In Neo4j, the alleged violation gets `order_outcome` and `outcome_source`, and `cited_sections` (Task 5) counts outcomes.

- [ ] **Step 1: Write failing tests:**
  - `test_locate_ignores_case_and_whitespace`, `test_locate_counts_repeats`, `test_a_quote_across_a_name_token_is_refused`
  - `test_check_outcomes_drops_unknown_violations_and_missing_quotes`
  - `test_order_requests_follow_the_request_rules`: no sampling parameters, the system prompt cached, the schema set, the custom ID the case IRI
  - `test_a_stand_in_batch_runs_end_to_end`, through Task 3's stand-in batches
  - `test_f1_per_outcome`
  - `test_outcomes_reach_the_graph_beside_the_allegation`
  - `test_the_order_texts_are_verified` (Task 2's F17)
- [ ] **Step 2: Write the live test** `@llm test_one_order_live`. Cost: under $0.01.
- [ ] **Step 3: Run** them. Expected: an ImportError.
- [ ] **Step 4: Implement,** then `eval test5 --sheet`.
- [ ] **Step 5: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS.
- [ ] **Step 6: Commit:** "The extraction layer: quotes located in code, cached batch requests, and final-order outcomes with a blank sheet for hand labels".

---

### Task 13: Test 2 scaffolding: the narrative pilot, findings in the graph, and CQ7

**Needs:** nothing. The hand check is in Task 15.

The spec's [5.3.1](design-spec.md#531-the-optional-llm-layer) and D34, D36 and D40: a 200-narrative pilot spread across both systems and all 8 cause categories; the model's cause reading and findings of five types, each with a verbatim quote; macro-F1 against PHMSA's coded cause; and the read-all rule (read all 8,028 if at least 90% of the pilot's findings are correct).

**Files:**
- Create: `src/phmsa_kg/extract/narratives.py`, `src/phmsa_kg/extract/prompts/narrative-v1.md`
- Modify: `src/phmsa_kg/extract/schemas.py` (`NarrativeReading`)
- Create: `src/phmsa_kg/facts/findings.py`, `src/phmsa_kg/evaluation/test2.py`
- Create: `benchmark/narratives/pilot-sample.csv` (IRIs only), `benchmark/narratives/findings-check.csv` (generated)
- Modify: `src/phmsa_kg/build.py`, `src/phmsa_kg/load/neo4j_loader.py`, `ontology/phmsa-kg.ttl` and `ontology/shapes/core.ttl` (`kg:Finding`, its five types as a SKOS scheme, `kg:hasFinding`, `kg:quote`, `kg:start`, `kg:end`), `src/phmsa_kg/cli.py` (`phmsa-kg extract narratives --pilot|--all`, `phmsa-kg eval test2 [--sheet]`)
- Test: `tests/test_extract_narratives.py`, `tests/test_findings.py`

**Interfaces:**
- `pilot_sample(facts, narratives, size=200) -> list[str]`: stratified by cause category and file (`hl` or `gt`), in proportion, with at least 8 per category. Within a cell the order is the SHA-256 of the IRI, so a rerun picks the same narratives, and no model output plays a part.
- `narrative_request(iri, text, prompt) -> dict` takes only the IRI and the text, so nothing coded can reach the request. The enums list every category and sub-cause in the SKOS cause scheme. Effort low, thinking off.
- `NarrativeReading(incident, cause_category, cause_detail, findings: list[Finding(type, quote)])`, as in the spec's example.
- `check_reading(result, text, causes) -> (kept, dropped)`: the category and sub-cause must be a valid pair, the type one of the five, and the quote found by `quotes.locate`, which sets its offsets. A finding that fails the SHACL shapes is re-asked with the violation text, up to twice (D4), and then dropped and logged.
- `eval test2`:
  - macro-F1 of the cause category against the coded cause, which code joins only here
  - the share of narratives with at least one finding, and with a planner signal (`missed_by_inspection`, `prior_failure_here` or `contributing_condition`)
  - `--sheet` samples up to 120 findings for the hand check, 24 per type, in hash order: about one minute each, inside the 2-hour budget. The sheet has finding ID, incident IRI, type, quote, and empty `correct` and `note` columns.
  - from the filled sheet: the share correct, with its 95% interval, and the decision written to `data/narrative-decision.json`: read all, or stop
- Findings into the graph (`facts/findings.py`), only when `data/narrative-decision.json` says read all:
  - the named graph `graph/extraction/narrative-v1`, each finding with PROV-O for its run, model and prompt version
  - in Neo4j, `(:Incident)-[:HAS_FINDING]->(:Finding {iri, type, quote, start, end})`
  - Otherwise the pilot's findings stay in the cache and the test 2 report, and CQ7 is answered by `search_narratives` and by reading the one narrative a question is about (`narrative_evidence`).

- [ ] **Step 1: Write failing tests:**
  - `test_pilot_sample_is_stratified_and_repeatable`
  - `test_the_request_holds_only_the_narrative`
  - `test_invalid_cause_pairs_and_types_are_dropped`
  - `test_a_finding_that_fails_shacl_is_reasked_twice_then_dropped`
  - `test_macro_f1_on_a_toy_confusion_matrix`
  - `test_the_read_all_decision_from_a_filled_sheet`
  - `test_no_findings_reach_the_build_without_the_decision`, and `test_findings_reach_the_graph_with_provenance`
  - `test_a_stand_in_pilot_runs_end_to_end`
- [ ] **Step 2: Write the live test** `@llm test_three_narratives_live`. Cost: under $0.002.
- [ ] **Step 3: Run** them. Expected: an ImportError.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run** the focused tests, then the full suite, then `make demo-db`. Expected: PASS.
- [ ] **Step 6: Commit:** "The narrative pilot: a repeatable sample, findings with located quotes, scoring against the coded causes, and the read-all rule".

---

### Task 14: The test 7 judge, and the reports for tests 3 and 4

**Needs:** Decisions 5 and 6. The maintainer reviews the manufacturer table (1 hour, spec 6.4).

**Files:**
- Create: `src/phmsa_kg/evaluation/test7.py`, `src/phmsa_kg/evaluation/prompts/faithfulness-judge-v1.md`
- Create: `src/phmsa_kg/evaluation/test3.py`, `src/phmsa_kg/evaluation/test4.py`, plus the OWL check of Decision 6
- Create: `data/lookups/manufacturers.draft.csv` (a frozen copy of the draft, before the review), `docs/evaluation/test-3-names.md`, `docs/evaluation/test-4-significance.md`
- Modify: `src/phmsa_kg/cli.py` (`phmsa-kg eval test3|test4|test7 [--sheet]`)
- Test: `tests/test_judge.py`, `tests/test_names_eval.py`, `tests/test_significance_eval.py`

**Interfaces:**
- **Test 7, faithfulness:**
  - `judge_requests(briefs) -> dict`: one request per claim, holding the claim, its cited evidence items and the records behind their sources (`describe_record`). It returns `supported`, `partly` or `unsupported`, with a quote from the evidence that `quotes.locate` must find.
  - It runs on Haiku 5.5 (D11) in one batch under the purpose `judge`.
  - The score is the share of supported claims, per setup.
  - `eval test7 --sheet` samples 30 claims for the maintainer's spot check, stratified by verdict. The report gives the agreement between the judge and the maintainer. If it is poor, that is the evidence the spec asks for before trying a larger judge.
- **Test 3, name resolution:**
  - operators, per Decision 5
  - manufacturers: the draft (`manufacturers.draft.csv`) scored against the maintainer's reviewed table. Precision is the share of the draft's names the review kept; recall is the share of spellings that name a manufacturer and that the draft mapped. The review is the hand check.
- **Test 4, significance reasoning:** the SHACL-AF rule's agreement with PHMSA's flag on all 8,062 incidents (the build gate's number, and `verify`'s), and the OWL class per Decision 6.

- [ ] **Step 1: Write failing tests:**
  - `test_judge_requests_carry_the_claim_and_its_evidence`, `test_a_verdict_without_a_locatable_quote_is_unsupported`, `test_faithfulness_and_agreement_scores`
  - `test_operator_name_resolution_scores`, on tiny facts, with an ambiguous name
  - `test_manufacturer_scores_against_a_review`
  - `test_the_owl_check_matches_the_rule_on_tiny_facts`
  - `@data test_owl_check_on_every_incident`
- [ ] **Step 2: Write the live test** `@llm test_judge_one_claim`. Cost: under $0.001.
- [ ] **Step 3: Run** them. Expected: an ImportError.
- [ ] **Step 4: Implement,** freeze the draft table, and write the test 4 report. The test 3 report waits for the maintainer's review.
- [ ] **Step 5: Run** the focused tests, then the full suite. Expected: PASS.
- [ ] **Step 6: Commit:** "A faithfulness judge with a spot-check sheet, and the reports for name resolution and significance reasoning".

---

### Task 15: Live: the narrative pilot and the read-all decision; the final-order outcomes

**Needs:** the API key in `.env`, the Console limit set, and the maintainer's order labels from Task 12. The maintainer checks the pilot's findings: 2 hours.

**Files:**
- Create: `docs/evaluation/test-2-narratives.md`, `docs/evaluation/test-5-final-orders.md`, `data/narrative-decision.json`
- Modify: `benchmark/narratives/findings-check.csv` (filled), `README.md`, `ROADMAP.md`

- [ ] **Step 1: Check privacy:** `phmsa-kg snapshot check-privacy`. Expected: no e-mail address and no phone number, and every name candidate a reviewed keep. Stop otherwise.
- [ ] **Step 2: Run the live tests** of Tasks 3, 12 and 13: `.venv/bin/pytest -m llm tests/test_llm.py tests/test_extract.py tests/test_extract_narratives.py -q`. Expected: PASS, with a cache read seen, for under $0.02.
- [ ] **Step 3: Run the pilot:** `phmsa-kg extract narratives --pilot`. Estimate under $0.05; ceiling $0.25. Then `phmsa-kg costs`.
- [ ] **Step 4: Hand check:** `eval test2 --sheet`. The maintainer fills `findings-check.csv` (2 hours), then `eval test2` writes the report and the decision.
- [ ] **Step 5: Only if the decision is "read all":** `extract narratives --all` (estimate $1.00–1.70, ceiling $3.00), then `make demo-db`. The findings are in both stores and the gates pass.
- [ ] **Step 6: Final orders:** `phmsa-kg extract orders` (estimate about $0.02, ceiling $0.25), then `eval test5`.
- [ ] **Step 7: Commit:** "Test 2: the narrative pilot and the read-all decision; test 5: final-order outcomes".

---

### Task 16: Live: briefs from both agent setups, and test 7

**Needs:** the API key. The maintainer spot-checks claims: 1 hour.

- [ ] **Step 1: Run the live tests** of Tasks 8, 9 and 14. Expected: PASS, each under its cost bound.
- [ ] **Step 2: Write the briefs:** CQ8 for 10 state and system pairs, chosen as the pairs with the most scored units in the latest saved assessments, each with both setups: 20 briefs. Estimate about $0.60; the `investigation` ceiling is $4.00. Each is saved as an investigation and in its build's `briefs/`. Note each one's latency and cost from its trace.
- [ ] **Step 3: Judge them:** `eval test7` (estimate about $0.10, ceiling $0.50), then `eval test7 --sheet`. The maintainer fills the 30-claim spot-check sheet (1 hour), and `eval test7` writes `docs/evaluation/test-7-faithfulness.md`.
- [ ] **Step 4: Use the app** once with a live question, and note what it took.
- [ ] **Step 5: Commit:** "Test 7: briefs from the single agent and the multi-agent system, judged claim by claim and spot-checked by hand".

---

### Task 17: Live: test 6

**Needs:** the API key, and the questions reviewed (Task 11).

- [ ] **Step 1: Check the pin:** `phmsa-kg eval qa --setup vector --subset dev --dry-run`. It refuses if Neo4j doesn't hold the pinned build. Re-pin and re-review if it doesn't.
- [ ] **Step 2: Development runs:** first Task 11's live test, then the 16-question subset with each setup (about $0.25 a round). Fix prompts only from what these show, and record each prompt version.
- [ ] **Step 3: Full runs:** all 80 questions with each setup (estimate about $1.40), twice, so the report can show how far a rerun moves. The `qa` ceiling is $6.00.
- [ ] **Step 4: Report:** `docs/evaluation/test-6-questions.md`, with accuracy per setup and per CQ, cost and latency per question, and the questions each setup missed. Does the graph-based setup win, as the spec expects? The report says so either way.
- [ ] **Step 5: Commit:** "Test 6: plain vector search, the single agent and the multi-agent system on 80 questions".

---

### Task 18: GraphDB live

**Needs:** the license key at `secrets/graphdb.license`, and `GRAPHDB_ADMIN_PASSWORD` and `GRAPHDB_READER_PASSWORD` in `.env`.

Plan 2d's Task 11 wrote the loader, the security setup and the reader user, and they have never run against a live GraphDB.

- [ ] **Step 1: Before pulling,** confirm the image tag `ontotext/graphdb:11.5.2` exists, and check the free disk: the image is large, and Docker Desktop has wedged on a full disk. Stop Neo4j's memory-heavy jobs while GraphDB starts.
- [ ] **Step 2: Load:** `make up`, then `make build`. Expected: GraphDB set up, every GraphDB-flagged graph loaded (no `answer-key`, no annual reports), and the per-graph counts reconciled with `graphs.json`.
- [ ] **Step 3: Run** `pytest -m graphdb`: the plan 2d tests, `test_rules_tools_agree_on_both_stores` (Task 6), `test_graphdb_mcp_answers_the_reader_and_refuses_updates` (Task 7), and a new `test_cq1_parity`: CQ1 gives the same rows from GraphDB and rdflib.
- [ ] **Step 4: Check `/mcp`** (spec Q3): it answers the reader in the Free edition, and its SPARQL tool refuses an update. Set Claude Desktop up per `docs/mcp-clients.md`, and ask it one question of each store. Record the result in the architecture's Q3 row, and change "Free edition: to confirm" in Figure 1.
- [ ] **Step 5: Run** the full suite, then `make demo-db`. Expected: PASS.
- [ ] **Step 6: Commit:** "GraphDB live: the rules graph loaded and reconciled, read by a read-only user, and its MCP endpoint checked".

---

### Task 19: Release

**Needs:** the maintainer's approvals: publishing `data-2026-11`, Decisions 7–9, and the tag.

**Files:**
- Create: `docs/evaluation/deployment-comparison.md`, `docs/evaluation/costs.md` (`phmsa-kg costs --write`), `docs/release-notes/1.0.md`
- Modify: `docs/evaluation/test-1-backtest.md` (regenerated on the release build with `backtest --report`), `docs/evaluation/test-3-names.md`
- Modify: `docs/architecture/architecture.md` (as built: the tool list, chunks, the answer-key graph, memory, and v1.0), `README.md`, `ROADMAP.md`, `data/README.md`, `pyproject.toml` (version 1.0.0)
- Modify: `tests/test_snapshot_scrub.py` (the placeholder surname, from the final review)

- [ ] **Step 1: The release build:** `make demo-db` on a clean checkout of `release-1`. `make verify` passes, the build is added to `data/build/keep.txt`, and its ID goes into every report.
- [ ] **Step 2: The reports:** all seven in `docs/evaluation/`, each naming its build, prompt versions and model. `test-3-names.md` gets its manufacturer half from the maintainer's reviewed table. The README's results section links every report.
- [ ] **Step 3: The deployment comparison,** per Decision 7: the local deployment as measured (build time and memory, disk per build, query and tool latency from the traces, LLM spend, setup steps), beside a hosted one (cost, limits on nodes and relationships against this graph's counts, GDS availability, MCP access, security, privacy and operations).
- [ ] **Step 4: The privacy pass,** counts only, never printing a match:
  - `snapshot check-privacy` on the installed snapshot
  - the release zip lists only files in `data/SHA256SUMS` (the deferred release finding)
  - the committed `benchmark/` sheets and `docs/evaluation/` quotes hold no e-mail address, no phone number and no unreviewed name candidate
  - swap the placeholder surname in `tests/test_snapshot_scrub.py` for an invented one
- [ ] **Step 5: The documentation pass:** `data/README.md` on file names; the README's commands (`make lock`, `typecheck`, `test-fast`, `app`, `eval`, `mcp`), the MCP client page, and the costs; the ROADMAP's boxes; the release notes, with what 1.0 holds, the seven results in a line each, what is pending, and the known limits.
- [ ] **Step 6: Run** the full suite and the docs test. Expected: PASS.
- [ ] **Step 7: Commit:** "Release 1.0: seven test reports, the deployment comparison, costs, and the release notes".
- [ ] **Step 8: The maintainer's steps,** in order: publish `data-2026-11` (`gh release create`), act on Decision 8, tag `v1.0.0`, and publish the release with its notes.

---

## The maintainer's steps

1. **After Task 1:** read architecture v0.3 and approve it. (The two figures were redrawn with the v0.3 labels on Nov 15.)
2. **Answer the [decisions](#decisions-for-the-maintainer)** before the task that needs each: Decision 1 before Task 4, 2 before Task 7, 3 before Task 11, 4 before Task 12, 5 and 6 before Task 14, 7 and 8 before Task 19, and 9 by Dec 1.
3. **After Task 3:** set a $30 spend limit in the Claude Console for the key's workspace. When the key arrives, put it in `.env` as `ANTHROPIC_API_KEY`, never in a committed file.
4. **After Task 11:** review the 80 questions and mark each keep, fix or drop (1–2 hours).
5. **After Task 12, before Task 15:** label the 30 final orders in `benchmark/final-orders/labels.csv` (2–3 hours).
6. **In Task 14:** review `data/lookups/manufacturers.csv` (1 hour).
7. **In Task 15:** check the pilot's findings in `findings-check.csv` (2 hours), and confirm the read-all decision.
8. **In Task 16:** spot-check 30 claims (1 hour).
9. **When the license arrives:** put it at `secrets/graphdb.license`, and set both GraphDB passwords in `.env` (Task 18).
10. **In Task 19:** approve publishing `data-2026-11`, carry out Decision 8, and approve the `v1.0.0` tag and release. Every push is yours.

## Not in this plan

- the stretch and later items of the roadmap: more CFR parts (193, 199, 194 and 190), gas distribution incidents, incremental loads, ownership history, and Wikidata enrichment
- a hosted deployment: Release 1.0 only compares one in writing
- a new data snapshot, OCR of scanned orders, and reading all 1,608 orders
- a larger model for any role (D11), unless a test shows Haiku 5.5 falling short
- the beta task-budget feature for specialists: the step and tool-call caps cover it
- an RDF export of investigations to GraphDB (the architecture calls it optional)
- Neo4j's `gds-agent` MCP server, and hosted tracing such as LangSmith
- the won't-fix findings listed in Task 2

## Settled in this plan, with the evidence

These looked like open choices, but the repository settles them:
- **The domain server speaks stdio.** The architecture's deployment table says "Python process (stdio for local clients)", started by the orchestrator or an MCP client, and stdio opens no port.
- **The app runs with `make app` on `127.0.0.1:8501`.** The architecture's layout names `make app` and the Streamlit port, and the spec binds every service to localhost. Docker isn't used for the app: memory is the tight resource.
- **The judge is Claude Haiku 5.5.** D11 covers every role, and the architecture allows a larger model only when a test shows Haiku falling short. The spot check measures that.
- **The sample sizes:** 30 orders (the snapshot holds 30, and 5 minutes each fits 2–3 hours); 120 findings for the pilot's hand check (about a minute each, in 2 hours); 30 claims for test 7's spot check (1 hour).
- **The usage log and the result cache are shared by every checkout,** through git's common directory. Otherwise the guard sees only one worktree's spend.
- **The free-form SPARQL fallback is a domain tool over the rules graphs.** The spec's Q3 and R9 name it, and rdflib holds the 37,000-triple rules graphs in about 40 MB, where all of GraphDB's graphs would take about 450 MB.
- **The domain server has more than the spec's 15 tools.** The contracts are a minimum. The single agent already uses `operator_profile`, `enforcement_history` and `operator_community`, agents need `find_operator` to resolve a company's name, the app needs `describe_record`, and Q3's fallback is `sparql`.
- **The official Neo4j server lives in a virtual environment of its own,** so its dependencies never touch the project's lock or CI.
- **Pilot findings reach the graph only if the read-all bar is met:** the correctness attribute says bad model output never reaches a store.

## Decisions for the maintainer

Decisions 1–8 were made on 2026-11-14; decision 9 waits for Dec 1.

**1. The embedding runtime (D16), before Task 4.** The spec leaves the model and chunking to the builder ("for example BAAI/bge-small-en-v1.5"), and D16 agrees it is local. What it doesn't settle is the runtime, which decides disk and memory use.
- **(a) fastembed, with BAAI/bge-small-en-v1.5 as ONNX:** about 0.1 GB for the runtime and 0.1 GB for the model, no torch, and fast enough on the M2's CPU (about 13,000 chunks in a couple of minutes).
- **(b) sentence-transformers, with the same model on torch:** the reference implementation, but about 1 GB of disk for torch, on a machine that has had 1 GB free.
- **(c) No embeddings:** keyword search for `search_narratives` and the baseline. It breaks D16 and the spec's "plain vector search" baseline.

*Recommendation: (a).* It fits the disk, the model is the one the spec names, and `build.json` records the exact model and revision for reproducibility.

**Decided by the maintainer on 2026-11-14: (a).**

**2. How Claude Desktop reaches GraphDB's MCP endpoint, before Task 7.** GraphDB serves MCP over HTTP at `/mcp`, and with security on, a client has to log in. A stdio client such as Claude Desktop needs something in between.
- **(a) A small stdio proxy in this repository, `phmsa-kg mcp graphdb`:** it uses the MCP SDK's HTTP client, logs in as the reader with the password from `.env`, and forwards GraphDB's own tools. About 60 lines, no new runtime.
- **(b) The Node bridge `mcp-remote`,** with the reader's credentials in a header: no code, but Node must be installed, and the password sits in Claude Desktop's config file.
- **(c) No GraphDB MCP in Claude Desktop:** it uses the domain server's `sparql` tool, which already logs in as the reader. G6 is met only through the domain server.

*Recommendation: (a).* It keeps the password out of every client config, it adds no runtime, and Claude Desktop sees GraphDB's own tools, as G6 asks.

**Decided by the maintainer on 2026-11-14: (a).**

**3. How test 6 scores an answer, before Task 11.** The spec asks for accuracy against gold answers, but doesn't say how a free-text answer is compared with gold rows.
- **(a) Structured answers compared in code:** every setup returns Task 8's `AnswerResult`, and each question kind has a rule. Lists score F1 over IRIs or values; numbers match within 1% (exactly for counts); yes or no matches exactly; rankings score overlap of the top k. Deterministic and free.
- **(b) A model judge** comparing a free-text answer with the gold rows: it handles any wording, but adds cost and noise.
- **(c) Grading by hand:** 240 answers per run don't fit the hand-check budget.

*Recommendation: (a).* The questions are drafted from gold queries with definite answers, so code can grade them, and the comparison between setups then carries no judge's noise.

**Decided by the maintainer on 2026-11-14: (a).**

**4. Where final-order outcomes in the graph come from, before Task 12.** Spec 5.3.1 has the model read the outcomes. But the maintainer hand-labels every one of the 30 orders for test 5 anyway.
- **(a) The model's readings,** marked model-derived, with test 5's scores beside them.
- **(b) The maintainer's labels,** marked as hand-labeled from the order. The model's readings are scored in test 5 only.
- **(c) The model's readings, only if test 5's F1 reaches a bar** such as 0.9.

*Recommendation: (b).* All 30 orders are checked by hand, so the graph can carry checked facts. That is the surest way never to show a withdrawn allegation as upheld. Reading all 1,608 orders with the model stays future work, gated on test 5's scores.

**Decided by the maintainer on 2026-11-14: (b).**

**5. What test 3 measures for operators, before Task 14.** Operators are joined by PHMSA operator ID, so a name-resolution score measured against those same IDs would trivially be 100%.
- **(a) Name lookup against IDs:** every name as written in incidents, cases and annual reports goes through `find_operator`, the tool agents use. Recall is the share that return the right ID, and precision the share of returned IDs that are right. It measures what a planner typing a company's name gets.
- **(b) The ID join rates and alias counts only:** already in the build report.
- **(c) A hand-labeled sample of name variants:** it uses hand-check time the budget doesn't have.

*Recommendation: (a).* It is automatic and free, and it scores the path a real question takes.

**Decided by the maintainer on 2026-11-14: (a).**

**6. How test 4 checks the OWL class, before Task 14.** The spec checks both the SHACL-AF rule (8,062 of 8,062 today) and the OWL class `kg:SignificantIncident` against PHMSA's flag. Today the OWL class is only checked to use the rules' thresholds. GraphDB's `rdfsplus-optimized` ruleset doesn't reason over datatype restrictions.
- **(a) A small evaluator in code** of the five constructs the class uses (intersection, union, `someValuesFrom` with numeric facets, `hasValue`), run over every incident in the `phmsa-incidents` graph: no new dependency, and it tests the OWL text itself.
- **(b) A reasoner (owlready2 with HermiT):** a real reasoner, but it needs Java and a lot of memory for 8,062 incidents.
- **(c) Protégé by hand,** on about 20 incidents: real but small, and it takes time from the hand-check budget.

*Recommendation: (a), with (c) on five incidents as a demonstration if there is time.*

**Decided by the maintainer on 2026-11-14: (a), with (c) as a demonstration if there is time.**

**7. How far the deployment comparison goes, before Task 19.**
- **(a) Written:** the local deployment as measured, beside a hosted one from documentation and pricing (Neo4j AuraDB with Aura Graph Analytics, and a hosted GraphDB), with no account opened.
- **(b) Written, plus a measured trial on AuraDB Free:** the graph's 118,966 nodes and 163,239 relationships are likely under its limits (to be checked), and the data is public. It takes about half a day, and an account.
- **(c) A full hosted run of both stores and the agents:** a hosted service, which the maintainer has ruled out.

*Recommendation: (a).* The spec asks for a comparison, not a deployment, and the local numbers are measured either way.

**Decided by the maintainer on 2026-11-14: (a).**

**8. Going public, before Task 19.** The repository is private until the first version works. On Nov 14 the history was rewritten with the maintainer's approval, so no commit holds the real name that plan 2d removed from the files (the pre-rewrite heads stay only as local backup refs, never pushed).
- **(a) Make the repository public with Release 1.0,** after Task 19's privacy pass.
- **(b) Stay private for 1.0,** and decide later.

*Recommendation: (a).* The spec's results are meant to be published, and the privacy pass covers what remains.

**Decided by the maintainer on 2026-11-14: (a).**

**9. If the GraphDB license hasn't arrived by Dec 1.**
- **(a) Hold the release** until it arrives and Task 18 has run.
- **(b) Release on Dec 7** with rdflib answering every SPARQL question and Claude Desktop using the domain server for the rules graph, the GraphDB tests reported as pending, and Task 18 shipped as 1.0.1.
- **(c) Drop GraphDB from 1.0.**

*Recommendation: (b).* Every test and every answer works without GraphDB, the release notes say exactly what is pending, and GraphDB stays in the design, as the maintainer wants.

**Open: to be decided on Dec 1 if the license hasn't arrived.**
