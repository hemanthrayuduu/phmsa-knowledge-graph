# Test 6: the 80 competency questions

Build `all-20261201T000822Z`, model `claude-haiku-5-5`. The 80 questions are in `benchmark/qa/questions.jsonl`, all reviewed and kept by the maintainer, and their gold answers are pinned in `benchmark/qa/gold.json`. The agents answered every question twice and the baselines once. The result files are in `benchmark/qa/results/`.

## What the test compares

- **Vector search:** the question is embedded, the 8 nearest narrative and rule chunks are retrieved, and one call answers from them alone. No graph, no tools.
- **Hybrid search:** a fairer text baseline, added after the first runs to check that vector search wasn't a straw man.
  - A BM25 keyword search and the vector search each rank 20 chunks, and reciprocal rank fusion merges them. The top 8 go to one call, as for vector search.
  - Each chunk is headed by its document: an incident's report number, system, operator, operator ID, date and state, or a rule's section, title and paragraph. The keyword search indexes the header, and the model reads it.
  - The same facts are also given as separate values, so the citation check can match a report number, a date or an operator ID.
- **Single agent:** one agent with every domain tool: the graph, the rules, the rankings and the analytics.
- **Multi-agent:** a supervisor, three specialists and a writer, over the same tools.

**How answers are scored:**
- Every setup's answer goes through the same citation check. A claim, or the structured answer itself, that its cited evidence doesn't show is removed, and a removed answer scores 0.
- Code scores each answer from 0 to 1 against its gold; no model judges (`evaluation/scoring.py`):
  - a list scores its F1;
  - a ranking scores the overlap of its top k (the order inside the top k isn't scored);
  - a count must match exactly, and a rate must be within 1%;
  - a yes or no must match exactly.
- Accuracy is the mean over the 80 questions.

## Results

| Setup | Accuracy, run 1 | Accuracy, run 2 | Cost per run | Median time per question | Empty answers per run | Errors |
|---|---|---|---|---|---|---|
| vector | 0.013 | | $0.09 | 5 s | 78 | 0 |
| hybrid | 0.046 | | $0.10 | 5 s | 75 | 0 |
| single | 0.917 | 0.930 | $0.34 | 22 s | 5, 4 | 0 |
| multi | 0.910 | 0.912 | $0.35 | 28 s | 6, 6 | 0 |

An answer is empty when the setup gave none or the citation check removed it. Either way it scores 0. Between their two runs, 6 of the single agent's answers and 8 of the multi-agent system's scored differently.

### By competency question

The agents' columns are the means of their two runs.

| CQ | vector | hybrid | single | multi |
|---|---|---|---|---|
| CQ1: rules and cross-references | 0.11 | 0.37 | 1.00 | 0.94 |
| CQ2: significance of one incident | 0.00 | 0.00 | 0.80 | 0.75 |
| CQ3: rules cited for a cause | 0.00 | 0.00 | 1.00 | 1.00 |
| CQ4: rates and counts by decade, material, manufacturer | 0.00 | 0.00 | 0.85 | 0.88 |
| CQ5: failure-cause communities | 0.00 | 0.00 | 0.84 | 0.92 |
| CQ6: look-alike companies | 0.00 | 0.00 | 1.00 | 0.80 |
| CQ7: the coded cause of one incident (narratives) | 0.00 | 0.00 | 0.90 | 1.00 |
| CQ8: inspection ranking | 0.00 | 0.00 | 1.00 | 1.00 |

## What it shows

**Both agents answer about nine questions in ten.** The single agent scores 0.92 and the multi-agent system 0.91, which is within their run-to-run spread. The multi-agent system costs about the same, and takes 6 seconds more per question.

**Where each still loses points:**
- **CQ2, both agents:** the agents sometimes give no answer to "was this incident significant?".
- **CQ6, the multi-agent system:** it sometimes loses a "no" to "is X among Y's look-alikes?". The likely reason: its writer sees only the evidence, which names the look-alikes but not X, so a claim that names X's operator ID fails the check.
- **Every miss on these two CQs is an empty yes/no answer**, never a wrong one.

**Text retrieval answers almost nothing, even when it finds the right record.**
- **Finding the record:** for the 20 CQ2 and CQ7 questions, each about one named incident, plain vector search had that incident's narrative among its 20 nearest chunks only twice. The hybrid search found it all 20 times, and did better on the rule questions (CQ1: 0.37 against 0.11). It still scores only 0.05 overall.
- **Why the answers still fail:** the answers aren't in the text.
  - A narrative doesn't say whether PHMSA counts the incident as significant (CQ2), or which cause it coded (CQ7).
  - The other questions need counting, rates or rankings across many records (CQ3 to CQ6, CQ8), which no 8 chunks can hold.
  - In the questions checked by hand, the model then said its chunks don't answer and gave no answer.
- **One more limit:** the citation check takes a figure only from a value, never from inside a sentence, so a number read from a chunk's text is removed. That rule is the same for every setup.

Graph-style questions need the graph, not better retrieval.

**The scores are optimistic.** The three fixes below were made after seeing the first results on these same 80 questions. Each fix is general: one CQ's wording, one prompt and one rule of the check, with no per-question change. A fresh set of questions measures them more fairly: on [32 new ones](test-6-fresh.md), the single agent scored 0.87 and the multi-agent system 0.81.

## What changed after the first runs

The first runs, on 2026-12-01, scored as follows:

| Setup | Accuracy | Cost | Median time | Empty answers |
|---|---|---|---|---|
| vector | 0.013 | $0.09 | 5 s | 78 |
| single | 0.792 | $0.37 | 26 s | 8 |
| multi | 0.678 | $0.70 | 57 s | 18 |

Three fixes followed, on 2026-12-02.

1. **CQ7 asks for the specific cause.**
   - **The problem:** the old wording was "What cause is coded for the incident …? Answer with the cause label". All 9 of the single agent's CQ7 misses named the right cause one level up: the category (EQUIPMENT FAILURE) instead of the sub-cause the incident is coded with (PUMP OR PUMP-RELATED EQUIPMENT).
   - **The fix:** the 10 questions now ask for the one specific cause label, the sub-cause, not its broader category. Every incident is coded at that level, and the gold answers didn't change.
   - **Review:** the maintainer re-checked and kept all 10.
   - **Effect:** the single agent's CQ7 rose from 0.20 to 0.90 on the next run.
2. **The supervisor knows the specialists' tools (prompt `supervisor-v2`).**
   - **The problem:** the multi-agent supervisor planned without knowing which tools exist. It wrote tasks as hand computations, such as "count the incidents, sum the mileage, use a Cypher query if no tool covers it". The graph analyst followed them, running 6 to 21 Cypher queries where one call to `incident_rates`, `incident_counts` or `cited_sections` was enough. It also sent every CQ3 question to the graph analyst, which doesn't hold `cited_sections`.
   - **The fix:** the new prompt lists each specialist's tools. It asks for tasks that name the tool, and say what to find, not how to compute it.
   - **Effect:** CQ3 went from 0.38 to 1.00 and CQ4 from 0.47 to about 0.9. The multi-agent system's cost and time halved.
3. **The citation check stops reading labels as figures.**
   - **The problem:** a true claim such as "the pre-1940 decade row shows 57 incidents" failed with "the number 1940 is in none of the values". An evidence ID written in a claim, "(E1)", was read as the number 1. Whether an answer survived depended on whether the writer happened to mention the decade or the ID. So two identical runs differed by up to 0.14: the multi-agent system scored 0.910 and then 0.771 on the same code.
   - **The fix:** a label that the cited evidence holds as a string, like "pre-1940", written whole, and an evidence ID are no longer figures. A label the evidence doesn't hold, and a wrong figure beside a label, still fail.
   - **Effect:** two runs now differ by about 0.01.

**One change was tried and reverted.** The multi-agent writer was given the specialists' notes, as the single agent's writer gets the investigator's. On one full run it scored 0.808, against 0.910 without the notes, so it was reverted. That run came before the check fix, when identical runs could differ by 0.14, so it doesn't show that notes hurt. It doesn't show they help either. The writer still sees only the question and the evidence, as designed.

## Reproduce

```
phmsa-kg eval qa --setup vector --subset full
phmsa-kg eval qa --setup hybrid --subset full
phmsa-kg eval qa --setup single --subset full
phmsa-kg eval qa --setup multi --subset full
```

**The final result files:**
- `vector-20261203T005154Z.jsonl`
- `hybrid-20261203T005832Z.jsonl`
- `single-20261202T233124Z.jsonl` and `single-20261203T001249Z.jsonl`
- `multi-20261202T233128Z.jsonl` and `multi-20261203T001254Z.jsonl`

**The earlier runs:**
- **The first runs:** `vector-20261201T022949Z.jsonl`, `single-20261201T023648Z.jsonl` and `multi-20261201T031427Z.jsonl`.
- **The first hybrid run:** `hybrid-20261202T051622Z.jsonl`.
- **Supervisor v2 before the check fix:** `multi-20261202T151608Z.jsonl` and `multi-20261202T194950Z.jsonl`.
- **The writer with notes:** `multi-20261202T175250Z.jsonl`.
- **The single agent with the new CQ7 wording, before the check fix:** `single-20261202T152007Z.jsonl`.
- **The dev subsets:** the files with 16 lines.
