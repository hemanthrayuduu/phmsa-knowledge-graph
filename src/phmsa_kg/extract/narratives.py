"""Narratives read by a model, and every answer checked in code (spec 5.3.1, D34, D36, D40).

One request per narrative: a fixed instruction block, cached, then the incident's IRI and the narrative, and nothing
PHMSA coded. One Message Batches job, under `narrative-pilot` for the 200-narrative pilot and `narrative-all` for the
rest, with every result cached under the same keys. The answer is checked in code: the cause must be a valid PHMSA
category and sub-cause pair, a finding one of the five types, and its quote in the text (`quotes.locate`, which
sets its offsets and refuses a span across a scrubbed name). A finding the SHACL shapes refuse goes back to the model
with the violation text, twice at most, and is then dropped. Counts and IRIs are logged, never a quote.
"""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from phmsa_kg import config
from phmsa_kg.extract import quotes
from phmsa_kg.extract.schemas import NarrativeReading, output_schema
from phmsa_kg.facts import findings as shapes
from phmsa_kg.facts.models import FINDING_TYPES, FactSet
from phmsa_kg.llm import batches, calls
from phmsa_kg.llm.cache import ResultCache, to_plain
from phmsa_kg.llm.trace import Trace, new_run_id
from phmsa_kg.snapshot.scrub import find_names

MODEL = "claude-haiku-5-5"
PURPOSE_PILOT = "narrative-pilot"
PURPOSE_ALL = "narrative-all"
VERSION = config.NARRATIVE_PROMPT  # the prompt's file name, and its version in every cache key
EFFORT = "low"
MAX_TOKENS = 1500  # a reading is a category, a sub-cause and a few findings with quotes
CACHE_NAME = "narratives"
PROMPTS = Path(__file__).parent / "prompts"
RE_ASKS = 2  # a finding the shapes refuse goes back to the model this many times (D4), then is dropped
PILOT_SIZE = 200
FLOOR = 8  # at least this many pilot narratives in each cause category
PLANNER_SIGNALS = ("missed_by_inspection", "prior_failure_here", "contributing_condition")

BAD_TYPE = "a finding of a type that isn't one of the five"
NOT_IN_TEXT = "a quote that is not in the text, or that runs across a scrubbed name"
REPEATED = "a second finding of the same type at the same place"
BAD_PAIR = "a cause category and sub-cause that are not a PHMSA pair"
SHACL = "a finding the shapes refuse, after two more tries"

OTHER_CAUSE = "OTHER CAUSE"  # the hazardous liquid file's OTHER ACCIDENT CAUSE and the gas file's OTHER INCIDENT CAUSE
_OTHER = {"OTHER ACCIDENT CAUSE", "OTHER INCIDENT CAUSE"}

CAUSES: dict[str, tuple[str, ...]] = {  # PHMSA's cause categories and their sub-causes, as the SKOS cause scheme has them
    "CORROSION FAILURE": (
        "EXTERNAL CORROSION",
        "INTERNAL CORROSION",
    ),
    "EQUIPMENT FAILURE": (
        "COMPRESSOR OR COMPRESSOR-RELATED EQUIPMENT",
        "DEFECTIVE OR LOOSE TUBING OR FITTING",
        "FAILURE OF EQUIPMENT BODY (EXCEPT COMPRESSOR), VESSEL PLATE, OR OTHER MATERIAL",
        "FAILURE OF EQUIPMENT BODY (EXCEPT PUMP), TANK PLATE, OR OTHER MATERIAL",
        "MALFUNCTION OF CONTROL/RELIEF EQUIPMENT",
        "NON-THREADED CONNECTION FAILURE",
        "OTHER EQUIPMENT FAILURE",
        "PUMP OR PUMP-RELATED EQUIPMENT",
        "THREADED CONNECTION/COUPLING FAILURE",
    ),
    "EXCAVATION DAMAGE": (
        "EXCAVATION DAMAGE BY OPERATOR (FIRST PARTY)",
        "EXCAVATION DAMAGE BY OPERATOR'S CONTRACTOR (SECOND PARTY)",
        "EXCAVATION DAMAGE BY THIRD PARTY",
        "PREVIOUS DAMAGE DUE TO EXCAVATION ACTIVITY",
    ),
    "INCORRECT OPERATION": (
        "DAMAGE BY OPERATOR OR OPERATOR'S CONTRACTOR NOT RELATED TO EXCAVATION AND NOT DUE TO MOTORIZED VEHICLE/EQUIPMENT DAMAGE",
        "EQUIPMENT NOT INSTALLED PROPERLY",
        "OTHER INCORRECT OPERATION",
        "PIPELINE OR EQUIPMENT OVERPRESSURED",
        "TANK, VESSEL, OR SUMP/SEPARATOR ALLOWED OR CAUSED TO OVERFILL OR OVERFLOW",
        "VALVE LEFT OR PLACED IN WRONG POSITION, BUT NOT RESULTING IN A TANK, VESSEL, OR SUMP/SEPARATOR OVERFLOW OR FACILITY OVERPRESSURE",
        "VALVE LEFT OR PLACED IN WRONG POSITION, BUT NOT RESULTING IN AN OVERPRESSURE",
        "WRONG EQUIPMENT SPECIFIED OR INSTALLED",
    ),
    "MATERIAL FAILURE OF PIPE OR WELD": (
        "DESIGN-, CONSTRUCTION-, INSTALLATION-, OR FABRICATION-RELATED",
        "ENVIRONMENTAL CRACKING-RELATED",
        "ORIGINAL MANUFACTURING-RELATED (NOT GIRTH WELD OR OTHER WELDS FORMED IN THE FIELD)",
    ),
    "NATURAL FORCE DAMAGE": (
        "EARTH MOVEMENT, NOT DUE TO HEAVY RAINS/FLOODS",
        "HEAVY RAINS/FLOODS",
        "HIGH WINDS",
        "LIGHTNING",
        "OTHER NATURAL FORCE DAMAGE",
        "SNOW/ICE IMPACT OR ACCUMULATION",
        "TEMPERATURE",
        "TREES/VEGETATION ROOTS",
    ),
    "OTHER ACCIDENT CAUSE": (
        "MISCELLANEOUS",
        "UNKNOWN",
    ),
    "OTHER INCIDENT CAUSE": (
        "MISCELLANEOUS",
        "UNKNOWN",
    ),
    "OTHER OUTSIDE FORCE DAMAGE": (
        "DAMAGE BY BOATS, BARGES, DRILLING RIGS, OR OTHER MARITIME EQUIPMENT OR VESSELS SET ADRIFT OR WHICH HAVE OTHERWISE LOST THEIR MOORING",
        "DAMAGE BY CAR, TRUCK, OR OTHER MOTORIZED VEHICLE/EQUIPMENT NOT ENGAGED IN EXCAVATION",
        "ELECTRICAL ARCING FROM OTHER EQUIPMENT OR FACILITY",
        "INTENTIONAL DAMAGE",
        "NEARBY INDUSTRIAL, MAN-MADE, OR OTHER FIRE/EXPLOSION AS PRIMARY CAUSE OF ACCIDENT",
        "NEARBY INDUSTRIAL, MAN-MADE, OR OTHER FIRE/EXPLOSION AS PRIMARY CAUSE OF INCIDENT",
        "OTHER OUTSIDE FORCE DAMAGE",
        "PREVIOUS MECHANICAL DAMAGE NOT RELATED TO EXCAVATION",
        "ROUTINE OR NORMAL FISHING OR OTHER MARITIME ACTIVITY NOT ENGAGED IN EXCAVATION",
    ),
}


def canonical_category(label: str) -> str:
    """The category the pilot and test 2 count: the two files' names for "other" are one category, so PHMSA's causes
    make 8 categories."""
    return OTHER_CAUSE if label in _OTHER else label


@dataclass(frozen=True)
class Located:
    """A finding whose quote is in the text: `quote` is the narrative's own words, at `start` to `end`."""

    type: str
    quote: str
    start: int
    end: int


@dataclass(frozen=True)
class CheckedReading:
    """A reading that passed the checks. The cause is None when the model's pair isn't one of PHMSA's."""

    incident: str
    cause_category: str | None
    cause_detail: str | None
    findings: list[Located]


@dataclass(frozen=True)
class Dropped:
    incident: str
    reason: str


@dataclass
class Extraction:
    kept: dict[str, CheckedReading] = field(default_factory=dict)  # by incident IRI
    dropped: dict[str, list[Dropped]] = field(default_factory=dict)  # only the incidents that lost something
    missing: list[str] = field(default_factory=list)  # incidents with no text, or no usable reply
    name_candidates: int = 0  # kept quotes holding an honorific and a name, counted for the privacy pass
    quotes_checked: int = 0  # every finding the model gave of one of the five types
    reasked: int = 0  # re-asks about a finding the shapes refused (single calls, or replayed from the cache)
    first_failed: int = 0  # findings the shapes refused in the first replies, before any re-ask
    first_cause: dict[str, str | None] = field(default_factory=dict)  # the cause of each FIRST reply (what test 2 scores)
    batch_run: dict[str, str] = field(default_factory=dict)  # the batch run that read each incident


def load_prompt(version: str = VERSION) -> str:
    return (PROMPTS / f"{version}.md").read_text()


def narrative_schema() -> dict[str, Any]:
    """The reading's schema for `output_config.format`, with every category, sub-cause and finding type as an enum."""
    schema = output_schema(NarrativeReading)
    schema["properties"]["cause_category"]["enum"] = list(CAUSES)
    schema["properties"]["cause_detail"]["enum"] = sorted({d for details in CAUSES.values() for d in details})
    schema["$defs"]["Finding"]["properties"]["type"]["enum"] = list(FINDING_TYPES)
    return schema


def narrative_request(iri: str, text: str, prompt: str) -> dict[str, Any]:
    """The batch request for one narrative: `custom_id` is the incident IRI; the system prompt is cached; the user
    message holds the IRI and the text and nothing else, so nothing PHMSA coded can reach the model."""
    return {"custom_id": iri, "params": {
        "model": MODEL, "max_tokens": MAX_TOKENS, "thinking": {"type": "disabled"},
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": narrative_schema()}},
        "system": [{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": f"Incident: {iri}\n\nNarrative:\n{text}"}]}}


def reply_text(result: Any) -> str | None:
    """The text of a reply's text blocks, given as a message or as its plain data."""
    try:
        blocks = result["content"] if isinstance(result, dict) else result.content
        return "".join(b["text"] if isinstance(b, dict) else b.text for b in blocks
                       if (b["type"] if isinstance(b, dict) else b.type) == "text")
    except (KeyError, AttributeError, TypeError):
        return None


def parse_reply(result: Any) -> NarrativeReading | None:
    """The reply as a `NarrativeReading`: given as one, or as a message's plain data. None when it doesn't fit."""
    if isinstance(result, NarrativeReading):
        return result
    text = reply_text(result)
    try:
        return None if text is None else NarrativeReading.model_validate_json(text)
    except ValidationError:
        return None


def _name_candidates(found: Iterable[Located]) -> int:
    """How many quotes the scrub's name finder flags. A count only: the match is never returned."""
    return sum(len(find_names([("quote", "finding", item.quote)])) > 0 for item in found)


def _check(reading: NarrativeReading, text: str, causes: Mapping[str, Sequence[str]]
           ) -> tuple[CheckedReading, list[Dropped], int, int]:
    """The reading's checks, without logging: what is kept, what is dropped, how many findings were of one of the five
    types, and how many kept quotes occur more than once in the text."""
    iri = reading.incident
    dropped: list[Dropped] = []
    category: str | None = reading.cause_category
    detail: str | None = reading.cause_detail
    if detail not in causes.get(reading.cause_category, ()):
        category = detail = None
        dropped.append(Dropped(iri, BAD_PAIR))
    kept: list[Located] = []
    seen: set[tuple[str, int]] = set()
    checked = repeats = 0
    for item in reading.findings:
        if item.type not in FINDING_TYPES:
            dropped.append(Dropped(iri, BAD_TYPE))
            continue
        checked += 1
        found = quotes.locate(item.quote, text)
        if found is None:
            dropped.append(Dropped(iri, NOT_IN_TEXT))
        elif (item.type, found.start) in seen:
            dropped.append(Dropped(iri, REPEATED))
        else:
            seen.add((item.type, found.start))
            repeats += found.count > 1  # kept: the words are in the text, but where is ambiguous
            kept.append(Located(item.type, text[found.start:found.end], found.start, found.end))
    return CheckedReading(iri, category, detail, kept), dropped, checked, repeats


def _log(incident: str, kept: CheckedReading, dropped: Sequence[Dropped], repeats: int) -> None:
    """Counts and reasons to the review files, for the maintainer and the privacy pass. Never a quote."""
    for drop in dropped:
        calls.review_entry("narrative-drops.jsonl", incident=incident, reason=drop.reason)
    calls.review_entry("narrative-checks.jsonl", incident=incident, kept=len(kept.findings), dropped=len(dropped),
                       quotes_that_repeat=repeats, name_candidates=_name_candidates(kept.findings))


def check_reading(result: Any, text: str, causes: Mapping[str, Sequence[str]] = CAUSES,
                  incident: str | None = None) -> tuple[CheckedReading | None, list[Dropped]]:
    """Keep the cause when it is a valid category and sub-cause pair, and the findings that are of one of the five
    types, with a quote `quotes.locate` finds in `text` (it sets the offsets; a repeat of a finding is dropped). The
    rest are dropped and logged to `narrative-drops.jsonl`, and each kept quote goes through the scrub's name finder,
    counted in `narrative-checks.jsonl`. A reply that doesn't fit the schema gives (None, [])."""
    reading = parse_reply(result)
    if reading is None:
        return None, []
    kept, dropped, _, repeats = _check(reading, text, causes)
    _log(incident or reading.incident, kept, dropped, repeats)
    return kept, dropped


def _reask(client: Any, params: dict[str, Any], result: Any, problems: Sequence[tuple[str, list[str]]], *,
           purpose: str, trace: Trace, custom_id: str) -> Any:
    """One single call that sends the reply back with the shapes' messages for the findings they refused, named by
    their type (the messages hold no text of the narrative)."""
    lines = [f"- a finding of type {kind}: {' '.join(messages)}" for kind, messages in problems]
    again = {**params, "messages": [
        *params["messages"], {"role": "assistant", "content": reply_text(result) or ""},
        {"role": "user", "content": "These findings fail the checks:\n" + "\n".join(lines) +
                                    "\nReply again with the whole reading, fixing each of them."}]}
    return calls.create(client, purpose=purpose, role="extract", trace=trace, prompt_version=VERSION,
                        custom_id=custom_id, **again)


def _settle(client: Any, iri: str, text: str, params: dict[str, Any], result: Any, run: Extraction, *,
            purpose: str, trace: Trace, cache: ResultCache) -> None:
    """Check one reply, ask again about a finding the shapes refuse (twice at most, and only with a client), drop what
    still fails, and record the outcome in `run`. The first reply stays under its own cache key and each re-ask is
    cached under `key-reask-N`, so test 2 scores the model as it first answered and a later run replays the re-asks
    for nothing. When the re-asks can't fix a reading, a `key-gave-up` marker stops later runs paying to ask again."""
    reading = parse_reply(result)
    if reading is None:
        run.missing.append(iri)
        return
    base = cache.key_for(params, VERSION)
    stamp = result.get("batch_run") if isinstance(result, dict) else None
    if stamp:
        run.batch_run[iri] = str(stamp)
    kept, dropped, checked, repeats = _check(reading, text, CAUSES)
    problems = shapes.shacl_problems(iri, kept.findings)
    run.first_cause[iri] = kept.cause_category
    run.first_failed += len(problems)
    rounds, gave_up = 0, cache.get(base + "-gave-up") is not None
    while problems and rounds < RE_ASKS:
        rounds += 1
        reply = cache.get(f"{base}-reask-{rounds}")
        if reply is None:
            if client is None or gave_up:
                break
            try:
                reply = _reask(client, params, result, [(kept.findings[n].type, messages) for n, messages in
                                                        sorted(problems.items())], purpose=purpose, trace=trace,
                               custom_id=iri)
            except calls.LLMFailure:
                cache.put(base + "-gave-up", {"gave_up": True})
                gave_up = True
                break
            again = parse_reply(reply)
            if again is None:
                cache.put(base + "-gave-up", {"gave_up": True})
                gave_up = True
                break
            reply = to_plain(reply)
            cache.put(f"{base}-reask-{rounds}", reply)
        again = parse_reply(reply)
        if again is None:
            break
        run.reasked += 1
        result, reading = reply, again
        kept, dropped, checked, repeats = _check(reading, text, CAUSES)
        problems = shapes.shacl_problems(iri, kept.findings)
    if problems and client is not None and not gave_up:
        cache.put(base + "-gave-up", {"gave_up": True})
    if problems:
        dropped += [Dropped(iri, SHACL)] * len(problems)
        kept = CheckedReading(kept.incident, kept.cause_category, kept.cause_detail,
                              [item for n, item in enumerate(kept.findings) if n not in problems])
    _log(iri, kept, dropped, repeats)
    run.kept[iri] = kept
    run.quotes_checked += checked
    run.name_candidates += _name_candidates(kept.findings)
    if dropped:
        run.dropped[iri] = dropped


def requests_for(iris: Iterable[str], texts: Mapping[str, str], prompt: str) -> dict[str, dict[str, Any]]:
    """The requests of the incidents that have a narrative, by incident IRI."""
    return {iri: narrative_request(iri, texts[iri], prompt)["params"] for iri in iris if iri in texts}


def _collect(client: Any, iris: Sequence[str], texts: Mapping[str, str], requests: dict[str, dict[str, Any]],
             results: dict[str, Any], *, purpose: str, cache: ResultCache) -> Extraction:
    run = Extraction()
    trace = Trace(new_run_id(), purpose, build_id="extract")
    for iri in iris:
        if iri not in requests or iri not in results:
            run.missing.append(iri)
            continue
        _settle(client, iri, texts[iri], requests[iri], results[iri], run, purpose=purpose, trace=trace, cache=cache)
    return run


def extract(client: Any, iris: Sequence[str], texts: Mapping[str, str], *, purpose: str,
            poll_seconds: float = 60) -> Extraction:
    """Run one batch for the narratives (cached results are not sent again) and check every reply."""
    cache = ResultCache(CACHE_NAME)
    requests = requests_for(iris, texts, load_prompt())
    results = batches.run_batch(client, requests, purpose=purpose, cache=cache, prompt_version=VERSION,
                                poll_seconds=poll_seconds) if requests else {}
    return _collect(client, iris, texts, requests, results, purpose=purpose, cache=cache)


def cached_readings(iris: Sequence[str], texts: Mapping[str, str]) -> Extraction:
    """The narratives' readings from the result cache alone, for test 2 and the build: no client, and no cost. A
    finding the shapes refuse is dropped, since nothing can ask again."""
    cache = ResultCache(CACHE_NAME)
    requests = requests_for(iris, texts, load_prompt())
    results = {iri: hit for iri, params in requests.items()
               if (hit := cache.get(cache.key_for(params, VERSION))) is not None}
    return _collect(None, iris, texts, requests, results, purpose=PURPOSE_PILOT, cache=cache)


# --- the pilot sample ---

def _apportion(total: int, weights: Mapping[Any, int], caps: Mapping[Any, int]) -> dict[Any, int]:
    """`total` shared out in proportion to `weights` by largest remainder, no share above its cap."""
    shares = {key: min(caps[key], total * weight // sum(weights.values())) for key, weight in weights.items()}
    fractions = sorted(weights, key=lambda key: (-(total * weights[key] % sum(weights.values())), str(key)))
    while sum(shares.values()) < min(total, sum(caps.values())):
        for key in fractions:
            if sum(shares.values()) < total and shares[key] < caps[key]:
                shares[key] += 1
    return shares


def _hash(iri: str) -> str:
    return hashlib.sha256(iri.encode()).hexdigest()


def pilot_sample(facts: FactSet, texts: Mapping[str, str], size: int = PILOT_SIZE) -> list[str]:
    """The pilot's incident IRIs, sorted: `size` narratives spread over the cause categories (the two "other" names
    count as one) and the two files (`hl` and `gt`) in proportion, with at least 8 in each category. Within a cell the
    order is the SHA-256 of the IRI, so a rerun picks the same narratives, and no model output plays a part. Only
    incidents with a narrative in `texts` count. When there are no more than `size` of them, all are taken."""
    by_iri = {c.iri: c for c in facts.causes}
    cells: dict[tuple[str, str], list[str]] = {}
    for incident in facts.incidents:
        if incident.iri in texts:
            cause = by_iri[incident.cause_iri]
            top = by_iri[cause.broader_iri] if cause.broader_iri else cause
            cells.setdefault((canonical_category(top.label), incident.file), []).append(incident.iri)
    pool = sum(len(iris) for iris in cells.values())
    if pool <= size:
        return sorted(iri for iris in cells.values() for iri in iris)
    available: dict[str, int] = {}
    for (category, _), iris in cells.items():
        available[category] = available.get(category, 0) + len(iris)
    quota = _apportion(size, available, available)
    floor = {category: min(FLOOR, count) for category, count in available.items()}
    quota = {category: max(share, floor[category]) for category, share in quota.items()}
    while sum(quota.values()) > size:  # the floor took some: the largest categories give them back
        giver = max((c for c in quota if quota[c] > floor[c]), key=lambda c: (quota[c], c))
        quota[giver] -= 1
    chosen: list[str] = []
    for category, share in quota.items():
        mine = {file: iris for (name, file), iris in cells.items() if name == category}
        counts = _apportion(share, {file: len(iris) for file, iris in mine.items()},
                            {file: len(iris) for file, iris in mine.items()})
        for file, count in counts.items():
            chosen += sorted(mine[file], key=_hash)[:count]
    return sorted(chosen)


def write_pilot_sample(path: Path, iris: Iterable[str]) -> int:
    """The pilot sample file: one column of incident IRIs, sorted, and nothing else. Returns the row count."""
    rows = sorted(set(iris))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["incident"])
        writer.writerows([iri] for iri in rows)
    return len(rows)


def pilot_iris(path: Path | None = None) -> list[str]:
    """The pilot's incident IRIs from the sample file."""
    with Path(path or config.PILOT_SAMPLE_FILE).open(newline="") as handle:
        return sorted(row["incident"] for row in csv.DictReader(handle))


def texts_for(wanted: Iterable[str] | None = None, raw_dir: Path | None = None) -> dict[str, str]:
    """The scrubbed narratives by incident IRI, for `wanted` (every one when None). Raises `UnscrubbedSnapshot` when
    the installed snapshot's narratives aren't scrubbed."""
    from phmsa_kg.ingest.narratives import read_narratives

    found = read_narratives(Path(raw_dir or config.RAW_DIR))
    return found if wanted is None else {iri: found[iri] for iri in wanted if iri in found}


def privacy_records(texts: Mapping[str, str]) -> list[tuple[str, str, str]]:
    """`(source, key, text)` for the count-only privacy check, as the scrub's own review lists them."""
    from phmsa_kg.snapshot.scrub import NARRATIVES

    sources = dict(zip(("hl", "gt"), NARRATIVES))
    return [(sources[iri.split("/")[-2]], iri.rsplit("/", 1)[1], text) for iri, text in texts.items()]
