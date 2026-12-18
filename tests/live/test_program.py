"""The hand-over program's entry point (decision 0063).

Why it matters: the owner runs this on a real-money account. It must trade exactly as
the paper runner does from the plan it was given, refuse to start outside its schedule
or with a KILL file present, start on a live account only after the owner types that
account's id, and refuse any login it cannot attribute to one account.
"""

import json
from collections import deque
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from live.config import RiskLimits
from live.program import (
    KILL,
    PLAN,
    ProgramPlan,
    RefusedError,
    account_kind,
    check_dates,
    load_plan,
    plan_json,
    run,
)
from live.record import Entry, read_record
from live.runner import Outcome
from live.stop import StopReason
from pipeline.marketdata.futures import FuturesTables
from tests.live.test_runner import (
    END,
    LIMITS,
    ROOT,
    START,
    Clock,
    FakeBroker,
    at,
    five_second_bars,
    play,
    strategy,
)
from tests.live.test_runner import tables as tables  # the module fixture


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("live.record.os.fsync", lambda fd: None)


def _plan(tables: FuturesTables, end: date = END + timedelta(days=30)) -> ProgramPlan:
    s = strategy(tables)
    return ProgramPlan(
        strategy_id="orb", trial="t1", root=ROOT, tick=Decimal("0.25"), multiplier=Decimal(20),
        range_minutes=30, risk=LIMITS, held=s.held, skip=s.skip, start=START, end=end,
    )  # fmt: skip


def _never(prompt: str) -> str:
    raise AssertionError(f"asked: {prompt}")


def test_the_plan_reads_back_as_written(tmp_path: Path, tables: FuturesTables) -> None:
    plan = _plan(tables)
    (tmp_path / PLAN).write_text(json.dumps(plan_json(plan)))
    assert load_plan(tmp_path / PLAN) == plan


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda b: b | {"format": 2}, "format 2, not 1"),
        (lambda b: {k: v for k, v in b.items() if k != "risk"}, r"plan.json \(KeyError"),
        (lambda b: b | {"risk": {"max_position": 0, "max_daily_loss": 1, "max_open_orders": 1}},
         r"cannot read plan.json \(ValidationError"),
        (lambda b: b | {"schedule": b["schedule"] | {"start": "2024-03-01"}}, "does not fit"),
        (lambda b: b | {"schedule": b["schedule"] | {"held": {}}}, "does not fit"),
    ],
)  # fmt: skip
def test_a_plan_it_cannot_trust_is_refused(
    tmp_path: Path, tables: FuturesTables, change: object, why: str
) -> None:
    body = change(plan_json(_plan(tables)))  # type: ignore[operator]
    (tmp_path / PLAN).write_text(json.dumps(body))
    with pytest.raises(RefusedError, match=why):
        load_plan(tmp_path / PLAN)


def test_it_starts_only_inside_its_schedule_with_two_weeks_to_spare(tables: FuturesTables) -> None:
    plan = _plan(tables)
    check_dates(plan, plan.start)
    check_dates(plan, plan.end - timedelta(days=14))
    with pytest.raises(RefusedError, match="starts"):
        check_dates(plan, plan.start - timedelta(days=1))
    with pytest.raises(RefusedError, match=f"ends {plan.end}: build the program again"):
        check_dates(plan, plan.end - timedelta(days=13))


def test_a_paper_login_starts_without_asking() -> None:
    assert account_kind(["DU111", "DU222"], _never) == "paper"


def test_a_live_account_starts_only_once_its_id_is_typed() -> None:
    asked: list[str] = []

    def typed(answer: str):  # type: ignore[no-untyped-def]
        def ask(prompt: str) -> str:
            asked.append(prompt)
            return answer

        return ask

    assert account_kind(["U123"], typed(" U123\n")) == "live"
    assert "LIVE account U123: real money" in asked[0]
    for wrong in ("", "y", "yes", "U12", "u123"):
        with pytest.raises(RefusedError, match="not confirmed"):
            account_kind(["U123"], typed(wrong))


@pytest.mark.parametrize(
    ("accounts", "why"),
    [
        ([], "no account"),
        (["DU111", "U123"], "mixes paper and live"),
        (["U123", "U456"], "more than one live account"),
    ],
)
def test_a_login_it_cannot_attribute_is_refused(accounts: list[str], why: str) -> None:
    with pytest.raises(RefusedError, match=why):
        account_kind(accounts, _never)


def _broker(tables: FuturesTables) -> tuple[FakeBroker, Clock]:
    clock = Clock(at(START, 8, 59))
    feed = deque(five_second_bars(tables, START, END))
    return FakeBroker(clock, feed, tables, horizon=at(END, 23, 0) + timedelta(days=2)), clock


def test_it_trades_exactly_as_the_paper_runner(tmp_path: Path, tables: FuturesTables) -> None:
    (tmp_path / "paper").mkdir()
    paper = play(tmp_path / "paper", tables)
    assert paper.outcome.fills >= 8
    broker, clock = _broker(tables)
    outcome, out = run(_plan(tables), broker=broker, accounts=["DU1"], ask=_never,
                       folder=tmp_path, clock=clock, alert=lambda _: None)  # fmt: skip
    assert outcome == Outcome(StopReason.FINISHED, paper.outcome.fills, None)
    assert broker.fills == paper.broker.fills
    assert out == tmp_path / "runs" / f"{at(START, 8, 59):%Y%m%dT%H%M%SZ}-paper"
    # The same record, but for the order references, which carry each run's own id.
    assert _unref(read_record(out).entries, out.name) == _unref(paper.entries, "d1")


def _unref(entries: list[Entry], run_id: str) -> list[Entry]:
    out = []
    for e in entries:
        ref = getattr(e, "ref", None)
        if isinstance(ref, str):
            assert ref.startswith(f"{run_id}:")
            e = replace(e, ref=ref.removeprefix(run_id))  # type: ignore[arg-type]
        out.append(e)
    return out


def test_a_kill_file_or_a_stale_schedule_sends_nothing(
    tmp_path: Path, tables: FuturesTables
) -> None:
    broker, clock = _broker(tables)
    (tmp_path / KILL).touch()
    with pytest.raises(RefusedError, match="remove KILL"):
        run(_plan(tables), broker=broker, accounts=["DU1"], ask=_never, folder=tmp_path,
            clock=clock, alert=lambda _: None)  # fmt: skip
    (tmp_path / KILL).unlink()
    with pytest.raises(RefusedError, match="build the program again"):
        run(_plan(tables, end=START + timedelta(days=10)), broker=broker, accounts=["DU1"],
            ask=_never, folder=tmp_path, clock=clock, alert=lambda _: None)  # fmt: skip
    assert broker.fills == [] and not (tmp_path / "runs").exists()


def test_the_kill_file_stops_a_running_program(tmp_path: Path, tables: FuturesTables) -> None:
    broker, clock = _broker(tables)
    calls = 0
    events = broker.events

    def kill_after_a_while(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 20_000:
            (tmp_path / KILL).write_text("")  # empty: stop now
        return events(*args, **kwargs)

    broker.events = kill_after_a_while  # type: ignore[method-assign]
    outcome, _ = run(_plan(tables), broker=broker, accounts=["DU1"], ask=_never,
                     folder=tmp_path, clock=clock, alert=lambda _: None)  # fmt: skip
    assert outcome.reason is StopReason.KILL_SWITCH


def test_risk_limits_come_from_the_plan(tmp_path: Path, tables: FuturesTables) -> None:
    broker, clock = _broker(tables)
    plan = _plan(tables)
    tight = ProgramPlan(**{**plan.__dict__, "risk": RiskLimits(
        max_position=1, max_daily_loss=1, max_open_orders=2)})  # fmt: skip
    outcome, _ = run(tight, broker=broker, accounts=["DU1"], ask=_never, folder=tmp_path,
                     clock=clock, alert=lambda _: None)  # fmt: skip
    assert outcome.reason is StopReason.RISK_BREACH
