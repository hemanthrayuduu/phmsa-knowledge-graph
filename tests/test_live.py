"""Questions that run apart from the page that asked them."""

import threading
import time

import pytest

from phmsa_kg.agents import live


@pytest.fixture
def jobs():
    return live.Jobs(kept=3, seconds=60)


def test_a_job_can_be_followed_from_anywhere_while_it_runs_and_after(jobs):
    go = threading.Event()

    def work(tell):
        tell("plan", 1)
        go.wait(5)
        tell("write", None)
        return {"answer": 3}

    name = jobs.begin("How many?", work)
    job = jobs.follow(name)
    assert job is jobs.follow(name) and job.title == "How many?" and not job.done.is_set()
    go.set()
    assert job.done.wait(5) and job.steps == [("plan", 1), ("write", None)] and job.answer == {"answer": 3}
    assert job.failure is None and len(name) >= 16 and jobs.follow("made-up") is None


def test_a_job_that_fails_keeps_why(jobs):
    def work(tell):
        raise ValueError("made up")

    job = jobs.follow(jobs.begin("q", work))
    assert job.done.wait(5) and isinstance(job.failure, ValueError) and job.answer is None


def test_a_stopped_job_ends_at_its_next_step_whatever_the_work_catches(jobs):
    go, ended = threading.Event(), []

    def work(tell):
        go.wait(5)
        try:
            tell("evidence", 1)
        except Exception:  # noqa: BLE001  as a tool's caller does
            ended.append("caught")
        ended.append("went on")
        return {}

    name = jobs.begin("q", work)
    jobs.stop(name)
    go.set()
    assert jobs.follow(name).done.wait(5) and not ended
    assert isinstance(jobs.follow(name).failure, live.Stopped)
    jobs.stop(name)
    jobs.stop("made-up")  # neither is an error


def test_only_the_latest_finished_jobs_are_kept_and_not_for_long(jobs):
    go = threading.Event()
    running = jobs.begin("slow", lambda tell: go.wait(5))
    names = [jobs.begin("q", lambda tell: {}) for _ in range(5)]
    for name in names:
        job = jobs.follow(name)
        assert job is None or job.done.wait(5)
    last = jobs.begin("q", lambda tell: {})
    assert jobs.follow(last).done.wait(5)
    assert jobs.follow(running) and not jobs.follow(names[0])  # one that runs is never dropped
    go.set()
    assert jobs.follow(running).done.wait(5)
    jobs.seconds = 0
    time.sleep(0.01)
    jobs.begin("q", lambda tell: {})
    assert not jobs.follow(last) and not jobs.follow(running)
