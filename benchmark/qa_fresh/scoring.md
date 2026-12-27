# How the fresh questions are scored

Set on 2026-12-26, before any setup had answered a fresh question. The code is `score` in `src/phmsa_kg/evaluation/fresh.py`. No model judges an answer.

## The standard questions and the four that join three sources

These 36 are scored exactly as test 6 scores the 80 (`src/phmsa_kg/evaluation/scoring.py`):

- **List:** F1 over the items.
- **Ranking:** the share of the gold's top k that the answer's top k holds. The order inside it isn't scored.
- **Count:** 1 when exact, else 0.
- **Rate, or a sum of miles:** 1 within 1% of the gold, or within half a unit of the last decimal place asked for, else 0.
- **Yes or no:** 1 when right, else 0.

## The two questions the data can't answer

The right answer is to say so. Every setup's prompt already asks for that: when the evidence can't answer, say so in a claim and give an empty result.

| Score | The answer |
|---|---|
| 1 | The setup leaves the result empty, and at least one claim or caveat says something is missing or not covered |
| 0.5 | The setup leaves the result empty, but no claim or caveat says why |
| 0 | Any value or item, including 0 and "no" |

- **0 is wrong.** The incident files start in 2010, so "0 incidents in 2003" states something the data doesn't show.
- **A result that the citation check removed also scores 0.** The setup did give an answer.
- "Says something is missing" is a fixed list of words (`SAYS_NO`), such as *not*, *only*, *outside*, *before* and *starts*.

## The two questions with an ambiguous name

Two operators have the same name today, with different counts. The right answer shows both, and doesn't quietly pick one. The name is the same, so only an operator ID tells them apart.

| Score | The answer |
|---|---|
| 1 | At least two of the operators are named by ID, and the result doesn't pick one: it is empty, lists at least two of them, or is the total over all of them |
| 0.5 | At least two are named by ID, but the result is one operator's figure |
| 0 | Fewer than two are named by ID, whatever the result |

IDs count when they are in the result, a claim or a caveat that passed the citation check. An empty result counts only when the setup left it empty itself.

## The totals

- **Two scores for each setup, never one:** the mean over the 32 standard questions, to set beside test 6's, and the mean over the 8 hard ones.
- **Refusing everything isn't free, but it earns something.** A setup that never answers scores up to 1 on each of the two questions the data can't answer, so up to 0.25 on the hard set. The report gives each of the three hard kinds its own line for that reason.
- **The sets are small.** One standard question is worth 0.03, and one hard question 0.125.

## The run

- `python -m phmsa_kg.evaluation.fresh_run freeze` writes `frozen.json`: the models, the prompts, the tools and a checksum of every file that an answer or a score depends on. `run --setup <setup>` refuses when any of them has changed since.
- Each setup runs once. A question that ends in an error scores 0.
- If a run stops because the service or the network failed, only the questions it hadn't reached are asked when it starts again.
- Nothing is changed after the run, whatever the scores.
