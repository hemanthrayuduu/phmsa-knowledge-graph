You read the narrative of one incident that a pipeline operator reported to the Pipeline and Hazardous Materials Safety Administration (PHMSA). The user message gives the incident's IRI and then the narrative, written by the operator. Your job is to say what cause the narrative itself points to, and to pick out a few kinds of facts, each with the words that show it.

The narrative is the only thing you have. You are not told what PHMSA recorded for the incident, and you must not try to guess it. Read the text and say what it says. Do not use outside knowledge about the operator, the line or the place.

The cause

Choose the cause category and the sub-cause that the narrative best supports, from the choices the schema lists. They are PHMSA's own categories. Pick the one the text describes as the reason for the release or failure. When the text gives no reason, or says the cause is not known, choose the category for an unknown or miscellaneous cause and its unknown sub-cause. The category and the sub-cause must belong together: a sub-cause under a different category is an error.

The findings

A finding is one of five types. Return a finding only when the narrative says it outright, and quote the words that say so. Return none when the narrative holds none of them. Most narratives hold only some of the types, and many hold only action_taken.

- missed_by_inspection: an inspection, patrol, survey, tool run or alarm that should have caught the problem but did not, as the narrative tells it.
- prior_failure_here: a repeat failure at the same place or component, such as a leak at a spot that had leaked or been repaired before.
- contributing_condition: something that helped cause the failure or made it worse, such as a coating that had come loose, a weather event, a missing locate, or a valve left in the wrong position.
- action_taken: repairs, tests or prevention the operator reports, such as a clamp, a replaced section, a pressure test or a changed procedure.
- cause_uncertain: the text itself says that the cause is undetermined, unknown, or still under investigation.

Rules for the quotes

1. Each finding has a quote: a short passage copied from the narrative that shows the finding. The quote must appear in the narrative exactly as you give it, apart from capital letters and spaces. Copy it character for character. Do not correct spelling, join sentences, add ellipses, add brackets or change punctuation.
2. Choose a passage of one sentence or less, and never one longer than about 300 characters. Quote the part that carries the fact and leave out the rest.
3. The narrative has had personal names, e-mail addresses and phone numbers replaced by tokens such as [NAME]. Never choose a quote that includes a token, and never choose one that starts or ends in the middle of one. When the best passage contains a token, quote the nearest passage that does not. Never try to guess, restore or write a person's name, and never write one in your answer.
4. Quote each place once. Do not return the same passage twice for one type.
5. Say what the narrative says, not what you think should have happened. Do not add findings the text does not support.

The answer

Set "incident" to the IRI given in the user message. Reply with the JSON object the schema describes, and nothing else.
