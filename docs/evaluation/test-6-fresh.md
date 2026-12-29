# Test 6 again: 40 fresh questions

Build `all-20261201T000822Z`, model `claude-haiku-5-5`, run on 2026-12-27 and 2026-12-29. The questions, gold answers and scoring rule are in `benchmark/qa_fresh/`.

[Test 6](test-6-questions.md) scored the agents on 80 questions that had also been used to find and fix their weaknesses, so its scores are optimistic. This test asks 40 new questions. The questions, answers, scoring rule, prompts, tools, models and code were fixed before the first run, and nothing was changed after it.

## Results

**The 32 standard questions**, four for each of CQ1 to CQ8, beside the 80 old ones:

| Setup | Old 80 | Fresh 32 | Fresh 32, refused questions as 0 |
|---|---|---|---|
| single | 0.92 | **0.87** | 0.78 |
| multi | 0.91 | **0.81** | 0.69 |
| hybrid | 0.05 | **0.00** | 0.00 |
| vector | 0.01 | **0.05** | 0.03 |

**The 8 hard questions**, which have no older score to compare with:

| Setup | Hard 8 | Hard 8, refused questions as 0 | Hard 8, by the written rule |
|---|---|---|---|
| single | **0.63** | 0.38 | 0.88 |
| multi | **0.69** | 0.69 | 0.75 |
| hybrid | **0.00** | 0.00 | 0.25 |
| vector | **0.00** | 0.00 | 0.25 |

The bold columns are what the frozen code gives once every question was answered. The other two columns are there because two things went wrong, and both are explained next.

### 20 questions were refused and asked again

On 2026-12-27 the API account reached its monthly spending limit partway through, and the service refused 20 questions, 5 for each setup. The limit was raised, and those 20 were asked again on 2026-12-29 with the same frozen setups.

**This departs from the rule set before the run**, which says that a question ending in an error scores 0. The "refused questions as 0" columns follow that rule. The bold columns don't, because the refusals came from a billing limit and say nothing about the setups. No refused question had given an answer. The refused lines are kept in `results/refused/2026-12-27.jsonl`.

### The scoring code has a mistake

It affects only the hard questions. The written rule gives credit for leaving the result empty when the data can't answer, and none when the citation check had to remove an answer. When a setup leaves a number empty, the check also writes a line about it, and the code (`_left_empty` in `fresh.py`) takes that line for a removed answer.

| Setup | Question | Score by the code | Score by the written rule |
|---|---|---|---|
| single | both unanswerable questions | 0 | 1 |
| multi | one ambiguous name | 0.5 | 1 |
| hybrid, vector | both unanswerable questions | 0 | 1 |

The mistake was found after the run, so the code is left as it was, and both figures are shown. By the written rule, the single agent is ahead on the hard questions instead of behind.

## By type of question

These are the frozen code's scores, with every question answered.

| Type | Questions | single | multi | hybrid | vector |
|---|---|---|---|---|---|
| CQ1: rules and cross-references | 4 | 1.00 | 1.00 | 0.00 | 0.13 |
| CQ2: significance of one incident | 4 | 0.75 | 0.50 | 0.00 | 0.00 |
| CQ3: rules cited for a cause | 4 | 0.75 | 1.00 | 0.00 | 0.00 |
| CQ4: rates and counts | 4 | 0.50 | 0.50 | 0.00 | 0.00 |
| CQ5: failure-cause communities | 4 | 0.95 | 0.75 | 0.00 | 0.25 |
| CQ6: look-alike companies | 4 | 1.00 | 1.00 | 0.00 | 0.00 |
| CQ7: the coded cause of one incident | 4 | 1.00 | 0.75 | 0.00 | 0.00 |
| CQ8: inspection ranking | 4 | 1.00 | 1.00 | 0.00 | 0.00 |
| Hard: joins three sources | 4 | 0.75 | 0.50 | 0.00 | 0.00 |
| Hard: the data can't answer | 2 | 0.00 (1.00 by the written rule) | 1.00 | 0.00 (1.00) | 0.00 (1.00) |
| Hard: an ambiguous operator name | 2 | 1.00 | 0.75 (1.00 by the written rule) | 0.00 | 0.00 |

| Setup | Cost of the run | Median time per question | Empty results, of 40 |
|---|---|---|---|
| single | $0.25 | 25 s | 7 |
| multi | $0.23 | 27 s | 12 |
| hybrid | $0.05 | 5 s | 39 |
| vector | $0.04 | 5 s | 38 |

An empty result is right for the four unanswerable and ambiguous questions. Where an answer existed, the single agent's result was empty 3 times and the multi-agent system's 8 times.

## What it shows

- **The agents score lower on new questions.** The single agent goes from 0.92 to 0.87 and the multi-agent system from 0.91 to 0.81. That is what an optimistic first score would lead you to expect. But 32 questions are few: resampling them gives a 95% range of 0.74 to 0.97 for the single agent and 0.66 to 0.94 for the multi-agent system. Both old scores are inside those ranges, so the drop could also be chance.
- **The single agent is at least as good as the multi-agent system.** Its lead on the standard questions, 0.06, is about two questions. This run gives no reason to prefer the more complex setup.
- **Text search still can't answer these questions.** Vector search's two scores are one half-right list and one yes-or-no question. Its 0.25 on the hard set by the written rule only means that a setup which never answers is right when there is no answer.
- **The agents mostly lose by not answering.** They gave no wrong fact as an answer. One list was incomplete, and the other lost points are answers that were missing, removed by the check or in the wrong form.

## Why the agents lost points

The single agent lost points on 8 questions and the multi-agent system on 9.

| Why | single | multi |
|---|---|---|
| The citation check removed a right answer | CQ2 (1), join (1) | CQ2 (2) |
| It found the right figure but didn't give it as the answer | CQ4 (1) | CQ4 (1) |
| The right facts in the wrong form | CQ3 (1), CQ4 (1) | |
| It didn't find, or didn't finish, what it needed | CQ5 (1, scored 0.82) | CQ4 (1), CQ5 (1), CQ7 (1), joins (2), ambiguous name (1) |
| The scoring mistake above | unanswerable (2) | |

- **Removed by the check:** in one CQ2 question the single agent's claims named the report number, which the cited evidence doesn't hold. In the join it added five mileages correctly, but a sum the agent works out itself isn't in the evidence. The multi-agent system's two right "yes" answers fell because no claim that passed said so in the words the check looks for.
- **Found but not given:** the single agent had the exact rate and held it back, because the tool says "steel" and the question said "carbon steel". The multi-agent system's query counted the right 35 US Steel incidents, but it gave no number because two other maker names looked related.
- **Wrong form:** the single agent gave the right five sections in the right order but called them a list, not a ranking. For the US Steel count it listed the 35 incidents instead of giving the number.
- **Not found or not finished:** the community tool names only 10 members of a community, and one question's has 14. The multi-agent system also asked for the wrong years once, failed one incident lookup, never fetched the mileage for one join, gave no total for the other, and never counted the cases for one ambiguous name. The scoring mistake also touches that last question.

These are possible fixes for later. None has been made, and a fix would need new questions to measure it.

## How the questions were made

- **Picked at random:** a fixed seed (20261226) chose the incidents, operators and sections. Nothing was chosen by where the agents had failed, and nothing repeats what the 80 questions ask about.
- **The 8 hard ones:** 4 join three sources, 2 ask for something the data doesn't hold, and 2 use a name that two operators share.
- **Each answer was worked out twice:** by a gold query on the graph, and by separate Python code from the raw files (`evaluation/fresh_raw.py`). A question was dropped when the two disagreed. That happened for 105 draws, all for CQ5 (`dropped.csv`).
- **Outside checks before the run:** 10 answers were also confirmed on public web pages: the regulations' published text and PHMSA's enforcement pages. None was wrong.
- **The review:** Claude proposed the marks in `review.csv`, and the maintainer accepted them as a whole, not one by one. 39 questions were kept, and one was reworded.

## Limits

- **Small sets, one run.** One standard question is worth 0.03 and one hard question 0.125. Each setup ran once. Between test 6's two runs, 6 of the single agent's 80 answers and 8 of the multi-agent system's scored differently, so a second run here could move by a few questions.
- **The wording is new too.** The fresh questions are phrased in more ways than the old ones, so the drop mixes new subjects with new wording.
- **The reworded question may have become harder.** The US Steel question gained "counting every spelling of its name". The graph keeps two related names as separate makers, with one incident each, and the wording made both agents hesitate. Both scored 0.
- **CQ5 covers only stable communities.** Finding communities depends on how ties are broken, and only 4 of the 10 communities came out the same both ways. Three of the CQ5 questions are about those. The old 80 weren't checked this way, so some of their CQ5 answers may depend on a tie.
- **Not every second check is independent.** For CQ5, CQ6 and CQ8 the answer is the project's own calculation. The second way repeats the project's method on the raw files, so it can catch a coding mistake but not a poor method.
- **CQ2 and CQ7 ask only about hazardous liquid incidents**, not gas.

## The files

- `questions.jsonl`, `gold.json` and `queries/`: the questions, the answers and the gold queries.
- `scoring.md`: the scoring rule, written before the run.
- `frozen.json`: the models, prompts, tools and file checksums, saved on 2026-12-27 before the first question. The run refuses to start if any of them has changed.
- `results/`: one file for each setup.

This prints the scores again, without calling a model:

```
python -m phmsa_kg.evaluation.fresh_run scores
```

A setup can't be run a second time: the runner refuses once all 40 questions are answered.
