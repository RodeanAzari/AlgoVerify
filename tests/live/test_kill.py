"""The kill switch's host side (decision 0051). Its effect in LEAN is tested in
tests/integration/test_live_simulated.py.

Why it matters: one command must reach every running deployment, write a time the
guard can read, and never report success for a deployment that did not stop.
"""

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from live.kill import await_stopped, running, write_kill_files
from live.simulated import CONTROL, RUNNING

NOW = datetime(2026, 12, 8, 15, 30, tzinfo=UTC)


def _deployment(root: Path, name: str, *, is_running: bool) -> Path:
    folder = root / name
    (folder / CONTROL).mkdir(parents=True)
    if is_running:
        (folder / RUNNING).touch()
    return folder


def test_every_running_deployment_gets_the_kill_time_and_no_other(tmp_path: Path) -> None:
    a = _deployment(tmp_path, "a", is_running=True)
    b = _deployment(tmp_path, "b", is_running=True)
    done = _deployment(tmp_path, "done", is_running=False)
    at = datetime(2026, 12, 8, 10, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert write_kill_files(tmp_path, at) == ["a", "b"]
    for folder in (a, b):
        written = datetime.fromisoformat((folder / CONTROL / "kill").read_text().strip())
        assert written == NOW and written.utcoffset() == timedelta(0)
        assert not (folder / CONTROL / "kill.partial").exists()
    assert not (done / CONTROL / "kill").exists()


def test_a_naive_kill_time_is_refused(tmp_path: Path) -> None:
    _deployment(tmp_path, "a", is_running=True)
    with pytest.raises(ValueError, match="timezone-aware"):
        write_kill_files(tmp_path, datetime(2026, 12, 8, 15, 30))
    assert not (tmp_path / "a" / CONTROL / "kill").exists()


def test_no_deployment_running_reaches_none(tmp_path: Path) -> None:
    assert write_kill_files(tmp_path, NOW) == []
    assert running(tmp_path / "missing") == []


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


def test_deployments_that_stop_in_time_are_left_alone(tmp_path: Path) -> None:
    a = _deployment(tmp_path, "a", is_running=True)
    clock, stopped = _Clock(), list[str]()

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if clock.t >= 5:
            (a / RUNNING).unlink(missing_ok=True)

    forced = await_stopped(tmp_path, ["a"], wait_seconds=60, monotonic=clock.monotonic,
                           sleep=sleep, stop_container=stopped.append)  # fmt: skip
    assert forced == [] and stopped == []
    assert clock.t < 60


def test_a_deployment_still_running_after_the_wait_has_its_container_stopped(
    tmp_path: Path,
) -> None:
    _deployment(tmp_path, "a", is_running=True)
    _deployment(tmp_path, "b", is_running=True)
    clock, stopped = _Clock(), list[str]()
    forced = await_stopped(tmp_path, ["a", "b"], wait_seconds=60, monotonic=clock.monotonic,
                           sleep=clock.sleep, stop_container=stopped.append)  # fmt: skip
    assert forced == ["a", "b"] and stopped == ["a", "b"]
    assert clock.t >= 60
