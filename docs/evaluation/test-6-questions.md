# Test 6: the 80 competency questions

Build `all-20261201T000822Z`, model `claude-haiku-5-5`, the 80 questions in `benchmark/qa/questions.jsonl` (all reviewed and kept by the maintainer) with gold answers pinned in `benchmark/qa/gold.json`. Each setup answered every question once; the result files are in `benchmark/qa/results/`.

## What the test compares

- **Vector search:** the question is embedded, the 8 nearest narrative and rule chunks are retrieved, and one call answers from them alone: no graph, no tools.
- **Hybrid search:** a fairer text baseline, added after the first three runs to check that vector search wasn't a straw man. A BM25 keyword search and the vector search each rank 20 chunks, and reciprocal rank fusion merges them; the top 8 go to one call, as for vector search. Each chunk is headed by its document: an incident's report number, system, operator, operator ID, date and state, or a rule's section, title and paragraph. The keyword search indexes the header, and the model reads it. The same facts are also given as separate values, so the citation check can match a report number, a date or an operator ID.
- **Single agent:** one agent with every domain tool (the graph, the rules, the rankings and analytics).
- **Multi-agent:** a supervisor, three specialists and a writer, over the same tools.

Every setup's answer goes through the same citation check: a claim, or the structured answer itself, that its cited evidence doesn't show is removed. A removed answer scores 0. Code scores each answer from 0 to 1 against its gold, and no model judges (`evaluation/scoring.py`): F1 for a list, the overlap of the top k for a ranking (the order inside the top k isn't scored), an exact match for a count and within 1% for a rate, and an exact match for yes or no. Accuracy is the mean over the 80 questions.

## Results

| Setup | Accuracy | Cost | Median time per question | Empty answers | Errors |
|---|---|---|---|---|---|
| vector | 0.013 | $0.09 | 5 s | 78 | 0 |
| hybrid | 0.033 | $0.10 | 5 s | 76 | 0 |
| single | 0.792 | $0.37 | 26 s | 8 | 0 |
| multi | 0.678 | $0.70 | 57 s | 18 | 0 |

An answer is empty when the setup gave none or the citation check removed it; either way it scores 0.

### By competency question

| CQ | vector | hybrid | single | multi |
|---|---|---|---|---|
| CQ1: rules and cross-references | 0.11 | 0.27 | 1.00 | 0.90 |
| CQ2: significance of one incident | 0.00 | 0.00 | 0.70 | 0.60 |
| CQ3: rules cited for a cause | 0.00 | 0.00 | 0.90 | 0.38 |
| CQ4: rates and counts by decade, material, manufacturer | 0.00 | 0.00 | 0.77 | 0.47 |
| CQ5: failure-cause communities | 0.00 | 0.00 | 0.77 | 0.68 |
| CQ6: look-alike companies | 0.00 | 0.00 | 1.00 | 1.00 |
| CQ7: the coded cause of one incident (narratives) | 0.00 | 0.00 | 0.20 | 0.40 |
| CQ8: inspection ranking | 0.00 | 0.00 | 1.00 | 1.00 |

## What it shows

- **The single agent is the most accurate (0.79)**, perfect on the rules, look-alike and ranking questions, and weakest on CQ7 (the coded cause of one incident), where it has to find and read one narrative.
- **The multi-agent system is less accurate (0.68) at twice the cost and time.** It loses more answers to the citation check (18 against 8): splitting the work across agents loses some of the evidence a final answer needs, chiefly on CQ3 and CQ4. On the 16-question development subset it had scored higher, so a subset that small misleads.
- **Text retrieval answers almost nothing, even when it finds the right record.** Plain vector search (0.01) can't find a record by its ID: for the 20 CQ2 and CQ7 questions, each about one named incident, that incident's narrative was among its 20 nearest chunks only twice. The hybrid search finds it for all 20, and does better on the rule questions (CQ1: 0.27 against 0.11), but scores only 0.03 overall.
- **Why the hybrid baseline still fails:** the answers aren't in the text. A narrative doesn't say whether PHMSA counts the incident as significant (CQ2) or which cause it coded (CQ7). The other questions need counting, rates or rankings across many records (CQ3 to CQ6, CQ8), which no 8 chunks can hold. In the questions checked by hand, the model then said its chunks don't answer and gave no answer. The citation check also takes a figure only from a value, never from inside a sentence, so a number read from a chunk's text is removed. That rule is the same for every setup. Graph-style questions need the graph, not better retrieval.
- One run per setup and no significance test: small differences between setups shouldn't be over-read.

## Reproduce

```
phmsa-kg eval qa --setup vector --subset full
phmsa-kg eval qa --setup hybrid --subset full
phmsa-kg eval qa --setup single --subset full
phmsa-kg eval qa --setup multi --subset full
```

Result files: `vector-20261201T022949Z.jsonl`, `hybrid-20261202T051622Z.jsonl`, `single-20261201T023648Z.jsonl`, `multi-20261201T031427Z.jsonl`.
