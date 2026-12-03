# Test 7: faithfulness of the claims

Judge `claude-haiku-5-5`, prompt `faithfulness-judge-v1`, purpose `judge`, one batch. A claim is supported only when the judge's quote is found in the evidence the claim cites (`quotes.locate`); otherwise it counts as unsupported. Counts and scores only.

| Setup | Claims | Supported | Partly | Unsupported | Share supported |
|---|---|---|---|---|---|
| multi | 251 | 208 | 37 | 6 | 82.9% |
| single | 376 | 286 | 81 | 9 | 76.1% |

The sheet holds the claim's label and its cited evidence as plain text, so each verdict can be judged against what the claim cites.

Claims with no usable reply (refused or cut off): 0

Spot check: the sheet is not filled in yet.

## Which briefs these are

The 20 briefs judged here were written on 2026-12-03, after the two changes of 2026-12-02 described in the test 6 report: the multi-agent supervisor's prompt `supervisor-v2`, and the citation check no longer reading decade labels and evidence IDs as figures. They cover the same ten states and systems as the first version, each briefed once by each setup.

The first version's briefs, written on 2026-12-01 before those changes, scored as follows. The last column counts the claims the citation check removed before judging; the judge sees only the claims that remain.

| Setup | Version | Claims | Share supported | Partly | Unsupported | Removed by the check |
|---|---|---|---|---|---|---|
| multi | first | 251 | 80.5% | 35 | 14 | 39 |
| multi | now | 251 | 82.9% | 37 | 6 | 16 |
| single | first | 312 | 80.8% | 56 | 4 | 72 |
| single | now | 376 | 76.1% | 81 | 9 | 37 |

- **The multi-agent system** made as many claims as before. Fewer were unsupported (6, against 14), and the check removed fewer (16, against 39). Its evidence ledgers are about half the size (172 items, against 329), because the supervisor's tasks now name one tool call instead of many queries.
- **The single agent's** prompts didn't change. The check now removes fewer of its claims (37, against 72), so it keeps more of them (376, against 312), and the judge calls more of them partly supported. Its share supported fell from 80.8% to 76.1%.
- **Both versions are one run of ten briefs per setup.** How much of each change is run-to-run variation isn't measured.

## The first version's spot check

The maintainer checked a sample of 30 claims from the first version, 10 from each of the judge's verdicts, and marked them twice.

- **Blind:** with the judge's verdicts hidden, the maintainer marked all 30 supported. The judge matched on 10 of 30, the 10 it also called supported. This is the independent figure.
- **Second pass:** after seeing the judge's verdicts, the maintainer changed 20 marks, and the final marks matched the judge on all 30. That pass is not an independent check.
- **The quote rule:** of the judge's 10 unsupported verdicts in that sample, 4 came from the rule that the judge's quote must be found in the cited evidence, not from its reading.

A fresh sample of 30 claims from these briefs, stratified the same way, is for the maintainer to mark without seeing the judge's verdicts. The spot-check line above will report it.
