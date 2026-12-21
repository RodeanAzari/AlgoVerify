"""Runner: the sandbox flags and the refusal to report a broken run as a result.

Why it matters: docs/06 lists the sandbox rules (no network, read-only root, no
capabilities, non-root, limits, read-only data). CLAUDE.md rule 5: a run that could not
complete is an error, never a pass, so every way LEAN can fail quietly must raise.
"""

import itertools
import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import engine.runner as runner
from engine.runner import EngineError, Limits, docker_command, missing_days, parse_results


def _cmd() -> list[str]:
    return docker_command(
        data=Path("/d"), algorithm=Path("/a"), config=Path("/c.json"), results=Path("/r"),
        limits=Limits(),
    )  # fmt: skip


def _pairs(cmd: list[str]) -> list[tuple[str, str]]:
    return list(itertools.pairwise(cmd))


def test_sandbox_flags_are_all_present() -> None:
    pairs = _pairs(_cmd())
    for flag in [
        ("--network", "none"),
        ("--cap-drop", "ALL"),
        ("--security-opt", "no-new-privileges"),
        ("--cpus", "2"),
        ("--memory", "4g"),
        ("--pids-limit", "512"),
    ]:
        assert flag in pairs, flag
    assert "--read-only" in _cmd()
    assert "--privileged" not in _cmd()


def test_runs_as_a_non_root_user() -> None:
    user = dict(_pairs(_cmd()))["--user"]
    assert not user.startswith("0:")
    assert user == f"{os.getuid()}:{os.getgid()}"


def test_only_the_results_folder_is_writable() -> None:
    mounts = [b for a, b in _pairs(_cmd()) if a == "-v"]
    assert sorted(m.rsplit(":", 1)[1] for m in mounts) == ["ro", "ro", "ro", "rw"]
    assert [m for m in mounts if m.endswith(":rw")] == ["/r:/Results:rw"]


def test_image_is_pinned_by_digest() -> None:
    assert "@sha256:" in runner.LEAN_IMAGE
    assert runner.LEAN_IMAGE in _cmd()


def _write(results: Path, *, orders: dict[str, Any] | None = None, log: str = "",
           failed: int = 0, succeeded: int = 2, state: dict[str, str] | None = None,
           doc: Any = None, failed_files: list[str] | None = None) -> Path:  # fmt: skip
    results.mkdir()
    if doc is None:
        doc = {
            "state": {"Status": "Completed", "RuntimeError": "", "StackTrace": ""} | (state or {}),
            "orders": orders if orders is not None else {
                "1": {"id": 1, "symbol": {"value": "S1"}, "lastFillTime": "2020-01-03T21:00:00Z",
                      "quantity": 10.0, "price": 12.5, "status": 3},
            },
            "charts": {"Strategy Equity": {"series": {"Equity": {"values": [
                [1578000000, 100.0, 100.0, 100.0, 100.0],
                [1578100000, 100.0, 101.0, 99.0, 100.5],
            ]}}}},
        }  # fmt: skip
    (results / "Strategy.json").write_text(json.dumps(doc))
    (results / "Strategy-log.txt").write_text(log)
    report: dict[str, Any] = {"failed-data-requests-count": failed,
                              "succeeded-data-requests-count": succeeded}  # fmt: skip
    if failed_files is not None:
        report["failed-data-requests-file"] = "failed-data-requests-1.txt"
        (results / "failed-data-requests-1.txt").write_text("\n".join(failed_files) + "\n")
    (results / "data-monitor-report-1.json").write_text(json.dumps(report))
    return results


def test_parses_fills_and_daily_equity(tmp_path: Path) -> None:
    out = parse_results(_write(tmp_path / "r"))
    assert [(f.symbol, f.quantity, f.price) for f in out.fills] == [
        ("S1", Decimal("10.0"), Decimal("12.5"))
    ]
    assert out.equity == [(1578000000, Decimal("100.0")), (1578100000, Decimal("100.5"))]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"state": {"RuntimeError": "boom"}}, "runtime error"),
        ({"state": {"StackTrace": "at main.py line 3"}}, "runtime error"),
        ({"state": {"Status": "RuntimeError"}}, "did not complete"),
        ({"failed": 1}, "could not load"),
        ({"succeeded": 0}, "read no data"),
        ({"doc": {"orders": {}}}, "unexpected shape"),
        (
            {"orders": {"1": {"id": 1, "symbol": {"value": "S1"}, "lastFillTime": "x",
                              "quantity": 1, "price": 1, "status": 5}}},
            "not filled",
        ),
    ],
)  # fmt: skip
def test_broken_runs_are_errors(tmp_path: Path, kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(EngineError, match=message):
        parse_results(_write(tmp_path / "r", **kwargs))


FILLED = {"id": 1, "symbol": {"value": "S1"}, "lastFillTime": "2020-01-03T21:00:00Z",
          "quantity": 10.0, "price": 12.5, "status": 3}  # fmt: skip
WITHDRAWN = {"id": 2, "symbol": {"value": "S1"}, "quantity": 1.0, "price": 0.0, "status": 5,
             "tag": runner.STRATEGY_CANCEL}  # fmt: skip


def test_an_order_the_algorithm_cancelled_unfilled_is_not_an_error(tmp_path: Path) -> None:
    # The NQ template cancels an entry not filled by its 15:45 close (decision 0054).
    out = parse_results(_write(tmp_path / "r", orders={"1": FILLED, "2": WITHDRAWN}))
    assert [f.order_id for f in out.fills] == [1]


@pytest.mark.parametrize(
    "changed",
    [
        {"tag": ""},  # cancelled by LEAN, e.g. on an expired contract
        {"tag": "cancelled"},
        {"lastFillTime": "2020-01-03T21:00:00Z"},  # partly filled: its fills would be lost
        {"status": 7},  # invalid, whatever the tag
        {"status": 1},  # still waiting at the end
    ],
)
def test_any_other_unfilled_order_is_still_an_error(
    tmp_path: Path, changed: dict[str, Any]
) -> None:
    orders = {"1": FILLED, "2": WITHDRAWN | changed}
    with pytest.raises(EngineError, match=r"orders not filled: \[2\]"):
        parse_results(_write(tmp_path / "r", orders=orders))


def test_missing_result_file_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "r").mkdir()
    with pytest.raises(EngineError, match="no result file"):
        parse_results(tmp_path / "r")


def test_error_message_never_carries_the_stack_trace(tmp_path: Path) -> None:
    with pytest.raises(EngineError) as err:
        parse_results(_write(tmp_path / "r", state={"RuntimeError": "secret_signal() failed"}))
    assert "secret_signal" not in str(err.value)


def test_oversized_output_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "_MAX_RESULT_BYTES", 10)
    with pytest.raises(EngineError, match="size limit"):
        parse_results(_write(tmp_path / "r"))


LEAN_DATA = "/Lean/Data/future/cme/minute/nq"


def test_failed_requests_pass_only_when_every_one_is_a_declared_missing_day(
    tmp_path: Path,
) -> None:
    # Decision 0060: six 2014 sessions have no NQ bars. LEAN asks for their files and
    # fails; a run that declares exactly those days may go on. Anything else is an error.
    files = [f"{LEAN_DATA}/20140612_trade.zip", f"{LEAN_DATA}/20140613_trade.zip",
             f"{LEAN_DATA}/20140612_trade.zip"]  # fmt: skip
    declared = missing_days({"missing_sessions": "2014-06-12,2014-06-13"})
    assert declared == {"20140612", "20140613"}
    ok = _write(tmp_path / "a", failed=3, failed_files=files)
    assert len(parse_results(ok, declared).fills) == 1
    cases: list[tuple[str, dict[str, Any], frozenset[str]]] = [
        ("undeclared", {"failed": 3, "failed_files": files}, frozenset()),
        ("one more day", {"failed": 4, "failed_files": [*files, f"{LEAN_DATA}/20140923_trade.zip"]},
         declared),
        ("no list", {"failed": 3}, declared),
        ("empty list", {"failed": 3, "failed_files": []}, declared),
        ("odd line", {"failed": 1, "failed_files": ["something else"]}, declared),
    ]  # fmt: skip
    for name, kwargs, missing in cases:
        with pytest.raises(EngineError, match="could not load"):
            parse_results(_write(tmp_path / name.replace(" ", "-"), **kwargs), missing)
    assert missing_days({}) == frozenset() and missing_days({"missing_sessions": ""}) == frozenset()


def test_closed_dates_are_declared_like_missing_sessions() -> None:
    # Decision 0076: a run may also declare dates with no session on them or the next
    # day (Good Friday, say); they join the missing sessions, and nothing else does.
    days = missing_days({"missing_sessions": "2014-06-12", "closed_dates": "2022-04-15,2023-04-07"})
    assert days == {"20140612", "20220415", "20230407"}
    assert missing_days({"closed_dates": "2022-04-15"}) == {"20220415"}
    # LEAN runs to midnight New York on the end date: the next UTC date's file. Only that
    # one day after the end is declared, never the end itself or a later day.
    assert missing_days({"end": "2024-04-24"}) == {"20240425"}


def test_orders_refused_for_margin_are_named_as_such_and_still_an_error(tmp_path: Path) -> None:
    # The owner's first real trial (decision 0060): the account fell below one contract's
    # margin and LEAN refused every later order. Still an error, but the record should say
    # what happened, not list a thousand order ids.
    refused = {str(i): {"id": i, "symbol": {"value": "S1"}, "lastFillTime": None,
                        "quantity": 1.0, "price": 0.0, "status": 7,
                        "createdTime": f"2018-02-{26 + i % 3}T16:44:00Z"}
               for i in range(2, 30)}  # fmt: skip
    log = "2018-02-26 11:44:00 Order Error: ids: [2], Insufficient buying power to complete"
    with pytest.raises(EngineError) as err:
        parse_results(_write(tmp_path / "r", orders={"1": FILLED, **refused}, log=log))
    assert str(err.value) == "the account could not cover margin: 28 orders refused from 2018-02-26"
    # Without that reason in the log, a long list is cut short.
    with pytest.raises(EngineError, match=r"orders not filled: \[2, 3, .* and 18 more"):
        parse_results(_write(tmp_path / "s", orders={"1": FILLED, **refused}))
