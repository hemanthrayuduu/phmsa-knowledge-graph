# Test 7: faithfulness of the claims

Judge `claude-haiku-5-5`, prompt `faithfulness-judge-v1`, purpose `judge`, one batch. A claim is supported only when the judge's quote is found in the evidence the claim cites (`quotes.locate`); otherwise it counts as unsupported. Counts and scores only.

| Setup | Claims | Supported | Partly | Unsupported | Share supported |
|---|---|---|---|---|---|
| multi | 251 | 202 | 35 | 14 | 80.5% |
| single | 312 | 252 | 56 | 4 | 80.8% |

The sheet holds the claim's label and its cited evidence as plain text, so each verdict can be judged against what the claim cites.

**The briefs judged here are older than two later changes.** They were written on 2026-12-01. On 2026-12-02 the
multi-agent supervisor's prompt changed (`supervisor-v2`), and the citation check stopped reading decade labels and
evidence IDs as figures; see the test 6 report. Both changes affect how briefs are made and checked, so these figures
describe the earlier version.

Claims with no usable reply (refused or cut off): 0

Spot check: the maintainer checked 30 claims. The judge matched exactly on 30 (100.0%), agreed on supported against less on 30 (100.0%), kappa 1.00. The sample is stratified by the judge's verdict (a third from each), so agreement and kappa describe that sample and are not estimates for all claims.

**How the spot check was done, and what it can and can't show.** The maintainer marked the 30 claims twice on the
local review page. In the first pass the judge's verdict was hidden: the maintainer marked all 30 supported, so the
judge matched on 10 of 30 (the 10 it also called supported). On this sample the maintainer was far more lenient than
the judge. The page then showed the judge's verdict beside each marked claim, and in a second pass the maintainer
changed 20 marks; the final marks match the judge on all 30. That second pass was made after seeing the judge's
verdicts, so it is not an independent check: the agreement and kappa above describe it, and the blind pass's 10 of 30
is the independent figure. Of the judge's 10 unsupported verdicts in the sample, 4 came from the quote rule (the judge
said supported or partly, but its quote wasn't found in the cited evidence) rather than from its reading. A fresh
sample marked blind would settle how far the judge and the maintainer agree.
