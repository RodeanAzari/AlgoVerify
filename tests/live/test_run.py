"""The paper-trading command's own parts (decision 0052, A4 step 2, piece 5). The
deployment's records and the kill switch end to end are in
tests/integration/test_live_ibkr_runner.py.

Why it matters: a config whose limits the owner has not set must never trade a real
account, the live version must be scheduled from the spec it was tested under, and an
alert must reach the owner without its text ever becoming part of a command.
"""

import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from live.broker import is_paper
from live.run import LIVE, TRADING_FILES, live_code_hash, main, opening_range, windows_alert
from live.schedule import live_schedule
from pipeline.futures_trial import opening_range_spec
from pipeline.marketdata.rolls import SessionsBeforeLastTrade
from pipeline.spec.schema import Spec


@pytest.mark.parametrize(
    ("accounts", "paper"),
    [(["DU1234567"], True), (["DU1", "DU2"], True), ([], False), (["U1234567"], False),
     (["DU1", "U2"], False), (["du1"], False)],
)  # fmt: skip
def test_only_paper_accounts_are_paper(accounts: list[str], paper: bool) -> None:
    assert is_paper(accounts) is paper


def test_the_live_version_follows_the_spec() -> None:
    spec = opening_range_spec("NQ")
    strategy, market = opening_range(spec, date(2026, 12, 16))
    expected = live_schedule(
        "NQ", date(2026, 12, 16), date(2027, 2, 14), SessionsBeforeLastTrade(8)
    )
    assert (strategy.held, strategy.skip) == (expected.held, expected.skip)
    assert strategy.range_end.isoformat() == "10:00:00"
    assert (market.root, str(market.tick), str(market.multiplier)) == ("NQ", "0.25", "20")


def _variant(**changes: Any) -> Spec:
    data = opening_range_spec("NQ").model_dump(mode="json")
    for path, value in changes.items():
        *parents, last = path.split("__")
        node = data
        for p in parents:
            node = node[p]
        node[last] = value
    return Spec.model_validate(data)


def test_a_spec_the_live_version_cannot_follow_is_refused() -> None:
    with pytest.raises(ValueError, match="roll only"):
        opening_range(_variant(universe__roll={"rule": "volume_crossover"}), date(2026, 12, 16))
    extra = {"range_minutes": {"value": 30, "range": [10, 60]},
             "stop_ticks": {"value": 8, "range": [4, 16]}}  # fmt: skip
    with pytest.raises(ValueError, match="range_minutes only"):
        opening_range(_variant(parameters=extra), date(2026, 12, 16))
    with pytest.raises(ValueError, match="no listing"):
        opening_range(opening_range_spec("SYN_NQ"), date(2026, 12, 16))


def test_the_live_code_hash_covers_every_trading_file() -> None:
    assert all((LIVE / name).is_file() for name in TRADING_FILES)
    assert {"nq_opening_range.py", "runner.py", "guard.py", "ibkr.py"} <= set(TRADING_FILES)
    assert len(live_code_hash()) == 64


def test_the_alert_text_travels_in_the_environment_never_in_the_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []

    def run(args: list[str], *, env: dict[str, str], **kwargs: Any) -> None:
        calls.append((args, env))

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("WSLENV", "OTHER/p")
    text = "IBKR connection lost'; Remove-Item C:\\ -Recurse; '"
    windows_alert(text)
    [(args, env)] = calls
    assert args[0] == "powershell.exe" and not any(text in a for a in args)
    assert env["ALGOVERIFY_ALERT"] == text
    assert env["WSLENV"].split(":") == ["OTHER/p", "ALGOVERIFY_ALERT"]  # no "/u": see run.py
    assert text in capsys.readouterr().err


def test_a_failed_notification_is_reported_and_does_not_raise(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise FileNotFoundError("powershell.exe")

    monkeypatch.setattr(subprocess, "run", fail)
    windows_alert("stopping")
    assert "NOTIFICATION FAILED (FileNotFoundError)" in capsys.readouterr().err


def test_nothing_in_the_folder_is_unhashed(tmp_path: Path) -> None:
    # Every Python file in live/ that the runner imports is hashed; the rest are the
    # LEAN guard (removed once the Python guard is in use), config, ledger, kill, the
    # reconciliation, the monitor and the screens' server, which read deployments' records
    # and trade nothing.
    imported = {p.name for p in LIVE.glob("*.py")} - {"__init__.py"}
    unhashed = imported - set(TRADING_FILES)
    assert unhashed == {"config.py", "deploy.py", "exit_check.py", "handover.py", "kill.py",
                        "ledger.py", "monitor.py", "program.py", "reconcile.py",
                        "rule_sheet.py", "simulated.py", "viewer.py"}  # fmt: skip


def test_the_market_is_always_named_and_known(capsys: pytest.CaptureFixture[str]) -> None:
    # NQ is ten times MNQ's size: the command never picks one for the owner. Both
    # refusals come before anything connects or is recorded.
    base = ["--database", "x", "--workspace", "w", "--strategy-id", "s", "--config", "1"]
    for extra in ([], ["--market", "ES"], ["--market", "SYN_NQ"]):
        with pytest.raises(SystemExit) as exit_:
            main(base + extra)
        assert exit_.value.code == 2
    assert "--market" in capsys.readouterr().err
