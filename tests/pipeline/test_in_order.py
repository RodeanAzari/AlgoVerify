"""Running a trial's extra backtests side by side (decision 0064).

Why it matters: gates read the extra runs as lists, in order, and gate 06's permuted
markets come from one seeded generator. Running them at once must not change which
job made which result, the order results arrive in, or the order the jobs were built
in; and a failure must stop the runs after it from being passed on, as running one at
a time would.
"""

import random
import threading
import time
from collections.abc import Callable, Iterator

import pytest

from pipeline.runs import in_order


def _jobs(n: int, built: list[int], fail: int | None = None) -> Iterator[Callable[[], int]]:
    for i in range(n):
        built.append(i)  # the order jobs are taken in

        def job(i: int = i) -> int:
            time.sleep(random.random() / 200)  # noqa: S311 (finish out of order)
            if i == fail:
                raise RuntimeError(f"job {i}")
            return i * 10

        yield job


@pytest.mark.parametrize("workers", [1, 2, 4, 9])
def test_results_arrive_in_job_order_whatever_finishes_first(workers: int) -> None:
    built: list[int] = []
    got: list[int] = []
    in_order(_jobs(20, built), workers, got.append)
    assert got == [i * 10 for i in range(20)] and built == list(range(20))


def test_no_more_than_workers_run_at_once() -> None:
    active, peak, lock = 0, 0, threading.Lock()

    def jobs() -> Iterator[Callable[[], None]]:
        for _ in range(12):

            def job() -> None:
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                time.sleep(0.01)
                with lock:
                    active -= 1

            yield job

    in_order(jobs(), 3, lambda _: None)
    assert peak == 3


def test_jobs_are_built_only_as_places_free() -> None:
    # With 2 workers, at most 2 jobs exist that have not been passed on: a job is built
    # (its data converted, its draw made) only when one is about to run.
    built: list[int] = []
    passed: list[int] = []

    def done(x: int) -> None:
        passed.append(x)
        assert len(built) - len(passed) <= 1

    in_order(_jobs(10, built), 2, done)
    assert len(passed) == 10


@pytest.mark.parametrize("workers", [1, 3])
def test_a_failure_passes_on_only_the_runs_before_it(workers: int) -> None:
    got: list[int] = []
    with pytest.raises(RuntimeError, match="job 4"):
        in_order(_jobs(10, [], fail=4), workers, got.append)
    assert got == [0, 10, 20, 30]


def test_workers_must_be_positive() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        in_order(_jobs(1, []), 0, lambda _: None)
