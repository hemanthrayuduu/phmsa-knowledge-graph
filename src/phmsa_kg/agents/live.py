"""Live questions that run apart from the page that asked them. A page's connection can drop while the agents work: a
phone locks, a visitor reloads. The question goes on, and any page that knows its ID can follow it or read its answer.

The jobs are held in memory only, for an hour at most."""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

Tell = Callable[[str, Any], None]


class Stopped(BaseException):
    """The visitor gave the question up. Not an Exception, so nothing that handles a failed tool can hold it up."""


@dataclass
class Job:
    title: str
    began: float = field(default_factory=time.monotonic)
    ended: float | None = None
    steps: list[tuple[str, Any]] = field(default_factory=list)  # what `tell` heard, in order
    answer: Any = None
    failure: BaseException | None = None
    stopping: bool = False
    done: threading.Event = field(default_factory=threading.Event)

    def tell(self, what: str, detail: Any) -> None:
        if self.stopping:
            raise Stopped
        self.steps.append((what, detail))


class Jobs:
    def __init__(self, kept: int = 40, seconds: float = 3600):
        self.kept, self.seconds = kept, seconds  # how many finished jobs are kept, and for how long
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def begin(self, title: str, work: Callable[[Tell], Any]) -> str:
        """Start `work` in a thread of its own, and return the job's ID, which nobody can guess."""
        name, job = secrets.token_urlsafe(12), Job(title)

        def run() -> None:
            try:
                job.answer = work(job.tell)
            except BaseException as failure:  # noqa: BLE001  whoever follows the job says what went wrong
                job.failure = failure
            finally:
                job.ended = time.monotonic()
                job.done.set()

        with self._lock:
            self._clear()
            self._jobs[name] = job
        threading.Thread(target=run, name=f"question-{name}", daemon=True).start()
        return name

    def follow(self, name: str) -> Job | None:
        with self._lock:
            return self._jobs.get(name)

    def stop(self, name: str) -> None:
        """End a job at its next step. One that is done stays as it is."""
        job = self.follow(name)
        if job is not None:
            job.stopping = True

    def _clear(self) -> None:
        finished = sorted(((job.ended, name) for name, job in self._jobs.items() if job.ended is not None), reverse=True)
        now = time.monotonic()
        for place, (ended, name) in enumerate(finished):
            if place >= self.kept - 1 or now - ended > self.seconds:
                del self._jobs[name]
