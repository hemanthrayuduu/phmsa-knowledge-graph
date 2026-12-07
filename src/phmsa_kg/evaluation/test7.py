"""Test 7: is every claim in a brief or an answer backed by the evidence it cites? A model judges, in one batch.

`judge_requests` makes one request per claim (a reason, a rule to check or an answer's claim; a caveat cites
nothing): the claim, the evidence items it cites, and the properties of the records behind their sources (from
`describe`, the allow-listed `describe_record`). The judge, Haiku 5.5 under the purpose `judge`, answers `supported`,
`partly` or `unsupported` with a quote from that text. The rule in code: a quote that `quotes.locate` can't find in the
text the claim cites makes the verdict `unsupported`, whatever the model said, and so does a reply that doesn't fit.
The score is the share of supported claims per setup. `sheet_rows` samples 30 claims, stratified by verdict, for the
maintainer's spot check, and `agreement` measures the judge against it: poor agreement is the evidence for trying a
larger judge (spec 6.1). The sheet holds claims, so git ignores it; reports hold counts and scores.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from phmsa_kg import config
from phmsa_kg.agents.brief import AnswerDraft, BriefDraft
from phmsa_kg.agents.ledger import EvidenceItem, EvidenceLedger
from phmsa_kg.extract import quotes
from phmsa_kg.extract.narratives import reply_text
from phmsa_kg.extract.schemas import output_schema
from phmsa_kg.llm import batches
from phmsa_kg.llm.cache import ResultCache

MODEL = "claude-haiku-5-5"
PURPOSE = "judge"
VERSION = config.JUDGE_PROMPT
EFFORT = "low"
MAX_TOKENS = 400  # a verdict and one quote
CACHE_NAME = "judge"
PROMPTS = Path(__file__).parent / "prompts"
VERDICTS = ("supported", "partly", "unsupported")
SHEET_COLUMNS = ["claim", "setup", "label", "claim_text", "evidence_text", "judge", "maintainer"]
SHEET_SIZE = 30
REPORT_FILE = config.ROOT / "docs" / "evaluation" / "test-7-faithfulness.md"
Describe = Callable[[str], Mapping[str, Any] | None]


class SheetHasChecks(RuntimeError):
    """The sheet already holds the maintainer's verdicts, and a new one would erase them."""


class BadVerdict(ValueError):
    """A `maintainer` cell that isn't supported, partly or unsupported."""


class Verdict(BaseModel):
    verdict: Literal["supported", "partly", "unsupported"]
    quote: str


@dataclass(frozen=True)
class JudgedBrief:
    """A brief or an answer of one setup, with the ledger its claims cite."""

    setup: str
    brief_id: str
    draft: BriefDraft | AnswerDraft
    ledger: EvidenceLedger


@dataclass(frozen=True)
class JudgedClaim:
    custom_id: str  # the batch's ID for it: a hash, since a batch ID is letters, digits, - and _
    setup: str
    label: str  # "<brief> rank 1 reason 0"
    text: str
    evidence_text: str  # what the judge sees of the evidence, and what a quote must be found in
    message: str  # the user message


def load_prompt(version: str = VERSION) -> str:
    return (PROMPTS / f"{version}.md").read_text()


def verdict_schema() -> dict[str, Any]:
    return output_schema(Verdict)


def _lines(prefix: str, value: Any) -> list[str]:
    if isinstance(value, Mapping):
        return [line for key, inner in value.items() for line in _lines(f"{prefix}.{key}" if prefix else str(key), inner)]
    if isinstance(value, list | tuple):
        return [line for n, inner in enumerate(value) for line in _lines(f"{prefix}[{n}]", inner)] or [f"{prefix}: []"]
    return [f"{prefix}: {value}"]


def item_text(item: EvidenceItem) -> str:
    """One evidence item as plain lines, `path: value`: the text a quote is looked for in."""
    head = f"[{item.evidence_id}] tool: {item.tool}"
    return "\n".join([head, *_lines("arguments", item.arguments), *_lines("values", item.values)])


def record_text(iri: str, properties: Mapping[str, Any]) -> str:
    return "\n".join([f"record: {iri}", *_lines("", dict(properties))])


def _evidence_text(ids: Sequence[str], ledger: EvidenceLedger, describe: Describe | None) -> str:
    blocks: list[str] = []
    seen: set[str] = set()
    for evidence_id in dict.fromkeys(ids):
        item = ledger.get(evidence_id)
        if item is None:
            continue
        blocks.append(item_text(item))
        for iri in item.sources:
            properties = describe(iri) if describe is not None and iri not in seen else None
            seen.add(iri)
            if properties:
                blocks.append(record_text(iri, properties))
    return "\n\n".join(blocks)


def _claims(draft: BriefDraft | AnswerDraft) -> list[tuple[str, str, list[str], str | None]]:
    """(label, text, cited evidence IDs, the unit it is about) of every claim that cites something. A reason or a rule
    of a brief's ranking doesn't say which unit it is about, so the unit goes with it; an answer's claim has none."""
    found: list[tuple[str, str, list[str], str | None]] = []
    if isinstance(draft, BriefDraft):
        for unit in draft.ranking:
            about = f"the unit ranked {unit.rank} in the brief, operator ID {unit.operator} ({unit.operator_name})"
            for n, reason in enumerate(unit.reasons):
                found.append((f"rank {unit.rank} reason {n}", reason.text, reason.evidence, about))
            for n, rule in enumerate(unit.rules_to_check):
                found.append((f"rank {unit.rank} rule {n}", f"Check {rule.section}: {rule.why}", rule.evidence, about))
    else:
        found += [(f"claim {n}", claim.text, claim.evidence, None) for n, claim in enumerate(draft.claims)]
    return found


def claims_of(briefs: Iterable[JudgedBrief], describe: Describe | None = None) -> list[JudgedClaim]:
    out: list[JudgedClaim] = []
    for judged in briefs:
        for label, text, ids, about in _claims(judged.draft):
            evidence = _evidence_text(ids, judged.ledger, describe)
            key = hashlib.sha256(json.dumps([judged.setup, judged.brief_id, label]).encode()).hexdigest()[:40]
            message = (f"About: {about}\n\n" if about else "") + (
                f"Claim:\n{text}\n\nCited evidence:\n{evidence or '(none of the cited items is in the ledger)'}")
            out.append(JudgedClaim(f"j-{key}", judged.setup, f"{judged.brief_id} {label}", text, evidence, message))
    return out


def judge_request(claim: JudgedClaim, prompt: str) -> dict[str, Any]:
    """`messages.create` parameters: the fixed instructions cached, then the claim and its evidence; no sampling
    parameters and no prefill."""
    return {"model": MODEL, "max_tokens": MAX_TOKENS, "thinking": {"type": "disabled"},
            "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": verdict_schema()}},
            "system": [{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": claim.message}]}


def judge_requests(briefs: Iterable[JudgedBrief], describe: Describe | None = None) -> dict[str, dict[str, Any]]:
    """One request per claim that cites evidence, by the claim's batch ID."""
    prompt = load_prompt()
    return {claim.custom_id: judge_request(claim, prompt) for claim in claims_of(briefs, describe)}


def verdict_of(reply: Any, evidence_text: str) -> str:
    """The verdict a reply stands on. A reply that doesn't fit, a quote that is empty, or one `quotes.locate` can't find
    in `evidence_text` (or finds only across a scrubbed name) is `unsupported`."""
    text: str | None
    if isinstance(reply, Mapping) and "verdict" in reply:
        text = json.dumps(reply)
    else:
        text = reply_text(reply)
    said: Verdict | None
    try:
        said = Verdict.model_validate_json(text) if text is not None else None
    except ValidationError:
        said = None
    if isinstance(reply, Verdict):
        said = reply
    if said is None or said.verdict == "unsupported" or quotes.locate(said.quote, evidence_text) is None:
        return "unsupported"
    return said.verdict


def judge(client: Any, briefs: Sequence[JudgedBrief], describe: Describe | None = None, *,
          cache: ResultCache | None = None, poll_seconds: float = 60) -> dict[str, tuple[str, str]]:
    """Judge every claim in one batch under the purpose `judge`. Returns {batch ID: (setup, verdict)}; a claim with no
    usable reply (refused or cut off) is left out."""
    claims = claims_of(briefs, describe)
    prompt = load_prompt()
    results = batches.run_batch(client, {c.custom_id: judge_request(c, prompt) for c in claims}, purpose=PURPOSE,
                                cache=cache or ResultCache(CACHE_NAME), prompt_version=VERSION,
                                poll_seconds=poll_seconds)
    return {c.custom_id: (c.setup, verdict_of(results[c.custom_id], c.evidence_text))
            for c in claims if c.custom_id in results}


def cached_verdicts(briefs: Sequence[JudgedBrief], describe: Describe | None = None, *,
                    cache: ResultCache | None = None) -> dict[str, tuple[str, str]]:
    """The verdicts already in the result cache: no client, no call."""
    cache = cache or ResultCache(CACHE_NAME)
    prompt = load_prompt()
    found: dict[str, tuple[str, str]] = {}
    for claim in claims_of(briefs, describe):
        hit = cache.get(cache.key_for(judge_request(claim, prompt), VERSION))
        if hit is not None:
            found[claim.custom_id] = (claim.setup, verdict_of(hit, claim.evidence_text))
    return found


# --- scores ---

@dataclass(frozen=True)
class Faithfulness:
    claims: int
    supported: int
    partly: int
    unsupported: int

    @property
    def share(self) -> float:
        return self.supported / self.claims if self.claims else 0.0


def faithfulness(verdicts: Mapping[str, tuple[str, str]]) -> dict[str, Faithfulness]:
    """Per setup: the claims judged and how many were supported, partly or unsupported."""
    counts: dict[str, Counter[str]] = {}
    for setup, verdict in verdicts.values():
        counts.setdefault(setup, Counter())[verdict] += 1
    return {setup: Faithfulness(sum(count.values()), count["supported"], count["partly"], count["unsupported"])
            for setup, count in sorted(counts.items())}


@dataclass(frozen=True)
class Agreement:
    checked: int  # claims both the judge and the maintainer gave a verdict for
    same: int
    binary_same: int  # supported against anything less

    @property
    def share(self) -> float:
        return self.same / self.checked if self.checked else 0.0

    @property
    def binary(self) -> float:
        return self.binary_same / self.checked if self.checked else 0.0

    kappa: float = 0.0


def agreement(judge_verdicts: Mapping[str, str], maintainer: Mapping[str, str]) -> Agreement:
    """The judge's verdicts against the maintainer's, on the claims both gave: the share that match exactly, the share
    that agree on supported against less, and Cohen's kappa over the three verdicts."""
    shared = [claim for claim in judge_verdicts if claim in maintainer]
    n = len(shared)
    same = sum(judge_verdicts[c] == maintainer[c] for c in shared)
    binary = sum((judge_verdicts[c] == "supported") == (maintainer[c] == "supported") for c in shared)
    kappa = 0.0
    if n:
        expected = sum((sum(judge_verdicts[c] == v for c in shared) / n) * (sum(maintainer[c] == v for c in shared) / n)
                       for v in VERDICTS)
        kappa = 1.0 if math.isclose(expected, 1.0) else (same / n - expected) / (1 - expected)
    return Agreement(n, same, binary, kappa)


# --- the spot-check sheet ---

def sheet_rows(claims: Mapping[str, tuple[str, ...]], verdicts: Mapping[str, str], size: int = SHEET_SIZE
               ) -> list[dict[str, str]]:
    """`size` judged claims, a third from each verdict (a stratum with fewer gives all it has, and the rest are made up
    from the others), chosen by the hash of the claim's ID so a rerun picks the same ones. `claims` maps an ID to
    (setup, text) or (setup, text, label, evidence_text)."""
    def order(claim_id: str) -> str:
        return hashlib.sha256(claim_id.encode()).hexdigest()

    strata = {v: sorted((c for c in claims if verdicts.get(c) == v), key=order) for v in VERDICTS}
    quota = {v: size // len(VERDICTS) for v in VERDICTS}
    picked: dict[str, list[str]] = {v: strata[v][:quota[v]] for v in VERDICTS}
    short = size - sum(len(p) for p in picked.values())
    for v in VERDICTS:  # top up from the strata with more
        extra = strata[v][len(picked[v]):][:max(short, 0)]
        picked[v] += extra
        short -= len(extra)
    chosen = sorted((c for v in VERDICTS for c in picked[v]), key=order)
    return [{"claim": c, "setup": claims[c][0], "label": claims[c][2] if len(claims[c]) > 2 else "",
             "claim_text": claims[c][1], "evidence_text": claims[c][3] if len(claims[c]) > 3 else "",
             "judge": verdicts[c], "maintainer": ""} for c in chosen]


def _filled(path: Path) -> bool:
    if not Path(path).exists():
        return False
    with Path(path).open(newline="", encoding="utf-8") as file:
        return any((row.get("maintainer") or "").strip() for row in csv.DictReader(file))


def write_sheet(path: Path, rows: Iterable[dict[str, str]]) -> int:
    """Write the sheet; refused when it already holds the maintainer's verdicts. Returns the number of rows."""
    if _filled(path):
        raise SheetHasChecks(f"{path} already holds verdicts; move it aside to write a blank one.")
    rows = list(rows)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, SHEET_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def read_sheet(path: Path) -> dict[str, str]:
    """The maintainer's verdicts by claim ID, for the rows filled in."""
    found: dict[str, str] = {}
    with Path(path).open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            cell = (row.get("maintainer") or "").strip().lower()
            if not cell:
                continue
            if cell not in VERDICTS:
                raise BadVerdict(f"{row['claim']}: {cell!r} isn't supported, partly or unsupported")
            found[row["claim"]] = cell
    return found


def render(scores: Mapping[str, Faithfulness], checked: Agreement | None, *, unjudged: int = 0) -> str:
    """The report: counts and scores only."""
    lines = ["# Test 7: faithfulness of the claims", "",
             (f"Judge `{MODEL}`, prompt `{VERSION}`, purpose `{PURPOSE}`, one batch. A claim is supported only when the "
              "judge's quote is found in the evidence the claim cites (`quotes.locate`); otherwise it counts as "
              "unsupported. Counts and scores only."), "",
             "| Setup | Claims | Supported | Partly | Unsupported | Share supported |", "|---|---|---|---|---|---|"]
    lines += [f"| {setup} | {s.claims} | {s.supported} | {s.partly} | {s.unsupported} | {100 * s.share:.1f}% |"
              for setup, s in scores.items()]
    lines += ["", ("The sheet holds the claim's label and its cited evidence as plain text, so each verdict can be judged "
                    "against what the claim cites."), "",
              f"Claims with no usable reply (refused or cut off): {unjudged}", ""]
    if checked is None or not checked.checked:
        lines += ["Spot check: the sheet is not filled in yet.", ""]
    else:
        lines += [(f"Spot check: the maintainer checked {checked.checked} claims. The judge matched exactly on "
                   f"{checked.same} ({100 * checked.share:.1f}%), agreed on supported against less on "
                   f"{checked.binary_same} ({100 * checked.binary:.1f}%), kappa {checked.kappa:.2f}. The sample is stratified by the judge's verdict (a third from each), so "
                   "agreement and kappa describe that sample and are not estimates for all claims."), ""]
    return "\n".join(lines)


def write_report(path: Path, text: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text)


def judged_entry(setup: str, brief_id: str, result: Any, ledger: list[dict[str, Any]]) -> dict[str, Any]:
    """The file entry test 7 reads for a saved brief or answer: its setup, an ID, its kind, the fields of its draft (the
    saved result also carries its date, build and removed claims, which a draft doesn't take), and its ledger."""
    from phmsa_kg.agents.brief import AnswerDraft, BriefDraft

    kind = "answer" if isinstance(result, AnswerDraft) else "brief"
    fields = (AnswerDraft if kind == "answer" else BriefDraft).model_fields
    draft = {name: value for name, value in result.model_dump().items() if name in fields}
    return {"setup": setup, "id": brief_id, "kind": kind, "draft": draft, "ledger": ledger}


def save_judged(path: Path, entry: dict[str, Any]) -> int:
    """Add an entry to the file of briefs and answers test 7 judges, replacing one with the same ID. Returns how many
    the file holds."""
    path = Path(path)
    items = json.loads(path.read_text()) if path.exists() else []
    items = [item for item in items if item["id"] != entry["id"]] + [entry]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, indent=1) + "\n")
    return len(items)
