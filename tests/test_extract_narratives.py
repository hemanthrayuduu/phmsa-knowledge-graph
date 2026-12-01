"""The narrative pilot: a repeatable stratified sample, a request that holds only the narrative, every answer checked in
code (valid cause pairs, the five types, located quotes, SHACL with two re-asks), and a stand-in pilot end to end. Every
text here is invented, and nothing calls the network."""

import hashlib
import inspect
import json
from datetime import date
from types import SimpleNamespace

import pytest
from test_llm import FakeBatches, message, usage

from phmsa_kg import config
from phmsa_kg.extract import narratives, schemas
from phmsa_kg.facts import findings
from phmsa_kg.facts.models import Cause, FactSet, Incident
from phmsa_kg.ids import cause_iri, incident_iri, operator_iri
from phmsa_kg.llm import batches, calls, spend
from phmsa_kg.llm.cache import ResultCache

PROMPT = "an instruction block"
# (hazardous liquid, gas transmission) incidents with a narrative, by the category PHMSA coded
COUNTS = {"CORROSION FAILURE": (300, 60), "EXCAVATION DAMAGE": (100, 140), "EQUIPMENT FAILURE": (150, 150),
          "INCORRECT OPERATION": (80, 30), "MATERIAL FAILURE OF PIPE OR WELD": (60, 60),
          "NATURAL FORCE DAMAGE": (5, 6), "OTHER OUTSIDE FORCE DAMAGE": (40, 20), "OTHER ACCIDENT CAUSE": (30, 0),
          "OTHER INCIDENT CAUSE": (0, 25)}


def synthetic_facts():
    causes, incidents, texts = [], [], {}
    for index, (category, (hl, gt)) in enumerate(COUNTS.items()):
        top = cause_iri(category)
        detail = narratives.CAUSES[category][0]
        causes += [Cause(iri=top, label=category), Cause(iri=cause_iri(category, detail), label=detail, broader_iri=top)]
        for file, count in (("hl", hl), ("gt", gt)):
            for n in range(count):
                report = f"{index}{file}{n:04d}"
                iri = incident_iri(file, report)
                incidents.append(Incident(
                    iri=iri, file=file, system=file, report_number=report, operator_iri=operator_iri(1),
                    date=date(2015, 1, 1), state="TX", line_pipe=True, cause_iri=cause_iri(category, detail), fatalities=0,
                    injuries=0, cost_1984=1.0, barrels=None, hvl=False, fire=False, explosion=False,
                    phmsa_significant_flag=False))
                texts[iri] = f"Invented narrative {iri}."
    incidents.append(Incident(  # an incident with no narrative is never picked
        iri=incident_iri("hl", "no-text"), file="hl", system="hl", report_number="no-text",
        operator_iri=operator_iri(1), date=date(2015, 1, 1), state="TX", line_pipe=True,
        cause_iri=cause_iri("CORROSION FAILURE", "EXTERNAL CORROSION"), fatalities=0, injuries=0, cost_1984=1.0,
        barrels=None, hvl=False, fire=False, explosion=False, phmsa_significant_flag=False))
    return FactSet(causes=causes, incidents=incidents), texts


def category_of(facts, iri):
    by_iri = {c.iri: c for c in facts.causes}
    cause = by_iri[next(i.cause_iri for i in facts.incidents if i.iri == iri)]
    return narratives.canonical_category(by_iri[cause.broader_iri].label if cause.broader_iri else cause.label)


# --- the sample ---

def test_pilot_sample_is_stratified_and_repeatable():
    facts, texts = synthetic_facts()
    sample = narratives.pilot_sample(facts, texts)
    assert len(sample) == 200 == len(set(sample)) and incident_iri("hl", "no-text") not in sample
    by_category: dict[str, int] = {}
    cells: dict[tuple[str, str], int] = {}
    for iri in sample:
        category = category_of(facts, iri)
        by_category[category] = by_category.get(category, 0) + 1
        cells[category, iri.split("/")[-2]] = cells.get((category, iri.split("/")[-2]), 0) + 1
    assert len(by_category) == 8 and min(by_category.values()) >= 8  # the two OTHER causes are one category
    assert by_category["CORROSION FAILURE"] > by_category["EXCAVATION DAMAGE"] > by_category["NATURAL FORCE DAMAGE"]
    assert cells["EXCAVATION DAMAGE", "gt"] > cells["EXCAVATION DAMAGE", "hl"]  # in proportion to the file's share
    assert cells["CORROSION FAILURE", "hl"] > cells["CORROSION FAILURE", "gt"] > 0
    assert by_category["NATURAL FORCE DAMAGE"] == 8  # 11 are available: the floor, not the whole
    reversed_facts = facts.model_copy(update={"incidents": list(reversed(facts.incidents))})
    assert narratives.pilot_sample(reversed_facts, dict(reversed(list(texts.items())))) == sample  # no order effect
    assert narratives.pilot_sample(facts, texts) == sample
    cell = sorted(i.iri for i in facts.incidents if category_of(facts, i.iri) == "CORROSION FAILURE" and i.file == "hl"
                  and i.iri in texts)
    wanted = sorted(cell, key=lambda iri: hashlib.sha256(iri.encode()).hexdigest())[:cells["CORROSION FAILURE", "hl"]]
    assert sorted(i for i in sample if i in cell) == sorted(wanted)  # the first by the hash of the IRI


def test_a_small_pool_is_taken_whole():
    facts, texts = synthetic_facts()
    few = {iri: text for iri, text in list(texts.items())[:30]}
    assert sorted(narratives.pilot_sample(facts, few)) == sorted(few)


def test_the_sample_file_holds_iris_only(tmp_path):
    path = tmp_path / "pilot-sample.csv"
    narratives.write_pilot_sample(path, ["b", "a"])
    assert path.read_text() == "incident\na\nb\n" and narratives.pilot_iris(path) == ["a", "b"]


# --- the request ---

def test_the_request_holds_only_the_narrative():
    assert list(inspect.signature(narratives.narrative_request).parameters) == ["iri", "text", "prompt"]
    iri, text = incident_iri("hl", "20100181"), "Invented narrative of a leak."
    request = narratives.narrative_request(iri, text, PROMPT)
    params = request["params"]
    assert request["custom_id"] == iri
    assert not {"temperature", "top_p", "top_k"} & set(params) and params["messages"][-1]["role"] == "user"
    calls.refuse_forbidden(params)
    assert params["model"] == "claude-haiku-5-5" and params["thinking"] == {"type": "disabled"}
    assert params["output_config"]["effort"] == "low"
    (system,) = params["system"]
    assert system["text"] == PROMPT and system["cache_control"] == {"type": "ephemeral"}
    (only,) = params["messages"]
    assert iri in only["content"] and text in only["content"]
    rest = only["content"].replace(iri, "").replace(text, "")
    assert not any(label in rest for label in [*narratives.CAUSES, *(d for ds in narratives.CAUSES.values() for d in ds)])
    assert "coded" not in json.dumps(params).lower() and "flag" not in rest.lower()
    schema = params["output_config"]["format"]
    assert schema == {"type": "json_schema", "schema": narratives.narrative_schema()}
    dumped = json.dumps(schema)
    for category, details in narratives.CAUSES.items():  # the enums list every category and sub-cause
        assert json.dumps(category) in dumped and all(json.dumps(d) in dumped for d in details)
    assert all(json.dumps(kind) in dumped for kind in narratives.FINDING_TYPES) and len(narratives.FINDING_TYPES) == 5
    assert schema["schema"]["additionalProperties"] is False
    assert narratives.VERSION == "narrative-v1" == config.NARRATIVE_PROMPT


def test_the_shipped_prompt_is_long_enough_to_cache_and_never_names_a_coded_cause():
    prompt = narratives.load_prompt()
    assert len(prompt) > 2000  # Haiku 5.5 ignores a cached prefix under 512 tokens
    assert all(kind in prompt for kind in narratives.FINDING_TYPES)
    assert "[NAME]" in prompt


@pytest.mark.data
def test_the_cause_lists_match_the_scheme(everything):
    facts = json.loads((everything.out_dir / "facts.json").read_text())
    by_iri = {c["iri"]: c for c in facts["causes"]}
    scheme: dict[str, set[str]] = {}
    for cause in facts["causes"]:
        if cause["broader_iri"]:
            scheme.setdefault(by_iri[cause["broader_iri"]]["label"], set()).add(cause["label"])
    assert {k: set(v) for k, v in narratives.CAUSES.items()} == scheme


@pytest.mark.data
def test_the_committed_sample_is_what_the_rule_picks_and_holds_iris_only(everything):
    facts = FactSet.model_validate_json((everything.out_dir / "facts.json").read_text())
    picked = narratives.pilot_sample(facts, narratives.texts_for())
    assert picked == narratives.pilot_iris(config.PILOT_SAMPLE_FILE) and len(picked) == 200
    lines = config.PILOT_SAMPLE_FILE.read_text().splitlines()
    assert lines[0] == "incident" and all(line.startswith(config.ID + "incident/") for line in lines[1:])
    counted = {narratives.canonical_category(category_of(facts, iri)) for iri in picked}
    assert len(counted) == 8


# --- checking an answer ---

TEXT = ("Crews found wall loss under the coating near the valve. The line was shut in and repaired. "
        "Mr. Zzyzx Quibble signed the report. The operator [NAME] was told. Later the crew replaced a short section.")


def reading(findings_=(), category="CORROSION FAILURE", detail="EXTERNAL CORROSION", incident="i"):
    return schemas.NarrativeReading(incident=incident, cause_category=category, cause_detail=detail,
                                    findings=[schemas.Finding(type=t, quote=q) for t, q in findings_])


def test_invalid_cause_pairs_and_types_are_dropped():
    good = ("contributing_condition", "wall loss under the COATING")
    kept, dropped = narratives.check_reading(reading([
        good, ("action_taken", "the line was shut in  and repaired."),
        ("rumor", "Crews found wall loss"),  # not one of the five types
        ("action_taken", "words that are not in the text"),
        ("action_taken", "The operator [NAME] was told"),  # across a scrubbed name
        good]), TEXT, narratives.CAUSES)
    assert (kept.cause_category, kept.cause_detail) == ("CORROSION FAILURE", "EXTERNAL CORROSION")
    assert [(f.type, TEXT[f.start:f.end].lower()) for f in kept.findings] == [
        ("contributing_condition", "wall loss under the coating"), ("action_taken", "the line was shut in and repaired.")]
    assert {d.reason for d in dropped} == {narratives.BAD_TYPE, narratives.NOT_IN_TEXT, narratives.REPEATED}
    assert sorted(d.reason for d in dropped).count(narratives.NOT_IN_TEXT) == 2
    pair, _ = narratives.check_reading(reading(category="CORROSION FAILURE", detail="LIGHTNING"), TEXT, narratives.CAUSES)
    assert pair.cause_category is None and pair.cause_detail is None  # a pair that isn't PHMSA's: no reading
    unknown, drops = narratives.check_reading(reading(category="MADE-UP"), TEXT, narratives.CAUSES)
    assert unknown.cause_category is None and any(d.reason == narratives.BAD_PAIR for d in drops)
    assert narratives.check_reading({"content": [{"type": "text", "text": "not json"}]}, TEXT, narratives.CAUSES) == (
        None, [])


def test_the_other_causes_of_the_two_files_are_a_valid_pair_each():
    for category in ("OTHER ACCIDENT CAUSE", "OTHER INCIDENT CAUSE"):
        kept, _ = narratives.check_reading(reading(category=category, detail="UNKNOWN"), TEXT, narratives.CAUSES)
        assert kept.cause_category == category
    assert (narratives.canonical_category("OTHER ACCIDENT CAUSE") == narratives.canonical_category("OTHER INCIDENT CAUSE")
            != narratives.canonical_category("CORROSION FAILURE"))


def test_the_checks_log_counts_and_never_a_quote_or_a_name():
    kept, _ = narratives.check_reading(reading([("action_taken", "Mr. Zzyzx Quibble signed the report."),
                                                ("action_taken", "SENTINEL-QUOTE-4417")]), TEXT, narratives.CAUSES,
                                       incident="i-1")
    assert len(kept.findings) == 1
    entry = json.loads((config.cache_dir() / "review" / "narrative-checks.jsonl").read_text())
    assert entry["incident"] == "i-1" and entry["kept"] == 1 and entry["dropped"] == 1
    assert entry["name_candidates"] == 1 and "Zzyzx" not in json.dumps(entry)
    drop = json.loads((config.cache_dir() / "review" / "narrative-drops.jsonl").read_text())
    assert drop["reason"] == narratives.NOT_IN_TEXT and "SENTINEL" not in json.dumps(drop)


# --- a stand-in batch ---

class NarrativeBatches(FakeBatches):
    """Answers each request with the reading scripted for its custom ID, as a batch result's JSON text."""

    def __init__(self, replies):
        super().__init__({batches.wire_id(iri): ["ok"] for iri in replies})
        self.replies = replies
        self.iri_of = {batches.wire_id(iri): iri for iri in replies}  # the API gets IDs it takes, not the IRIs

    def results(self, batch_id):
        for custom_id in reversed(self.current):
            reply = self.replies[self.iri_of[custom_id]]
            yield SimpleNamespace(custom_id=custom_id, result=SimpleNamespace(
                type="succeeded", message=message(text=reply.model_dump_json(), u=usage(900, 150))))


def client_for(batch, create=None):
    return SimpleNamespace(messages=SimpleNamespace(batches=batch, create=create))


class Replies:
    """A stand-in for `messages.create`: one reply per call, as JSON text."""

    def __init__(self, *readings):
        self.readings, self.calls = list(readings), []

    def create(self, **params):
        self.calls.append(params)
        return message(text=self.readings.pop(0).model_dump_json(), u=usage(900, 150))


CLEAN = "Crews found wall loss under the coating near the valve. The line was shut in and repaired."


def three(prefix="n"):
    iris = [incident_iri("hl", f"{prefix}{n}") for n in range(3)]
    return iris, {iri: TEXT for iri in iris}


def test_a_stand_in_pilot_runs_end_to_end():
    iris, texts = three()
    batch = NarrativeBatches({iris[0]: reading([("action_taken", "The line was shut in and repaired.")], incident=iris[0]),
                              iris[1]: reading([("action_taken", "not in the text")], incident=iris[1]),
                              iris[2]: reading([], category="EXCAVATION DAMAGE", detail="LIGHTNING", incident=iris[2])})
    client = client_for(batch)
    run = narratives.extract(client, iris, texts, purpose="narrative-pilot", poll_seconds=0)
    assert batch.created == 1 and sorted(batch.submitted[0]) == sorted(batches.wire_id(iri) for iri in iris)
    assert [(f.type) for f in run.kept[iris[0]].findings] == ["action_taken"] and run.kept[iris[1]].findings == []
    assert run.kept[iris[2]].cause_category is None
    assert run.dropped[iris[1]][0].reason == narratives.NOT_IN_TEXT and run.missing == []
    cost = [json.loads(line) for line in spend.USAGE_LOG.read_text().splitlines() if '"kind"' not in line]
    assert len(cost) == 3 and all(line["batch"] and line["purpose"] == "narrative-pilot" for line in cost)
    again = narratives.extract(client, iris, texts, purpose="narrative-pilot", poll_seconds=0)  # from the cache
    assert batch.created == 1 and again.kept == run.kept
    assert narratives.cached_readings(iris, texts).kept == run.kept  # and test 2 reads them without a client


def test_the_all_run_reuses_the_pilots_cache_and_counts_under_its_own_purpose():
    iris, texts = three("m")
    batch = NarrativeBatches({iri: reading([], incident=iri) for iri in iris})
    narratives.extract(client_for(batch), iris[:2], texts, purpose="narrative-pilot", poll_seconds=0)
    more = narratives.extract(client_for(batch), iris, texts, purpose="narrative-all", poll_seconds=0)
    assert batch.submitted[1] == [batches.wire_id(iris[2])] and sorted(more.kept) == sorted(iris)
    purposes = [json.loads(line)["purpose"] for line in spend.USAGE_LOG.read_text().splitlines() if '"kind"' not in line]
    assert purposes == ["narrative-pilot"] * 2 + ["narrative-all"]


def test_an_incident_with_no_text_or_no_usable_reply_is_listed_as_missing():
    iris, _ = three("k")
    batch = FakeBatches({batches.wire_id(iris[0]): ["refusal"], batches.wire_id(iris[1]): ["ok"]})  # refused, and a reply that doesn't fit the schema
    run = narratives.extract(client_for(batch), iris, {iris[0]: TEXT, iris[1]: TEXT}, purpose="narrative-pilot",
                             poll_seconds=0)
    assert sorted(run.missing) == sorted(iris) and batch.submitted == [[batches.wire_id(iris[0]), batches.wire_id(iris[1])]]


# --- the SHACL re-ask ---

LONG = " ".join(["word"] * 150)  # 749 characters: a quote the shapes refuse, and still in the text
LONG_TEXT = f"Crews found wall loss. {LONG}. The line was repaired."


def test_a_finding_that_fails_shacl_is_reasked_twice_then_dropped():
    (iri,) = three("s")[0][:1]
    bad = reading([("contributing_condition", LONG), ("action_taken", "The line was repaired.")], incident=iri)
    replies = Replies(bad, bad)
    client = client_for(NarrativeBatches({iri: bad}), replies.create)
    run = narratives.extract(client, [iri], {iri: LONG_TEXT}, purpose="narrative-pilot", poll_seconds=0)
    assert [(f.type) for f in run.kept[iri].findings] == ["action_taken"]  # the long quote is dropped
    assert len(replies.calls) == 2 and replies.readings == []  # twice, and no third time
    for params in replies.calls:
        assert not {"temperature", "top_p", "top_k"} & set(params) and params["messages"][-1]["role"] == "user"
        assert params["messages"][1]["role"] == "assistant" and params["output_config"]["effort"] == "low"
    assert findings.QUOTE_TOO_LONG in replies.calls[1]["messages"][-1]["content"]  # the violation text goes back
    assert LONG not in replies.calls[1]["messages"][-1]["content"]
    assert [d.reason for d in run.dropped[iri]] == [narratives.SHACL]
    drop = json.loads((config.cache_dir() / "review" / "narrative-drops.jsonl").read_text())
    assert drop["reason"] == narratives.SHACL and LONG not in json.dumps(drop)
    lines = [json.loads(line) for line in spend.USAGE_LOG.read_text().splitlines() if '"kind"' not in line]
    assert [line["batch"] for line in lines] == [True, False, False]  # the re-asks are single calls, under the guard
    assert all(line["purpose"] == "narrative-pilot" for line in lines)


def test_a_reask_that_fixes_the_finding_keeps_it_and_the_fix_is_cached():
    (iri,) = three("f")[0][:1]
    bad = reading([("contributing_condition", LONG)], incident=iri)
    fixed = reading([("contributing_condition", "Crews found wall loss.")], incident=iri)
    replies = Replies(fixed)
    client = client_for(NarrativeBatches({iri: bad}), replies.create)
    run = narratives.extract(client, [iri], {iri: LONG_TEXT}, purpose="narrative-pilot", poll_seconds=0)
    assert len(replies.calls) == 1 and run.dropped == {}
    assert [LONG_TEXT[f.start:f.end] for f in run.kept[iri].findings] == ["Crews found wall loss."]
    again = narratives.cached_readings([iri], {iri: LONG_TEXT})  # no client: the corrected reading is what is cached
    assert again.kept == run.kept and again.dropped == {}


def test_the_first_reading_stays_beside_its_reask():
    (iri,) = three("b")[0][:1]
    bad = reading([("contributing_condition", LONG)], incident=iri)
    fixed = reading([("contributing_condition", "Crews found wall loss.")], category="EXCAVATION DAMAGE",
                    detail="EXCAVATION DAMAGE BY THIRD PARTY", incident=iri)
    client = client_for(NarrativeBatches({iri: bad}), Replies(fixed).create)
    run = narratives.extract(client, [iri], {iri: LONG_TEXT}, purpose="narrative-pilot", poll_seconds=0)
    cached = narratives.cached_readings([iri], {iri: LONG_TEXT})  # no client: the re-ask is replayed from its own key
    for got in (run, cached):
        assert got.first_cause[iri] == "CORROSION FAILURE" and got.kept[iri].cause_category == "EXCAVATION DAMAGE"
        assert (got.first_failed, got.reasked) == (1, 1)
    cache = ResultCache(narratives.CACHE_NAME)
    key = cache.key_for(narratives.requests_for([iri], {iri: LONG_TEXT}, narratives.load_prompt())[iri],
                        narratives.VERSION)
    assert narratives.parse_reply(cache.get(key)).cause_category == "CORROSION FAILURE"  # the first reply is untouched
    assert narratives.parse_reply(cache.get(key + "-reask-1")).cause_category == "EXCAVATION DAMAGE"
    assert cache.get(key + "-reask-2") is None
    assert cached.batch_run[iri] and cached.batch_run[iri] == run.batch_run[iri]  # the batch that read it


def test_a_reading_the_reasks_cannot_fix_is_marked_so_later_runs_do_not_ask_again():
    (iri,) = three("g")[0][:1]
    asked = []

    def unparseable(**params):
        asked.append(params)
        return message(text="not json", u=usage(900, 150))

    client = client_for(NarrativeBatches({iri: reading([("action_taken", LONG)], incident=iri)}), unparseable)
    first = narratives.extract(client, [iri], {iri: LONG_TEXT}, purpose="narrative-pilot", poll_seconds=0)
    again = narratives.extract(client, [iri], {iri: LONG_TEXT}, purpose="narrative-pilot", poll_seconds=0)
    assert len(asked) == 1 and first.kept == again.kept  # the second run did not pay for another try
    assert again.kept[iri].findings == [] and [d.reason for d in again.dropped[iri]] == [narratives.SHACL]


def test_without_a_client_a_failing_finding_is_dropped_and_logged():
    (iri,) = three("c")[0][:1]
    narratives.extract(client_for(NarrativeBatches({iri: reading([("action_taken", LONG)], incident=iri)}),
                                  Replies(reading([("action_taken", LONG)]), reading([("action_taken", LONG)])).create),
                       [iri], {iri: LONG_TEXT}, purpose="narrative-pilot", poll_seconds=0)
    cached = narratives.cached_readings([iri], {iri: LONG_TEXT})
    assert cached.kept[iri].findings == [] and [d.reason for d in cached.dropped[iri]] == [narratives.SHACL]


# --- the live test ---

@pytest.mark.llm
def test_three_narratives_live(monkeypatch):
    """Three tiny invented narratives through the live Haiku 5.5, unbatched: each reply fits the schema, and every
    kept quote is in its text. Under $0.002. Skipped without credentials."""
    client = calls.make_client()
    if not client.auth_headers:
        pytest.skip("no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env)")
    from phmsa_kg.llm.trace import Trace, new_run_id

    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")  # the live test spends from the real, shared log
    monkeypatch.setattr(spend, "USAGE_LOG", config.cache_dir() / "llm-usage.jsonl")
    invented = [("Operator found a pinhole leak at a coated section of the 8 inch line during a patrol. The leak was "
                 "clamped. Earlier inspections had not shown metal loss there."),
                "A contractor's backhoe struck the pipe during a fence repair. No locate request had been made.",
                "A relief valve stuck open during start-up and released product to the sump. The valve was replaced."]
    prompt = narratives.load_prompt()
    for n, text in enumerate(invented):
        iri = incident_iri("hl", f"live{n}")
        request = narratives.narrative_request(iri, text, prompt)
        got = calls.create_validated(client, schemas.NarrativeReading, purpose="smoke", role="extract",
                                     trace=Trace(new_run_id(), "smoke", build_id="live"),
                                     prompt_version=narratives.VERSION, **request["params"])
        kept, _ = narratives.check_reading(got, text, narratives.CAUSES, incident=iri)
        assert kept is not None and all(text[f.start:f.end] for f in kept.findings)


# --- the commands ---

def pilot_inputs(monkeypatch, iris, texts):
    monkeypatch.setattr(narratives, "pilot_iris", lambda path=None: iris)
    monkeypatch.setattr(narratives, "texts_for", lambda wanted=None, raw_dir=None: dict(texts))


def test_extract_narratives_without_credentials_sends_nothing(monkeypatch, capsys):
    from phmsa_kg import cli

    iris, _ = three("z")
    pilot_inputs(monkeypatch, iris, {iri: CLEAN for iri in iris})
    monkeypatch.setattr(calls, "make_client", lambda: SimpleNamespace(auth_headers={}, messages=None))
    assert cli.main(["extract", "narratives", "--pilot"]) == 1
    assert "credentials" in capsys.readouterr().err


def test_extract_narratives_prints_counts_only(monkeypatch, capsys):
    from phmsa_kg import cli

    iris, texts = three("y")
    texts = {iri: f"SENTINEL-NARRATIVE-9921 {CLEAN}" for iri in iris}
    batch = NarrativeBatches({iri: reading([("action_taken", "SENTINEL-NARRATIVE-9921")], incident=iri) for iri in iris})
    pilot_inputs(monkeypatch, iris, texts)
    monkeypatch.setattr(calls, "make_client", lambda: SimpleNamespace(auth_headers={"x": "y"},
                                                                       messages=SimpleNamespace(batches=batch)))
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    assert cli.main(["extract", "narratives", "--pilot"]) == 0
    printed = capsys.readouterr()
    assert "3 narratives" in printed.out and "SENTINEL" not in printed.out + printed.err
    assert {json.loads(line)["purpose"] for line in spend.USAGE_LOG.read_text().splitlines()
            if '"kind"' not in line} == {"narrative-pilot"}


def test_extract_narratives_never_sends_a_text_with_an_unreviewed_name(monkeypatch, capsys):
    from phmsa_kg import cli

    iris, _ = three("w")
    pilot_inputs(monkeypatch, iris, {iris[0]: "Mr. Zzyzx Quibble called the control room."})
    monkeypatch.setattr(calls, "make_client", lambda: pytest.fail("a client was made"))
    assert cli.main(["extract", "narratives", "--pilot"]) == 1
    err = capsys.readouterr().err
    assert "1 name candidates not reviewed" in err and "Zzyzx" not in err


def test_reading_all_needs_the_decision(monkeypatch, tmp_path, capsys):
    from phmsa_kg import cli

    monkeypatch.setattr(config, "NARRATIVE_DECISION_FILE", tmp_path / "narrative-decision.json")
    monkeypatch.setattr(calls, "make_client", lambda: pytest.fail("a client was made"))
    assert cli.main(["extract", "narratives", "--all"]) == 1
    assert "read all" in capsys.readouterr().err
    (tmp_path / "narrative-decision.json").write_text(json.dumps({"decision": "stop"}))
    assert cli.main(["extract", "narratives", "--all"]) == 1
