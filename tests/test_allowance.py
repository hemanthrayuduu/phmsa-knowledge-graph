"""The limits on visitors' questions. The clock, the store and the identity service are stand-ins; nothing is sent."""

import json
import threading

import httpx
import pytest

from phmsa_kg.agents import allowance
from phmsa_kg.agents.allowance import Allowance, BlobStore, Changed, CountUnavailable, FileStore, LimitReached


class Clock:
    day = "2026-12-24"

    def __call__(self):
        return self.day


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def counted(tmp_path, clock):
    return Allowance(FileStore(tmp_path / "count.json"), per_visitor=2, per_day=0.50, per_month=1.00, per_question=0.10,
                     today=clock)


def held(counted):
    return json.loads(counted.store.path.read_text())


def test_a_visitor_has_so_many_questions_a_day(counted, clock):
    assert counted.left("192.0.2.1").questions == 2
    for _ in range(2):
        counted.settle(counted.take("192.0.2.1"), "192.0.2.1", 0.01, counts=True)
    assert counted.left("192.0.2.1").questions == 0 and "questions for today" in counted.left("192.0.2.1").reason
    with pytest.raises(LimitReached, match="questions for today"):
        counted.take("192.0.2.1")
    assert counted.left("192.0.2.2").questions == 2  # another visitor has their own
    clock.day = "2026-12-25"
    assert counted.left("192.0.2.1").questions == 2


def test_a_question_is_held_at_its_worst_and_settled_at_its_cost(counted):
    hold = counted.take("a")
    assert held(counted)["held"] == {hold: 0.10} and held(counted)["spent"] == 0
    counted.settle(hold, "a", 0.02, counts=True)
    assert held(counted)["held"] == {} and held(counted)["spent"] == 0.02


def test_the_day_ends_before_its_dollars_are_passed_even_at_the_worst(counted):
    for visitor in "abcd":
        counted.settle(counted.take(visitor), visitor, 0.10, counts=True)
    counted.take("e")  # 0.40 spent and 0.10 held: the whole day
    assert "Today's budget" in counted.left("f").reason
    with pytest.raises(LimitReached, match="Today's budget"):
        counted.take("f")
    assert held(counted)["spent"] + sum(held(counted)["held"].values()) <= 0.50


def test_the_month_ends_too_and_the_next_starts_at_nothing(counted, clock):
    for day in ("2026-12-29", "2026-12-30"):
        clock.day = day
        for visitor in "abcde":
            counted.settle(counted.take(visitor), visitor, 0.10, counts=True)
    clock.day = "2026-12-31"
    assert "This month's budget" in counted.left("a").reason
    clock.day = "2027-01-01"
    assert counted.left("a").questions == 2


def test_a_question_that_got_no_answer_is_not_counted_as_asked_but_its_cost_is(counted):
    counted.settle(counted.take("a"), "a", 0.03, counts=False)
    assert counted.left("a").questions == 2 and held(counted)["spent"] == 0.03


def test_a_question_never_settled_stays_counted_at_its_worst_in_the_month(counted, clock):
    hold = counted.take("a")
    clock.day = "2026-12-25"
    counted.settle(hold, "a", 0.01, counts=True)  # it ran past midnight
    counted.take("b")
    assert held(counted)["before"] == 0.10 and held(counted)["spent"] == 0


def test_the_address_is_not_in_the_document_and_its_name_changes_every_day(counted, clock):
    counted.take("192.0.2.77")
    first = held(counted)
    assert "192.0.2.77" not in json.dumps(first)
    clock.day = "2026-12-25"
    counted.take("192.0.2.77")
    assert set(first["visitors"]).isdisjoint(held(counted)["visitors"])


def test_two_questions_at_once_are_both_counted(tmp_path):
    counted = Allowance(FileStore(tmp_path / "count.json"), per_visitor=100, per_day=100)
    failures = []

    def ask(visitor):
        try:
            for _ in range(5):
                counted.settle(counted.take(visitor), visitor, 0.01, counts=True)
        except CountUnavailable as failure:
            failures.append(failure)

    asking = [threading.Thread(target=ask, args=(name,)) for name in "ab"]
    for thread in asking:
        thread.start()
    for thread in asking:
        thread.join()
    assert not failures and held(counted)["spent"] == pytest.approx(0.10) and not held(counted)["held"]


def test_no_question_starts_when_the_count_cannot_be_kept(counted):
    counted.store.path.write_text("not json")
    with pytest.raises(CountUnavailable):
        counted.take("a")
    with pytest.raises(CountUnavailable):
        counted.left("a")


class Azure:
    """The identity service and one blob, with its ETag."""

    def __init__(self):
        self.document, self.tag, self.asked = None, 0, []

    def __call__(self, request):
        self.asked.append(request)
        if request.url.host == "identity.invalid":
            return httpx.Response(200, json={"access_token": "t0ken", "expires_on": "99999999999"})
        assert request.headers["Authorization"] == "Bearer t0ken"
        if request.method == "GET":
            if self.document is None:
                return httpx.Response(404)
            return httpx.Response(200, content=self.document, headers={"ETag": f'"{self.tag}"'})
        wanted = f'"{self.tag}"' if self.document is not None else None
        if request.headers.get("If-Match") != wanted or (wanted is None and request.headers["If-None-Match"] != "*"):
            return httpx.Response(412)
        self.document, self.tag = request.content, self.tag + 1
        return httpx.Response(201)


@pytest.fixture
def azure(monkeypatch):
    monkeypatch.setenv("IDENTITY_ENDPOINT", "http://identity.invalid/token")
    monkeypatch.setenv("IDENTITY_HEADER", "h")
    monkeypatch.setenv("AZURE_CLIENT_ID", "the-client")
    service = Azure()
    store = BlobStore("https://count.invalid/allowance/count.json", httpx.Client(transport=httpx.MockTransport(service)))
    return service, store


def test_the_blob_is_opened_with_the_managed_identity_and_replaced_only_when_unchanged(azure):
    service, store = azure
    counted = Allowance(store)
    counted.settle(counted.take("a"), "a", 0.02, counts=True)
    assert json.loads(service.document)["spent"] == 0.02
    token = [request for request in service.asked if request.url.host == "identity.invalid"]
    assert len(token) == 1  # asked for once, then kept
    assert token[0].url.params["client_id"] == "the-client" and token[0].headers["X-IDENTITY-HEADER"] == "h"
    _, version = store.read()
    store.write({"day": "x"}, version)
    with pytest.raises(Changed):
        store.write({"day": "y"}, version)


def test_a_blob_that_answers_with_an_error_stops_the_question(monkeypatch, azure):
    _, store = azure
    monkeypatch.setattr(store, "http", httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(403))))
    with pytest.raises(CountUnavailable):
        Allowance(store).take("a")


def test_the_setting_says_where_the_count_is(monkeypatch, tmp_path):
    monkeypatch.delenv(allowance.SETTING, raising=False)
    assert allowance.configured() is None
    monkeypatch.setenv(allowance.SETTING, str(tmp_path / "count.json"))
    assert isinstance(allowance.configured().store, FileStore)
    monkeypatch.setenv(allowance.SETTING, "https://count.invalid/allowance/count.json")
    assert isinstance(allowance.configured().store, BlobStore)
