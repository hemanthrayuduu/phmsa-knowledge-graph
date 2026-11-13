"""The build report: what a build holds, how its join rates compare with the baselines and the profile, and what it
left out. Written for every build, including one that failed a gate."""

from __future__ import annotations

import resource
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal

from phmsa_kg.facts.models import FactSet
from phmsa_kg.validate.links import PROFILE_RATES, Rate, percent, unaccepted

# What each rate counts, and how its definition differs from the profile's.
RATE_NOTES = {
    "incident_to_mileage": "line-pipe incidents whose operator, system, state and year have a decade-mileage record; "
                           "the profile's definition, measured on the 2,738 line-pipe incidents it held",
    "incident_to_reporting_operator": "an operator counts when the annual reports give it pipe mileage; the profile "
                                      "counted any operator that files a report, so one whose reports list no pipe, "
                                      "such as a company with only tanks and stations, counts there but not here",
    "case_to_incident": "the liquid and gas report numbers a case names, once per case, that match an incident in "
                        "this build; the profile gives no rate",
    "case_to_reporting_operator": "as for incidents, a case's operator counts when the annual reports, which begin in "
                                  "2010, give it pipe mileage; the profile counted any operator that files a report",
    "citation_to_section": "a section of Parts 191, 192 or 195, a title-only stub counting; whole-part and US Code "
                           "citations, removed sections and other parts' sections link to none; the profile's "
                           "definition",
    "citation_to_paragraph": "Part 192 and 195 citations whose whole paragraph path is in the parsed text; a citation "
                             "of a whole section has none, as in the profile, and so has one naming a paragraph the "
                             "parsed text lacks: mistyped, since removed, or begun inside its parent's sentence, "
                             "which the parser doesn't split yet",
    "citation_to_category": "a case listing one category gives it to every citation; in a case listing several, a "
                            "citation takes the one its section most often has in single-category cases, and none "
                            "when no such case cites its section or it names no section; the profile's inference "
                            "filled more of these with a looser rule",
    "citation_to_version": "Part 191, 192 and 195 citations linked to a section that have the version in force when "
                           "the case opened; above the profile, which counted cases opened after the section's last "
                           "amendment or since 2017, because an earlier case also takes the 2017 text when the "
                           "amendment dates show no change between its opening and 2017",
}


def _megabytes() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024 if sys.platform == "darwin" else 1024)


def build_report(*, build_id: str, snapshot_tag: str, commit: str, counts: dict, facts: FactSet,
                 rates: dict[str, Rate], baselines: dict[str, dict], failures: list[str], quarantine: list[str],
                 significance_note: str, started: datetime, finished: datetime, rules_notes: str,
                 gated: bool = True) -> str:
    lines = [f"# Build report: {build_id}", ""]
    if failures:
        lines += ["## Failed", "", *[f"- {failure}" for failure in failures], "", ("`latest.txt` stays on the last "
                  "good build."), ""]
    lines += ["## Snapshot", "", f"- snapshot: {snapshot_tag}", f"- code commit: {commit}", ""]
    lines += ["## Counts", "", *[f"- {k}: {v:,}" if isinstance(v, int) else f"- {k}: {v}" for k, v in counts.items()],
              ""]
    lines += ["## Quarantine and significance", "", (f"- {len(quarantine)} rows or spellings set aside "
              "(`quarantine.txt`)"), f"- significance agreement: {significance_note}", ""]
    lines += ["## Link checks", "", "| Rate | This build | Baseline | Profile | Difference from the profile |",
              "|---|---|---|---|---|"]
    for name, rate in rates.items():
        base = baselines.get(name)
        profile = PROFILE_RATES[name]
        text = f"{percent(rate.value)} ({rate.numerator:,} of {rate.denominator:,})"
        lines.append(f"| {name} | {text} | {percent(Decimal(base['value'])) if base else 'none'}"
                     f" | {percent(profile) if profile is not None else 'none'} | {RATE_NOTES[name]} |")
    missing = unaccepted(rates, baselines)
    if not gated:
        lines += ["", ("Not gated: the baselines are measured on the full build, and this build holds only some "
                       "operators.")]
    elif missing:
        lines += ["", "Unaccepted (no baseline yet, so not gated): " + ", ".join(missing)]
    lines.append("")
    unparsed = Counter(v.citation for c in facts.cases for v in c.violations if v.section_number is None)
    lines += ["## Unparsed citations", "", (f"{sum(unparsed.values()):,} citations name no section "
              f"({len(unparsed):,} distinct). The commonest:"), ""]
    lines += [f"- `{citation}`: {n:,}" for citation, n in unparsed.most_common(15)]
    unmapped = [q for q in quarantine if q.startswith("manufacturer spelling")]
    lines += ["", "## Unmapped manufacturer spellings", "", *([f"- {q}" for q in unmapped] or ["None."]), ""]
    paragraphs = sum(len(s.paragraphs) for s in facts.sections)
    in_192_195 = sum(not t.section_number.startswith("191.") for t in facts.terms)
    lines += ["## Paragraphs and terms", "",
              f"- paragraphs: {paragraphs:,}, beside the profile's 3,629",
              f"- defined terms in Parts 192 and 195: {in_192_195:,}, beside the profile's 141", ""]
    lines += ["## Versions without text", "", *([f"- {line}" for line in rules_notes.splitlines() if "dated file" in line]
                                        or ["None."]), ""]
    lines += ["## Resources", "", f"- duration: {(finished - started).total_seconds():.0f} s",
              f"- peak memory: {_megabytes():,.0f} MB", ""]
    return "\n".join(lines)
