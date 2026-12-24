import itertools
import json
import subprocess
from types import SimpleNamespace

import pytest

from phmsa_kg import config
from phmsa_kg.llm import batches, calls, costs, pricing, spend
from phmsa_kg.llm.cache import ResultCache
from phmsa_kg.llm.trace import Trace, new_run_id

MODEL = "claude-haiku-5-5"
SENTINEL = "SENTINEL-TEXT-7731"


def usage(i=0, o=0, w=0, r=0):
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_creation_input_tokens=w, cache_read_input_tokens=r)


def message(stop="end_turn", text="ok", u=None):
    return SimpleNamespace(usage=u or usage(1000, 200), stop_reason=stop,
                           content=[SimpleNamespace(type="text", text=text)])


class FakeClient:
    def __init__(self, replies=()):
        self.replies = iter(replies)
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return next(self.replies)


def raw_lines():
    return [json.loads(line) for line in spend.USAGE_LOG.read_text().splitlines()]


def log_lines():
    """The logged calls: reservations and releases are bookkeeping."""
    return [line for line in raw_lines() if "kind" not in line]


def params(text="hello", **extra):
    return {"model": MODEL, "max_tokens": 100, "messages": [{"role": "user", "content": text}], **extra}


def trace():
    return Trace(new_run_id(), "smoke", build_id="test-build")


# --- the shared cache directory ---

def test_two_checkouts_share_one_usage_log(tmp_path, monkeypatch):
    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")
    main = tmp_path / "main"
    main.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=main, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=main, check=True)
    other = tmp_path / "other"
    subprocess.run([*git, "worktree", "add", "-q", str(other)], cwd=main, check=True)
    assert config.cache_dir(main) == config.cache_dir(other) == (main / "data" / "cache").resolve()
    monkeypatch.setenv("PHMSA_KG_CACHE_DIR", str(tmp_path / "elsewhere"))
    assert config.cache_dir(other) == tmp_path / "elsewhere"


def test_cache_dir_falls_back_outside_git(tmp_path, monkeypatch):
    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")
    assert config.cache_dir(tmp_path) == config.DATA_DIR / "cache"


# --- pricing ---

def test_cost_counts_cache_tokens_and_the_long_prompt_price():
    assert pricing.cost(MODEL, usage(i=100_000, o=100_000)) == pytest.approx(0.01 + 0.05)  # exactly 100,000 is short
    assert pricing.cost(MODEL, usage(i=100_001, o=0)) == pytest.approx(100_001 * 0.50 / 1e6)
    long = pricing.cost(MODEL, usage(i=120_000, o=10_000))  # over 100,000 prompt tokens
    assert long == pytest.approx(120_000 * 0.50 / 1e6 + 10_000 * 2.50 / 1e6)
    cached = pricing.cost(MODEL, usage(i=1000, o=100, w=2000, r=3000))
    assert cached == pytest.approx((1000 * 0.10 + 2000 * 0.125 + 3000 * 0.01 + 100 * 0.50) / 1e6)
    assert pricing.cost(MODEL, usage(i=1000, o=100, r=200_000)) == pytest.approx(
        (1000 * 0.50 + 200_000 * 0.05 + 100 * 2.50) / 1e6)  # the cache read counts toward the long prompt
    assert pricing.cost(MODEL, usage(i=1000, o=100), batch=True) == pytest.approx(
        pricing.cost(MODEL, usage(i=1000, o=100)) / 2)
    assert pricing.cost(MODEL, SimpleNamespace(input_tokens=5, output_tokens=5)) > 0  # no cache fields


# --- the guard ---

def test_record_logs_all_four_counts_and_the_cost():
    cost = spend.record(usage(10, 20, 30, 40), model=MODEL, purpose="smoke", run_id="r1")
    entry = log_lines()[0]
    assert (entry["input_tokens"], entry["output_tokens"], entry["cache_creation_input_tokens"],
            entry["cache_read_input_tokens"]) == (10, 20, 30, 40)
    assert entry["cost"] == pytest.approx(cost) and entry["purpose"] == "smoke" and entry["batch"] is False
    assert spend.spent() == pytest.approx(cost) and spend.spent("judge") == 0


def test_guard_refuses_a_batch_that_would_pass_the_stop():
    spend.USAGE_LOG.write_text(json.dumps({"cost": 24.99, "purpose": "earlier"}) + "\n")
    spend.guard(0.005, "qa")
    big = spend.estimate(100_000, 100_000, MODEL, batch=True)
    assert big > 0.01
    with pytest.raises(spend.BudgetExceeded, match="stop"):
        spend.guard(big, "qa")


def test_guard_refuses_past_a_purpose_ceiling():
    ceiling = spend.CEILINGS["narrative-pilot"]
    spend.USAGE_LOG.write_text(json.dumps({"cost": ceiling - 0.01, "purpose": "narrative-pilot"}) + "\n")
    spend.guard(0.005, "narrative-pilot")
    with pytest.raises(spend.BudgetExceeded, match="narrative-pilot"):
        spend.guard(0.02, "narrative-pilot")
    spend.guard(0.02, "judge")  # another purpose has its own room
    with pytest.raises(spend.UnknownPurpose):
        spend.guard(0.0, "made-up")


def test_ceilings_match_the_budget_table():
    assert spend.CEILINGS == {"smoke": 0.5, "narrative-pilot": 0.25, "narrative-all": 3.0, "order-outcomes": 0.25,
                              "investigation": 4.0, "judge": 0.5, "qa": 6.0, "visitors": 10.0}
    assert spend.STOP_AT == 25.0


def test_a_tab_adds_up_the_calls_inside_it_and_refuses_the_one_that_could_pass_its_limit():
    with spend.tab(0.10) as tab:
        spend.guard(0.10, "smoke")
        cost = spend.record(usage(10, 20, 30, 40), model=MODEL, purpose="smoke", run_id="r1")
        assert tab.spent == pytest.approx(cost) and cost > 0
        with pytest.raises(spend.BudgetExceeded, match="This question"):
            spend.guard(0.10, "smoke")
    spend.guard(0.10, "smoke")  # outside the block only the purpose's own ceiling holds
    spend.record(usage(10, 20, 30, 40), model=MODEL, purpose="smoke", run_id="r2")
    assert tab.spent == pytest.approx(cost)


def test_estimate_is_the_worst_case_and_batches_are_half():
    full = spend.estimate(1000, 2000, MODEL)
    assert full == pytest.approx((1000 * 0.10 + 2000 * 0.50) / 1e6)
    assert spend.estimate(1000, 2000, MODEL, batch=True) == pytest.approx(full / 2)
    assert spend.estimate(150_000, 1000, MODEL) == pytest.approx((150_000 * 0.50 + 1000 * 2.50) / 1e6)


# --- calls.create ---

def test_a_failed_call_is_still_recorded():
    for stop in ("refusal", "max_tokens"):
        client = FakeClient([message(stop)])
        with pytest.raises(calls.Refused if stop == "refusal" else calls.Truncated):
            calls.create(client, purpose="smoke", role="t", trace=trace(), prompt_version="v1", **params())
    assert len(log_lines()) == 2 and all(line["cost"] > 0 for line in log_lines())


def test_a_refusal_is_logged_for_review_and_costed():
    client = FakeClient([message("refusal", text=SENTINEL)])
    with pytest.raises(calls.Refused):
        calls.create(client, purpose="smoke", role="t", trace=trace(), prompt_version="v1", custom_id="C1",
                     **params(SENTINEL))
    refusals = config.cache_dir() / "review" / "refusals.jsonl"
    entry = json.loads(refusals.read_text())
    assert entry["purpose"] == "smoke" and entry["custom_id"] == "C1" and len(entry["request_hash"]) == 64
    assert SENTINEL not in refusals.read_text()
    assert log_lines()[0]["cost"] == pytest.approx(1000 * 0.10 / 1e6 + 200 * 0.50 / 1e6)


@pytest.mark.parametrize("bad", [{"temperature": 0.2}, {"top_p": 0.9}, {"top_k": 5},
                                 {"thinking": {"type": "enabled", "budget_tokens": 1000}},
                                 {"tool_choice": {"type": "tool", "name": "x"}},
                                 {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "{"}]}])
def test_forbidden_parameters_and_prefill_never_reach_the_api(bad):
    client = FakeClient([message()])
    with pytest.raises(calls.ForbiddenParameter):
        calls.create(client, purpose="smoke", role="t", trace=trace(), prompt_version="v1", **{**params(), **bad})
    assert client.calls == [] and not spend.USAGE_LOG.exists()


def test_create_guards_before_sending():
    spend.USAGE_LOG.write_text(json.dumps({"cost": 25.0, "purpose": "smoke"}) + "\n")
    client = FakeClient([message()])
    with pytest.raises(spend.BudgetExceeded):
        calls.create(client, purpose="smoke", role="t", trace=trace(), prompt_version="v1", **params())
    assert client.calls == []


def test_create_returns_the_message_and_traces_the_step():
    t = trace()
    client = FakeClient([message(u=usage(1000, 200, 0, 300))])
    out = calls.create(client, purpose="smoke", role="writer", trace=t, prompt_version="brief-v1",
                       **params(output_config={"effort": "high"}))
    assert out.stop_reason == "end_turn"
    line = json.loads((config.cache_dir() / "traces" / f"{t.run_id}.jsonl").read_text())
    assert (line["role"], line["model"], line["effort"], line["input_tokens"], line["output_tokens"],
            line["cache_read_tokens"], line["build_id"], line["prompt_version"]) == (
        "writer", MODEL, "high", 1000, 200, 300, "test-build", "brief-v1")
    assert line["run_id"] == t.run_id and "latency_ms" in line


def test_client_retries_twice(monkeypatch):
    assert calls.make_client(api_key="x").max_retries == 2
    seen = {}
    monkeypatch.setattr(calls.anthropic, "Anthropic", lambda **kw: seen.update(kw))
    calls.make_client(max_retries=5, api_key="x")
    assert seen["max_retries"] == 5


def test_a_schema_miss_is_retried_once():
    from pydantic import BaseModel

    class Out(BaseModel):
        n: int

    client = FakeClient([message(text='{"n": "x"}'), message(text='{"n": 3}')])
    got = calls.create_validated(client, Out, purpose="smoke", role="t", trace=trace(), prompt_version="v1",
                                 **params())
    assert got.n == 3 and len(client.calls) == 2
    retry = client.calls[1]["messages"]
    assert retry[-1]["role"] == "user" and "schema" in retry[-1]["content"]  # the error goes back, no prefill

    client = FakeClient([message(text="{}"), message(text="{}")])
    with pytest.raises(calls.SchemaMiss):
        calls.create_validated(client, Out, purpose="smoke", role="t", trace=trace(), prompt_version="v1",
                               custom_id="C9", **params(SENTINEL))
    misses = config.cache_dir() / "review" / "schema-misses.jsonl"
    assert json.loads(misses.read_text())["custom_id"] == "C9" and SENTINEL not in misses.read_text()


# --- traces ---

def test_trace_lines_hold_no_text():
    t = trace()
    client = FakeClient([message(text=f"answer {SENTINEL}")])
    calls.create(client, purpose="smoke", role="t", trace=t, prompt_version="v1",
                 system=f"system {SENTINEL}", **params(SENTINEL))
    t.tool_step(role="t", name="rank_operators", args={"state": SENTINEL}, result=f"result {SENTINEL}",
                latency=0.1, prompt_version="v1")
    path = config.cache_dir() / "traces" / f"{t.run_id}.jsonl"
    assert SENTINEL not in path.read_text()
    tool = json.loads(path.read_text().splitlines()[-1])
    assert tool["tool"] == "rank_operators" and len(tool["args_hash"]) == 16
    assert tool["result_bytes"] == len(f"result {SENTINEL}".encode())
    assert tool["build_id"] == "test-build" and tool["prompt_version"] == "v1"


def test_run_ids_look_like_the_plan_says():
    import re

    assert re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{4}", new_run_id())


# --- the result cache and batches ---

def test_cached_results_cost_nothing_on_a_rerun():
    cache = ResultCache("test")
    batch = FakeBatches({"a": ["ok"]})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    first = batches.run_batch(client, {"a": params("one")}, purpose="smoke", cache=cache, prompt_version="v1",
                              poll_seconds=0)
    again = batches.run_batch(client, {"a": params("one")}, purpose="smoke", cache=cache, prompt_version="v1",
                              poll_seconds=0)
    assert first == again and batch.created == 1 and len(log_lines()) == 1
    for change in ({"prompt_version": "v2"}, {"requests": {"a": params("two")}},
                   {"requests": {"a": params("one", output_config={"format": {"type": "json_schema"}})}}):
        batch.script["a"] = ["ok"]
        before = batch.created
        batches.run_batch(client, **{"requests": {"a": params("one")}, "prompt_version": "v1", **change},
                          purpose="smoke", cache=cache, poll_seconds=0)
        assert batch.created == before + 1
    other_model = {"a": {**params("one"), "model": "claude-other"}}
    assert cache.get(cache.key_for(other_model["a"], "v1")) is None


class FakeBatches:
    """script: custom_id -> outcomes in turn, each 'ok', 'error', 'expired', 'refusal' or 'truncated'."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.created = 0
        self.submitted: list[list[str]] = []
        self.statuses = iter(["in_progress", "ended"] * 20)
        self.current: list[str] = []

    def create(self, requests):
        self.created += 1
        self.current = [r["custom_id"] for r in requests]
        self.submitted.append(list(self.current))
        return SimpleNamespace(id=f"b{self.created}")

    def retrieve(self, batch_id):
        return SimpleNamespace(processing_status=next(self.statuses))

    def results(self, batch_id):
        for custom_id in reversed(self.current):  # any order
            outcome = self.script[custom_id].pop(0)
            if outcome in ("error", "expired", "canceled"):
                result = SimpleNamespace(type={"error": "errored"}.get(outcome, outcome))
            else:
                stop = {"ok": "end_turn", "refusal": "refusal", "truncated": "max_tokens"}[outcome]
                result = SimpleNamespace(type="succeeded", message=message(stop, text=f"text-{custom_id}"))
            yield SimpleNamespace(custom_id=custom_id, result=result)


def test_only_failed_ids_are_resubmitted():
    batch = FakeBatches({"a": ["ok"], "b": ["error", "expired", "ok"], "c": ["expired", "ok"], "d": ["ok"]})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    out = batches.run_batch(client, {k: params(k) for k in "abcd"}, purpose="smoke", cache=ResultCache("t"),
                            prompt_version="v1", poll_seconds=0)
    assert sorted(out) == ["a", "b", "c", "d"] and out["b"]["content"][0]["text"] == "text-b"
    assert [sorted(s) for s in batch.submitted] == [["a", "b", "c", "d"], ["b", "c"], ["b"]]
    assert all(line["batch"] for line in log_lines()) and len(log_lines()) == 4
    assert log_lines()[0]["cost"] == pytest.approx((1000 * 0.10 + 200 * 0.50) / 1e6 / 2)


def test_a_batch_gives_up_after_two_resubmissions():
    batch = FakeBatches({"a": ["error", "error", "error"]})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    out = batches.run_batch(client, {"a": params("a")}, purpose="smoke", cache=ResultCache("t"),
                            prompt_version="v1", poll_seconds=0)
    assert out == {} and batch.created == 3


def test_a_batch_refusal_is_logged_not_cached_nor_resubmitted():
    batch = FakeBatches({"a": ["refusal"], "b": ["truncated"], "c": ["ok"]})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    out = batches.run_batch(client, {k: params(k) for k in "abc"}, purpose="smoke", cache=ResultCache("t"),
                            prompt_version="v1", poll_seconds=0)
    assert list(out) == ["c"] and batch.created == 1 and len(log_lines()) == 3  # refused and cut-off calls cost money
    entry = json.loads((config.cache_dir() / "review" / "refusals.jsonl").read_text())
    assert entry["custom_id"] == "a" and entry["purpose"] == "smoke"


def test_a_batch_that_would_pass_the_stop_is_never_submitted():
    spend.USAGE_LOG.write_text(json.dumps({"cost": 24.999, "purpose": "earlier"}) + "\n")
    batch = FakeBatches({"a": ["ok"]})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    with pytest.raises(spend.BudgetExceeded):
        batches.run_batch(client, {"a": params("a" * 40_000, max_tokens=100_000)}, purpose="qa",
                          cache=ResultCache("t"), prompt_version="v1", poll_seconds=0)
    assert batch.created == 0


def _client(batch):
    return SimpleNamespace(messages=SimpleNamespace(batches=batch))


class Interrupted(RuntimeError):
    pass


def test_an_interrupted_batch_is_counted_and_resumed():
    batch = FakeBatches({"a": ["ok"], "b": ["ok"]})
    client = _client(batch)
    original = batch.retrieve

    def crash(batch_id):
        raise Interrupted

    batch.retrieve = crash
    reqs = {k: params(k) for k in "ab"}
    with pytest.raises(Interrupted):
        batches.run_batch(client, reqs, purpose="smoke", cache=ResultCache("t"), prompt_version="v1", poll_seconds=0)
    worst = 2 * spend.estimate(spend.prompt_estimate(params("a")), 100, MODEL, batch=True)
    assert batch.created == 1 and spend.spent() == pytest.approx(worst) and spend.spent("smoke") == pytest.approx(worst)
    assert len(list((config.cache_dir() / "batches").glob("*.json"))) == 1
    batch.retrieve = original
    out = batches.run_batch(client, reqs, purpose="smoke", cache=ResultCache("t"), prompt_version="v1",
                            poll_seconds=0)
    assert sorted(out) == ["a", "b"] and batch.created == 1  # resumed b1, create not called again
    actual = 2 * (1000 * 0.10 + 200 * 0.50) / 1e6 / 2
    assert spend.spent() == pytest.approx(actual) and spend.spent("smoke") == pytest.approx(actual)
    assert not list((config.cache_dir() / "batches").glob("*.json"))


def test_a_batch_that_never_ends_times_out_and_stays_resumable():
    batch = FakeBatches({"a": ["ok"]})
    client = _client(batch)
    batch.statuses = itertools.repeat("in_progress")  # the stand-in never ends
    with pytest.raises(batches.BatchTimeout):
        batches.run_batch(client, {"a": params("a")}, purpose="smoke", cache=ResultCache("t"),
                          prompt_version="v1", poll_seconds=0, max_wait_seconds=0.05)
    assert batch.created == 1 and spend.spent() > 0  # the reservation stays
    assert len(list((config.cache_dir() / "batches").glob("*.json"))) == 1
    batch.statuses = iter(["ended"])
    out = batches.run_batch(client, {"a": params("a")}, purpose="smoke", cache=ResultCache("t"),
                            prompt_version="v1", poll_seconds=0, max_wait_seconds=5)
    assert list(out) == ["a"] and batch.created == 1


def test_a_failed_submit_releases_its_reservation():
    batch = FakeBatches({"a": ["ok"]})

    def refuse(requests):
        raise Interrupted

    batch.create = refuse
    with pytest.raises(Interrupted):
        batches.run_batch(_client(batch), {"a": params("a")}, purpose="smoke", cache=ResultCache("t"),
                          prompt_version="v1", poll_seconds=0)
    assert spend.spent() == 0 and not list((config.cache_dir() / "batches").glob("*.json"))
    assert any(line.get("kind") == "release" for line in raw_lines())


def test_a_corrupt_usage_log_line_stops_spending(tmp_path):
    spend.USAGE_LOG.write_text(json.dumps({"cost": 1.0}) + "\n{not json\n")
    for bad in ("{not json", json.dumps({"purpose": "x"})):
        spend.USAGE_LOG.write_text(json.dumps({"cost": 1.0}) + "\n" + bad + "\n")
        with pytest.raises(spend.BudgetExceeded, match="usage log line 2 is unreadable"):
            spend.spent()
        with pytest.raises(spend.BudgetExceeded, match="line 2"):
            costs.cost_report(spend.USAGE_LOG, tmp_path)


def test_estimate_uses_the_long_tier_near_the_limit_and_the_cache_write_rate():
    near = int(0.8 * pricing.LONG_PROMPT) + 1
    assert spend.estimate(near, 1000, MODEL) == pytest.approx((near * 0.50 + 1000 * 2.50) / 1e6)
    assert spend.estimate(1000, 100, MODEL, cache=True) == pytest.approx((1000 * 0.125 + 100 * 0.50) / 1e6)
    assert spend.estimate(near, 0, MODEL, cache=True) == pytest.approx(near * 0.625 / 1e6)
    cached = params(system=[{"type": "text", "text": "x", "cache_control": {"type": "ephemeral"}}])
    assert spend.has_cache_control(cached) and not spend.has_cache_control(params())


def test_create_guards_with_the_cache_write_price(monkeypatch):
    seen = []
    monkeypatch.setattr(spend, "guard", lambda estimate, purpose: seen.append(estimate))
    text = "x" * 60_000
    p = params(system=[{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}])
    plain = params(system=[{"type": "text", "text": text}])
    calls.create(FakeClient([message()]), purpose="smoke", role="t", trace=trace(), prompt_version="v1", **p)
    calls.create(FakeClient([message()]), purpose="smoke", role="t", trace=trace(), prompt_version="v1", **plain)
    assert seen[0] > seen[1] * 1.2


def test_the_cache_writes_atomically_and_keys_on_tools_tokens_and_effort(monkeypatch):
    import os

    cache = ResultCache("t")
    replaced = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (replaced.append((str(a), str(b))), real(a, b))[1])
    key = cache.key_for(params(), "v1")
    cache.put(key, {"x": 1})
    assert replaced and replaced[0][0] != replaced[0][1] and cache.get(key) == {"x": 1}
    assert not [p for p in cache.path(key).parent.iterdir() if p.suffix != ".json"]
    base = cache.key_for(params(), "v1")
    for change in ({"tools": [{"name": "t"}]}, {"max_tokens": 5}, {"output_config": {"effort": "high"}}):
        assert cache.key_for({**params(), **change}, "v1") != base


def test_a_canceled_result_is_resubmitted_like_an_expired_one():
    batch = FakeBatches({"a": ["canceled", "ok"]})
    out = batches.run_batch(_client(batch), {"a": params("a")}, purpose="smoke", cache=ResultCache("t"),
                            prompt_version="v1", poll_seconds=0)
    assert list(out) == ["a"] and batch.created == 2


def test_a_truncated_batch_reply_is_logged_for_review_without_text():
    batch = FakeBatches({"b": ["truncated"]})
    out = batches.run_batch(_client(batch), {"b": params("b")}, purpose="smoke", cache=ResultCache("t"),
                            prompt_version="v1", poll_seconds=0)
    assert out == {}
    entry = json.loads((config.cache_dir() / "review" / "truncations.jsonl").read_text())
    assert entry["custom_id"] == "b" and entry["purpose"] == "smoke" and "request_hash" in entry
    assert "text-b" not in json.dumps(entry)


def test_a_result_for_an_unknown_custom_id_is_skipped():
    batch = FakeBatches({"a": ["ok"]})
    original = batch.results

    def extra(batch_id):
        yield SimpleNamespace(custom_id="stray", result=SimpleNamespace(type="succeeded", message=message()))
        yield from original(batch_id)

    batch.results = extra
    out = batches.run_batch(_client(batch), {"a": params("a")}, purpose="smoke", cache=ResultCache("t"),
                            prompt_version="v1", poll_seconds=0)
    assert list(out) == ["a"] and batch.created == 1


def test_an_unknown_model_is_named_not_a_key_error():
    with pytest.raises(pricing.UnknownModel, match="claude-nope"):
        spend.estimate(10, 10, "claude-nope")
    assert issubclass(pricing.UnknownModel, ValueError)


# --- the cost report ---

def test_cost_report_sums_by_purpose(tmp_path):
    log = tmp_path / "usage.jsonl"
    rows = [("2026-11-01T10:00:00+00:00", "smoke", 0.10, "r1"), ("2026-11-01T11:00:00+00:00", "qa", 0.25, "r2"),
            ("2026-11-02T09:00:00+00:00", "qa", 0.15, "r2")]
    log.write_text("\n".join(json.dumps({"at": at, "model": MODEL, "purpose": p, "cost": c, "run_id": rid,
                                         "input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 50,
                                         "cache_creation_input_tokens": 5}) for at, p, c, rid in rows) + "\n")
    traces = tmp_path / "traces"
    traces.mkdir()
    t = Trace("r2", "qa", build_id="b", traces_dir=traces)
    t.tool_step(role="x", name="rank_operators", args={}, result="{}", latency=2.0, prompt_version="v1")
    t.model_step(role="x", model=MODEL, effort="medium", usage=usage(1, 1), latency=3.0, prompt_version="v1")
    report = costs.cost_report(log, traces)
    assert "| qa | $0.40 |" in report and "| smoke | $0.10 |" in report
    assert "| 2026-11-01 | $0.35 |" in report and "| 2026-11-02 | $0.15 |" in report
    assert f"| {MODEL} | $0.50 |" in report and "$0.50" in report
    assert "| r2 | 1 | 1 |" in report  # model calls and tool calls
    assert costs.cost_report(tmp_path / "none.jsonl", traces).startswith("# LLM costs")


def test_cli_costs_prints_and_writes(tmp_path, capsys, monkeypatch):
    from phmsa_kg import cli

    spend.record(usage(10, 10), model=MODEL, purpose="smoke", run_id="r1")
    monkeypatch.setattr(cli, "COSTS_FILE", tmp_path / "costs.md")
    assert cli.main(["costs"]) == 0 and "smoke" in capsys.readouterr().out
    assert not (tmp_path / "costs.md").exists()
    assert cli.main(["costs", "--write"]) == 0 and "smoke" in (tmp_path / "costs.md").read_text()


# --- the live test ---

@pytest.mark.llm
def test_a_cached_prefix_is_read_and_priced(monkeypatch):
    client = calls.make_client()
    if not client.auth_headers:
        pytest.skip("no Anthropic credentials (set ANTHROPIC_API_KEY in the environment or .env)")
    system = [{"type": "text", "cache_control": {"type": "ephemeral"},
               "text": "You answer in one word. " + "Pipeline safety is about keeping the product in the pipe. " * 60}]
    t = Trace(new_run_id(), "smoke", build_id="live")
    monkeypatch.delenv("PHMSA_KG_CACHE_DIR")  # the live test spends from the real, shared log
    monkeypatch.setattr(spend, "USAGE_LOG", config.cache_dir() / "llm-usage.jsonl")
    replies = [calls.create(client, purpose="smoke", role="t", trace=t, prompt_version="live-v1", model=MODEL,
                            max_tokens=50, system=system, messages=[{"role": "user", "content": "Say hi."}])
               for _ in range(2)]
    assert replies[1].usage.cache_read_input_tokens > 0
    assert log_lines()[-1]["cost"] == pytest.approx(pricing.cost(MODEL, replies[1].usage))


def test_a_batch_sends_ids_the_api_takes_and_keys_results_by_the_callers_ids():
    # the API takes custom IDs of at most 64 letters, digits, - and _; the extractors key requests by record IRI
    import re

    iris = [f"https://example.org/phmsa-knowledge-graph/id/incident/hl/2010{n:04d}" for n in range(3)]
    batch = FakeBatches({batches.wire_id(iri): ["ok"] for iri in iris} | {"short_id": ["ok"]})
    client = SimpleNamespace(messages=SimpleNamespace(batches=batch))
    out = batches.run_batch(client, {key: params(key[-4:]) for key in [*iris, "short_id"]}, purpose="smoke",
                            cache=ResultCache("t"), prompt_version="v1", poll_seconds=0)
    assert sorted(out) == sorted([*iris, "short_id"])
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sent) for sent in batch.submitted[0])
    assert "short_id" in batch.submitted[0]  # an ID the API already takes is sent as it is
    assert out[iris[0]]["content"][0]["text"] == f"text-{batches.wire_id(iris[0])}"
