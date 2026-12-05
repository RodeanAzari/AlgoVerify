"""``LazyRuns`` makes a gate's extra runs once, on first read (decision 0041).

Why it matters: the runs are hours of LEAN time, so they must not be made before a gate
reads them, nor twice; and a failed batch must not be retried silently, or a gate could
read a different, partial set the second time.
"""

import pytest

from pipeline.runs import LazyRuns


class _Maker:
    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def __call__(self) -> list[int]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("engine crashed")
        return [1, 2, 3]


def test_runs_are_made_on_first_read_and_only_once() -> None:
    make = _Maker()
    runs = LazyRuns(make)
    assert make.calls == 0
    assert len(runs) == 3
    assert runs[0] == 1 and list(runs[1:]) == [2, 3] and list(runs) == [1, 2, 3]
    assert bool(runs) and 2 in runs
    assert make.calls == 1


def test_no_runs_reads_as_empty() -> None:
    runs: LazyRuns[int] = LazyRuns(list)
    assert len(runs) == 0 and not runs and tuple(runs) == ()


def test_a_failed_batch_raises_on_every_read_and_is_not_retried() -> None:
    make = _Maker(fail=True)
    runs = LazyRuns(make)
    with pytest.raises(RuntimeError):
        len(runs)
    with pytest.raises(RuntimeError):
        runs[0]
    with pytest.raises(RuntimeError):
        list(runs)
    assert make.calls == 1
