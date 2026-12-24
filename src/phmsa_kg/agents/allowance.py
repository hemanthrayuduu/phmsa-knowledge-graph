"""What visitors of a public copy may ask: so many questions each a day, and so many dollars a day and a month for
everyone.

The count is one small JSON document for the current day (UTC) with the month's total. It is kept outside the app,
because a hosted app forgets everything when it stops: in a file, or in a blob in Azure Storage that the app opens with
its managed identity. A question is counted at its worst cost before it starts, and at its real cost when it ends, so a
crash can only count too much. When the count can't be read or written, no question starts.

A visitor is an internet address. The document holds a keyed hash of it, whose key is made up each day, and the next
day's document replaces it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

SETTING = "PHMSA_KG_ALLOWANCE"  # where the count is kept: a file's path, or a blob's https address
PER_VISITOR = 5  # questions a day
PER_DAY = 1.00  # dollars, for everyone together
PER_MONTH = 10.00  # dollars, for everyone together
PER_QUESTION = 0.10  # dollars: a question stops there; the dearest of 1,378 logged ones cost $0.04
TRIES = 5
_one_at_a_time = threading.Lock()  # one process serves the page; a second one is caught by the document's version


class LimitReached(RuntimeError):
    """No question may start now, and the reason, in words for the visitor."""


class CountUnavailable(RuntimeError):
    """The count can't be read or written, so no question starts."""


class Changed(Exception):
    """Someone else wrote the document since it was read."""


class Store(Protocol):
    def read(self) -> tuple[dict[str, Any] | None, str | None]:
        """The document and its version, or two Nones when there is none."""

    def write(self, document: dict[str, Any], version: str | None) -> None:
        """Replace the document. Raises Changed when `version` isn't the one held."""


class FileStore:
    """The count in a file, for a copy on one machine that one process serves."""

    def __init__(self, path: Path):
        self.path = path

    def read(self) -> tuple[dict[str, Any] | None, str | None]:
        if not self.path.exists():
            return None, None
        text = self.path.read_text()
        return json.loads(text), hashlib.sha256(text.encode()).hexdigest()

    def write(self, document: dict[str, Any], version: str | None) -> None:
        if self.read()[1] != version:
            raise Changed
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".new")
        new.write_text(json.dumps(document))
        new.replace(self.path)


class BlobStore:
    """The count in one Azure blob, opened with the app's managed identity: no key and no password."""

    def __init__(self, address: str, http: httpx.Client | None = None):
        self.address = address
        self.http = http or httpx.Client(timeout=10)
        self._token, self._until = "", 0.0

    def _headers(self) -> dict[str, str]:
        if time.time() > self._until - 300:
            query = {"resource": "https://storage.azure.com", "api-version": "2019-08-01"}
            if os.environ.get("AZURE_CLIENT_ID"):
                query["client_id"] = os.environ["AZURE_CLIENT_ID"]
            answer = self.http.get(os.environ["IDENTITY_ENDPOINT"], params=query,
                                   headers={"X-IDENTITY-HEADER": os.environ["IDENTITY_HEADER"]})
            answer.raise_for_status()
            self._token, self._until = answer.json()["access_token"], float(answer.json()["expires_on"])
        return {"Authorization": f"Bearer {self._token}", "x-ms-version": "2023-11-03"}

    def read(self) -> tuple[dict[str, Any] | None, str | None]:
        answer = self.http.get(self.address, headers=self._headers())
        if answer.status_code == 404:
            return None, None
        answer.raise_for_status()
        return answer.json(), answer.headers["ETag"]

    def write(self, document: dict[str, Any], version: str | None) -> None:
        condition = {"If-Match": version} if version else {"If-None-Match": "*"}
        answer = self.http.put(self.address, content=json.dumps(document), headers={
            **self._headers(), **condition, "x-ms-blob-type": "BlockBlob", "Content-Type": "application/json"})
        if answer.status_code in (409, 412):
            raise Changed
        answer.raise_for_status()


@dataclass(frozen=True)
class Left:
    """What a visitor may still ask today. `reason` says why it is nothing."""

    questions: int
    reason: str = ""


VISITOR_DONE = f"You've asked your {PER_VISITOR} questions for today. The ready-made answers stay open."
DAY_DONE = "Today's budget for live questions is used up. It starts again at midnight UTC. The ready-made answers " \
           "stay open."


MONTH_DONE = "This month's budget for live questions is used up. The ready-made answers stay open."


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


class Allowance:
    def __init__(self, store: Store, per_visitor: int = PER_VISITOR, per_day: float = PER_DAY,
                 per_month: float = PER_MONTH, per_question: float = PER_QUESTION,
                 today: Callable[[], str] = _today):
        self.store, self.today = store, today
        self.per_visitor, self.per_question = per_visitor, per_question
        self.per_day, self.per_month = per_day, per_month

    def _read(self) -> tuple[dict[str, Any], str | None]:
        document, version = self.store.read()
        day = self.today()
        if document and document["day"] == day:
            return document, version
        before = 0.0  # what earlier days of this month cost, a hold that was never settled at its worst
        if document and document["day"][:7] == day[:7]:
            before = document["before"] + document["spent"] + sum(document["held"].values())
        return {"day": day, "key": secrets.token_hex(16), "before": round(before, 6), "spent": 0.0, "held": {},
                "visitors": {}}, version

    def _change(self, change: Callable[[dict[str, Any]], None]) -> None:
        for _ in range(TRIES):
            try:
                with _one_at_a_time:
                    document, version = self._read()
                    change(document)
                    return self.store.write(document, version)
            except Changed:
                continue
            except LimitReached:
                raise
            except Exception as failure:
                raise CountUnavailable(type(failure).__name__) from failure
        raise CountUnavailable("the count kept changing")

    def _left(self, document: dict[str, Any], visitor: str) -> Left:
        today = document["spent"] + sum(document["held"].values()) + self.per_question
        if document["before"] + today > self.per_month:
            return Left(0, MONTH_DONE)
        if today > self.per_day:
            return Left(0, DAY_DONE)
        questions = self.per_visitor - document["visitors"].get(_name(document, visitor), 0)
        return Left(questions) if questions > 0 else Left(0, VISITOR_DONE)

    def left(self, visitor: str) -> Left:
        """What this visitor may still ask today."""
        try:
            document, _ = self._read()
        except Exception as failure:
            raise CountUnavailable(type(failure).__name__) from failure
        return self._left(document, visitor)

    def take(self, visitor: str) -> str:
        """Count a question and hold its worst cost. Returns the hold's ID, for `settle`. Raises LimitReached."""
        hold = secrets.token_hex(8)

        def change(document: dict[str, Any]) -> None:
            left = self._left(document, visitor)
            if not left.questions:
                raise LimitReached(left.reason)
            name = _name(document, visitor)
            document["visitors"][name] = document["visitors"].get(name, 0) + 1
            document["held"][hold] = self.per_question

        self._change(change)
        return hold

    def settle(self, hold: str, visitor: str, cost: float, counts: bool) -> None:
        """Put what the question cost in place of its hold. One that doesn't count isn't one of the visitor's, but what
        it cost is counted. A question that ran past midnight stays counted at its worst, on the day it started."""
        def change(document: dict[str, Any]) -> None:
            held = document["held"].pop(hold, None)
            if held is None:
                return
            document["spent"] = round(document["spent"] + cost, 6)
            name = _name(document, visitor)
            if not counts and document["visitors"].get(name, 0) > 0:
                document["visitors"][name] -= 1

        self._change(change)


def _name(document: dict[str, Any], visitor: str) -> str:
    return hmac.new(document["key"].encode(), visitor.encode(), hashlib.sha256).hexdigest()[:16]


def configured() -> Allowance | None:
    """The allowance this copy is set up with, or None when it has no place to keep the count."""
    where = os.environ.get(SETTING, "").strip()
    if not where:
        return None
    return Allowance(BlobStore(where) if where.startswith("https://") else FileStore(Path(where)))
