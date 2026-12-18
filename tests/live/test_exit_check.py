"""The A4 exit check's judgement (decision 0061).

Why it matters: the exit check decides whether paper trading agreed with the backtest
well enough to hand the strategy over. It must fail on any broken mark, never pass while
sessions are too few or a stopped deployment has not been reconciled (or a bad
deployment could simply be left out), never count a session twice, and refuse a record
or report that no longer matches what the ledger says was reconciled.
"""

import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from live.exit_check import (
    ExitConfig,
    Outcome,
    Reconciled,
    judge,
    latest_reconciliations,
    load_exit_config,
)
from live.ledger import DeploymentOnRecord
from live.reconcile import RefusedError
from live.record import FILE
from pipeline.ledger.canonical import JSONValue, sha256_hex

MARKS = ExitConfig(
    version=1,
    note="test",
    set_by_owner=False,
    min_sessions=3,
    max_unexplained=0,
    max_mean_ticks=Decimal(1),
    max_trade_ticks=Decimal(4),
)
MON = date(2027, 1, 4)


def _days(first: date, n: int) -> tuple[date, ...]:
    return tuple(first + timedelta(days=i) for i in range(n))


def _r(d: str, days: tuple[date, ...], ticks: tuple[str, ...] = ("0",), unexplained: int = 0
       ) -> Reconciled:  # fmt: skip
    return Reconciled(d, 7, days, (), unexplained, tuple(Decimal(t) for t in ticks), False)


def test_the_shipped_config_is_a_draft_of_thirty_sessions() -> None:
    c = load_exit_config(1)
    assert (c.set_by_owner, c.min_sessions, c.max_unexplained) == (False, 30, 0)


def test_a_config_must_be_numbered_as_its_file(tmp_path: Path) -> None:
    (tmp_path / "2.json").write_text(MARKS.model_dump_json())
    with pytest.raises(ValueError, match="declares version 1"):
        load_exit_config(2, tmp_path)
    with pytest.raises(ValidationError):
        ExitConfig.model_validate({**MARKS.model_dump(), "max_trade_ticks": Decimal(-1)})


def test_enough_sessions_within_every_mark_pass() -> None:
    j = judge([_r("a", _days(MON, 2), ("1", "-1")), _r("b", _days(MON + timedelta(7), 1))],
              {}, MARKS)  # fmt: skip
    assert (j.outcome, j.sessions, j.matched, j.unexplained) == (Outcome.PASS, 3, 3, 0)
    assert (j.mean_ticks, j.worst_ticks, j.reasons) == (Decimal(0), Decimal(1), ())


def test_exactly_at_each_mark_still_passes() -> None:
    # Mean 1 tick worse (the mark); one trade 4 ticks better (the per-trade mark).
    j = judge([_r("a", _days(MON, 3), ("-4", "3.5", "3.5"))], {}, MARKS)
    assert (j.outcome, j.mean_ticks, j.worst_ticks) == (Outcome.PASS, Decimal(1), Decimal(-4))


@pytest.mark.parametrize(
    ("ticks", "unexplained", "reason"),
    [
        (("0",), 1, "1 unexplained difference(s), more than 0"),
        (("2", "1", "1", "1"), 0, "live fills 1.25 ticks worse on average, more than 1"),
        (("-5", "3"), 0, "a trade 5 ticks from the rerun, more than 4"),  # better counts too
    ],
)
def test_any_broken_mark_fails(ticks: tuple[str, ...], unexplained: int, reason: str) -> None:
    j = judge([_r("a", _days(MON, 3), ticks, unexplained)], {}, MARKS)
    assert j.outcome is Outcome.FAIL and j.reasons == (reason,)


def test_a_broken_mark_fails_even_with_too_few_sessions() -> None:
    j = judge([_r("a", _days(MON, 1), unexplained=2)], {}, MARKS)
    assert j.outcome is Outcome.FAIL
    assert j.reasons == ("2 unexplained difference(s), more than 0",
                         "1 session(s) reconciled of 3")  # fmt: skip


def test_too_few_sessions_or_an_unreconciled_deployment_is_incomplete() -> None:
    assert judge([_r("a", _days(MON, 2))], {}, MARKS).reasons == ("2 session(s) reconciled of 3",)
    for why in ("not reconciled", "its latest reconciliation did not finish"):
        j = judge([_r("a", _days(MON, 5))], {"b": why}, MARKS)
        assert j.outcome is Outcome.INCOMPLETE
        assert j.reasons == ("1 stopped deployment(s) without a finished reconciliation",)
    # A deployment still running is not yet due a reconciliation.
    assert judge([_r("a", _days(MON, 3))], {"b": "running"}, MARKS).outcome is Outcome.PASS


def test_nothing_reconciled_and_no_trades_is_incomplete_not_a_pass() -> None:
    j = judge([], {}, MARKS)
    assert (j.outcome, j.mean_ticks, j.worst_ticks) == (Outcome.INCOMPLETE, None, None)


def test_a_session_reconciled_twice_is_refused() -> None:
    with pytest.raises(RefusedError, match="same session"):
        judge([_r("a", _days(MON, 2)), _r("b", _days(MON + timedelta(1), 2))], {}, MARKS)


def _on(stopped: bool = True) -> DeploymentOnRecord:
    return DeploymentOnRecord("orb", "c" * 64, {"broker": "ibkr-paper"}, stopped)


def _folder(root: Path, d: str, seq: int, sessions: list[str], ticks: list[str]) -> str:
    """A deployment's record and one finished reconciliation report; the record's hash."""
    (root / d / "reconciliation" / str(seq)).mkdir(parents=True)
    (root / d / FILE).write_text('{"line": 1}\n')
    report = {"sessions": sessions, "not_rerun": ["2027-01-08"],
              "counts": {"unexplained": 1}, "matched": [{"ticks": t} for t in ticks],
              "partial_end": True}  # fmt: skip
    (root / d / "reconciliation" / str(seq) / "report.json").write_text(json.dumps(report))
    return sha256_hex((root / d / FILE).read_bytes())


def test_the_latest_reconciliation_is_read_and_gaps_are_named(tmp_path: Path) -> None:
    sha = _folder(tmp_path, "a", 9, ["2027-01-04", "2027-01-05"], ["1.5", "-2"])
    (tmp_path / "a" / "reconciliation" / "5").mkdir()  # an older one, superseded
    (tmp_path / "c" / "reconciliation" / "12").mkdir(parents=True)  # never finished
    found = {"a": _on(), "b": _on(), "c": _on(), "d": _on(stopped=False)}
    payload: dict[str, JSONValue] = {"record_sha256": sha, "sessions": ["2027-01-04", "2027-01-05"],
               "not_rerun": ["2027-01-08"]}  # fmt: skip
    old: dict[str, JSONValue] = {**payload, "sessions": ["2027-01-04"]}
    on_ledger = {"a": [(5, old), (9, payload)], "c": [(12, payload)]}
    done, waiting = latest_reconciliations(found, ["a", "b", "c", "d"], on_ledger, tmp_path)
    assert done == [Reconciled("a", 9, (date(2027, 1, 4), date(2027, 1, 5)), (date(2027, 1, 8),),
                               1, (Decimal("1.5"), Decimal(-2)), True)]  # fmt: skip
    assert waiting == {"b": "not reconciled", "c": "its latest reconciliation did not finish",
                       "d": "running"}  # fmt: skip


def test_a_record_or_report_changed_since_reconciling_is_refused(tmp_path: Path) -> None:
    sha = _folder(tmp_path, "a", 9, ["2027-01-04"], [])
    payload: dict[str, JSONValue] = {
        "record_sha256": sha,
        "sessions": ["2027-01-04"],
        "not_rerun": ["2027-01-08"],
    }
    latest_reconciliations({"a": _on()}, ["a"], {"a": [(9, payload)]}, tmp_path)  # accepted
    with pytest.raises(RefusedError, match="does not match its ledger entry"):
        moved: dict[str, JSONValue] = {**payload, "sessions": ["2027-01-05"]}
        latest_reconciliations({"a": _on()}, ["a"], {"a": [(9, moved)]}, tmp_path)
    (tmp_path / "a" / FILE).write_text('{"line": 2}\n')
    with pytest.raises(RefusedError, match="record changed"):
        latest_reconciliations({"a": _on()}, ["a"], {"a": [(9, payload)]}, tmp_path)
