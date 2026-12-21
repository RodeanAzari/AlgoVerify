"""The owner's real NQ trial command (decision 0060): its plan and its refusals.

Why it matters: the real trial writes the owner's ledger for good and runs for hours. It
must refuse before writing anything when the data reaches the holdout, the inputs make
no sense, or the code has uncommitted changes (the trial must name the exact code it
ran); and its plan must count every LEAN run the gates will make, since that is the
estimate the owner decides on.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from pipeline.futures_trial import opening_range_spec
from pipeline.gates.significance import N_PERMUTATIONS
from pipeline.holdout import HoldoutWindows
from pipeline.marketdata.futures import FuturesTables, read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.nq_trial import RefusedError, plan, run
from pipeline.spec.schema import FuturesCosts

AFTER = HoldoutWindows(version=1, note="t", starts={"SYN_NQ": date(2024, 6, 1)})


@pytest.fixture(scope="module")
def tables(tmp_path_factory: pytest.TempPathFactory) -> FuturesTables:
    root = tmp_path_factory.mktemp("fut") / "s"
    build_futures_snapshot(root, seed=1, start=date(2024, 2, 12), end=date(2024, 3, 22))
    return read_futures_snapshot(root).tables


def _plan(tables: FuturesTables, holdout: HoldoutWindows = AFTER, **changes: object):  # type: ignore[no-untyped-def]
    args: dict[str, object] = {"strategy_id": "nq", "range_minutes": 30, "cash": 100_000,
                               "margin": (20_000, 18_000), "seed": 7, "root": "SYN_NQ"}  # fmt: skip
    return plan(tables, holdout, **{**args, **changes})  # type: ignore[arg-type]


def test_the_plan_covers_the_snapshot_and_counts_every_lean_run(tables: FuturesTables) -> None:
    p = _plan(tables)
    s = tables.sessions
    assert p.parameters["start"] == s["date"].min().date().isoformat()
    assert p.parameters["end"] == s["date"].max().date().isoformat()
    assert (p.parameters["cash"], p.parameters["margin_initial"]) == ("100000", "20000")
    assert p.parameters["range_minutes"] == "30" and p.parameters["lean_future"] == "NQ"
    assert len(p.grid) == 50 and len(p.neighbours) == 2 and p.known_answer_cases == 3
    assert p.lean_runs == 1 + 2 + 3 + 2 + 50 + N_PERMUTATIONS
    assert all(g["start"] == p.parameters["start"] for g in p.grid)
    # The same seed gives the same grid; the spec states the chosen range.
    assert _plan(tables).grid == p.grid
    other = _plan(tables, range_minutes=45)
    assert other.parameters["range_minutes"] == "45"
    assert other.spec.parameters["range_minutes"].value == 45


def test_data_reaching_the_holdout_is_refused(tables: FuturesTables) -> None:
    inside = HoldoutWindows(version=1, note="t", starts={"SYN_NQ": date(2024, 3, 22)})
    with pytest.raises(RefusedError, match="reaches the holdout"):
        _plan(tables, inside)


@pytest.mark.parametrize(
    "changes",
    [{"cash": 0}, {"margin": (0, 0)}, {"margin": (18_000, 20_000)}, {"range_minutes": 61},
     {"range_minutes": 9}],
)  # fmt: skip
def test_inputs_that_make_no_sense_are_refused(
    tables: FuturesTables, changes: dict[str, object]
) -> None:
    with pytest.raises(RefusedError):
        _plan(tables, AFTER, **changes)


def test_uncommitted_changes_are_refused_before_anything_runs(
    tables: FuturesTables, tmp_path: Path
) -> None:
    def no_backtest(**_: object) -> object:
        raise AssertionError("nothing may run")

    with pytest.raises(RefusedError, match="uncommitted"):
        run(None, _plan(tables), snapshot=tmp_path, holdout=AFTER, outputs=None,  # type: ignore[arg-type]
            work=tmp_path, pipeline_version="abc-dirty", backtest=no_backtest)  # type: ignore[arg-type]  # fmt: skip


def test_a_session_with_no_bars_is_refused_and_a_later_start_avoids_it(
    tables: FuturesTables,
) -> None:
    # As in the owner's history (six 2014 sessions): a whole session missing.
    from dataclasses import replace

    s = tables.sessions[tables.sessions["calendar"] == "CMES"]["date"]
    hole = sorted(d.date() for d in s)[5]
    ny = tables.bars["time"].dt.tz_convert("America/New_York").dt.date
    utc = tables.bars["time"].dt.date
    holed = replace(tables, bars=tables.bars[(ny != hole) & (utc != hole)])
    with pytest.raises(RefusedError, match=f"1 sessions in the window have no bars: {hole}"):
        _plan(holed)
    # With the owner's word (--skip-missing) the hole is named and skipped, not filled.
    named = _plan(holed, skip_missing=True)
    assert named.parameters["missing_sessions"] == hole.isoformat()
    assert hole.isoformat() in named.parameters["skip"].split(",")
    assert all(g["missing_sessions"] == hole.isoformat() for g in named.grid)
    assert _plan(tables).parameters["missing_sessions"] == ""
    later = sorted(d.date() for d in s)[6]
    p = _plan(holed, start=later)
    assert p.parameters["start"] == later.isoformat()
    with pytest.raises(RefusedError, match="starts after"):
        _plan(holed, start=date(2030, 1, 1))


def test_mnq_pays_mnq_s_commission_and_nq_keeps_its_own(tables: FuturesTables) -> None:
    # Decision 0070: costs follow the contract LEAN trades. Decision 0075: MNQ pays
    # IBKR's $0.25 commission plus the $0.353 CME exchange fee and $0.011 regulatory
    # fee a side; NQ stays at $2.25.
    mnq = _plan(tables, lean_future="MNQ", margin=(4_690, 3_417))
    assert mnq.parameters["lean_future"] == "MNQ"
    assert mnq.parameters["commission"] == "0.614"
    assert mnq.spec.costs.commission_per_contract == Decimal("0.614")
    assert mnq.spec.name == "MNQ 30-minute opening-range breakout"
    assert mnq.parameters["margin_initial"] == "4690"
    nq = _plan(tables)
    assert nq.parameters["commission"] == "2.25"
    assert nq.spec.name == "NQ 30-minute opening-range breakout"
    # The commission is part of what the trial records, so the two specs differ.
    assert nq.spec != mnq.spec


# IBKR's US pages, 21 Dec 2026 (decision 0075): commission for the first 1,000 contracts a
# month, CME non-member exchange fee, regulatory fee, dollars a contract a side.
IBKR_FEES = {
    "MNQ": ("0.25", "0.353", "0.011"),
    "BTC": ("5.00", "8.25", "0.011"),
    "MBT": ("0.85", "1.15", "0.011"),
    "ETH": ("3.00", "6.05", "0.011"),
    "MET": ("0.20", "0.10", "0.011"),
    "6E": ("0.85", "1.60", "0.011"),
    "6J": ("0.85", "1.60", "0.011"),
}


@pytest.mark.parametrize("root", sorted(IBKR_FEES))
def test_each_market_pays_ibkr_s_commission_plus_exchange_and_regulatory_fees(
    root: str,
) -> None:
    expected = sum((Decimal(f) for f in IBKR_FEES[root]), Decimal(0))
    costs = opening_range_spec(root).costs
    assert isinstance(costs, FuturesCosts)
    assert costs.commission_per_contract == expected


def test_a_market_with_no_ibkr_rate_keeps_the_default() -> None:
    costs = opening_range_spec("NQ").costs
    assert isinstance(costs, FuturesCosts)
    assert costs.commission_per_contract == Decimal("2.25")


def test_a_root_with_no_holdout_window_is_refused(tables: FuturesTables) -> None:
    # Nothing would keep its holdout unseen (docs/03, "The holdout lock").
    other = HoldoutWindows(version=1, note="t", starts={"NQ": date(2024, 6, 1)})
    with pytest.raises(RefusedError, match="no holdout window is set for SYN_NQ"):
        _plan(tables, other)
