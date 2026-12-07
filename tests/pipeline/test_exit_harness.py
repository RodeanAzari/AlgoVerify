"""What the exit harness counts as a rejection (docs/12 A2 exit test; owner, 4 Dec).

Why it matters: "rejected every time" is only evidence if the rejection is on edge. A
strategy failing gate 00 for too little data, or a gate that errored, says nothing about
whether the gates catch a strategy with no edge; counting either would let the harness
pass while the pipeline is broken.
"""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import pipeline.exit_harness as harness
from pipeline.exit_harness import (
    best_setting,
    judge_rejection,
    overfit_spec,
    random_entry_spec,
    random_settings,
)
from pipeline.gates.runner import GateResult, Mode, Outcome, Verdict
from pipeline.holdout import HoldoutWindows
from pipeline.marketdata.futures import read_futures_snapshot
from pipeline.marketdata.synthetic_futures import build_futures_snapshot
from pipeline.spec.schema import GateId, spec_hash


def _verdict(*results: tuple[GateId, Outcome]) -> Verdict:
    rows = [GateResult(g, o, None, Decimal(0) if o is not Outcome.ERROR else None, None, None,
                       {"error": "EngineError"} if o is Outcome.ERROR else {}, "2")
            for g, o in results]  # fmt: skip
    return Verdict(Mode.STANDARD, "2", rows)


P, F, E, N = Outcome.PASS, Outcome.FAIL, Outcome.ERROR, Outcome.NOT_RUN


@pytest.mark.parametrize(
    ("results", "ok", "reason"),
    [
        ((("00", P), ("02", F), ("03", N)), True, "failed gate 02"),
        ((("00", P), ("02", P), ("03", P), ("04", P), ("05", P), ("06", F)), True,
         "failed gate 06"),
        ((("00", F), ("02", N)), False, "gate 00 fail: not judged on edge"),
        ((("00", E), ("02", N)), False, "gate 00 error: not judged on edge"),
        ((("02", F),), False, "gate 00 absent: not judged on edge"),
        ((("00", P), ("02", P), ("03", P)), False, "no gate failed: accepted"),
        ((("00", P), ("02", P), ("05", E)), False, "gate 05 error: EngineError"),
    ],
)  # fmt: skip
def test_only_a_failure_after_gate_00_passed_is_a_rejection(
    results: tuple[tuple[GateId, Outcome], ...], ok: bool, reason: str
) -> None:
    rejection = judge_rejection(_verdict(*results))
    assert (rejection.ok, rejection.reason) == (ok, reason)


def test_fixture_spec_declares_one_parameter_and_every_gate() -> None:
    spec = random_entry_spec()
    assert set(spec.parameters) == {"hold_minutes"}
    assert all(spec.applies(g) for g in ("00", "02", "05", "06", "08"))


def test_settings_are_whole_numbers_inside_each_range_and_reach_both_ends() -> None:
    spec = overfit_spec()
    settings = random_settings(spec, np.random.default_rng(0), 2000)
    assert len(settings) == 2000
    for name, parameter in spec.parameters.items():
        values = [int(s[name]) for s in settings]
        low, high = parameter.range
        assert min(values) == low and max(values) == high  # inclusive at both ends
    assert random_settings(spec, np.random.default_rng(0), 5) == settings[:5]  # seeded
    assert len({tuple(sorted(s.items())) for s in settings[:300]}) == 300


def test_best_is_the_highest_defined_sharpe_first_on_a_tie() -> None:
    a, b, c, d = ({"k": str(i)} for i in range(4))
    assert best_setting([(a, 0.1), (b, None), (c, 0.3), (d, 0.3)]) == c
    assert best_setting([(a, -0.2), (b, -0.1)]) == b  # even when all lose
    with pytest.raises(ValueError, match="defined"):
        best_setting([(a, None)])


def test_overfit_search_removes_each_research_folder_and_gates_the_best(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each research trial writes its own copy of the market data for LEAN. Kept, 300 of
    # them filled /tmp on 5 Dec and crashed the run at trial 79. The output is stored and
    # the Sharpe is in the ledger, so the folder goes once the trial returns.
    left: list[list[str]] = []
    sharpes = iter([0.1, 0.5, None, 0.2])

    def research(*_: Any, work: Path, parameters: dict[str, str], **__: Any) -> Any:
        left.append(sorted(p.name for p in (tmp_path / "research").iterdir())
                    if (tmp_path / "research").exists() else [])  # fmt: skip
        (work / "lean").mkdir(parents=True)
        (work / "lean" / "bars.zip").write_bytes(b"x")
        return SimpleNamespace(output=next(sharpes), params=parameters)

    gated: list[dict[str, str]] = []

    def gate(*_: Any, params: dict[str, str], **__: Any) -> str:
        gated.append(params)
        return "result"

    monkeypatch.setattr(harness, "_market", lambda *_: (tmp_path / "snap", {"cash": "1"}))
    monkeypatch.setattr(harness, "run_exploration", research)
    monkeypatch.setattr(harness, "trial_sharpe", lambda sh: (sh, 1))
    monkeypatch.setattr(harness, "_gated", gate)
    outcome = harness.run_overfit(0, tmp_path, app=None, n_sets=4)  # type: ignore[arg-type]
    assert left == [[], [], [], []]  # nothing from an earlier trial is still there
    assert list((tmp_path / "research").iterdir()) == []
    assert outcome.searched == 4 and outcome.best_sharpe == 0.5
    assert gated == [outcome.best] and outcome.best["cash"] == "1"


def _knobs(cell: int) -> dict[str, str]:
    return {"entry_minute": str(10 + cell), "lookback_minutes": "5", "threshold_tenths": "0",
            "hold_minutes": "10"}  # fmt: skip


@pytest.mark.parametrize(
    ("best", "suggested", "want"),
    [((5, 7), 2, [5, 2]), ((5,), None, [5])],
)
def test_optimiser_part_gates_the_best_cell_then_the_suggestion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    best: tuple[int, ...], suggested: int | None, want: list[int],
) -> None:  # fmt: skip
    # docs/12's A2 test names strategies "found by the optimiser". The optimiser never
    # suggests its single best cell, so the harness gates that one (picked against the
    # suggestion, as an owner chasing the top cell would) and the suggestion, each as the
    # owner's recorded pick, under that cell's own spec.
    chosen: list[int] = []
    gated: list[tuple[dict[str, str], int]] = []
    surface = SimpleNamespace(best=best, suggested=suggested)

    def choose(_: Any, sweep: Any, cell: int, **__: Any) -> dict[str, str]:
        assert sweep.surface is surface
        chosen.append(cell)
        return {"cash": "1", **_knobs(cell)}

    def gate(*_: Any, spec: Any, params: dict[str, str], **__: Any) -> str:
        gated.append((params, spec.parameters["entry_minute"].value))
        return f"trial-{len(gated)}"

    monkeypatch.setattr(harness, "_market", lambda *_: (tmp_path / "snap", {"cash": "1"}))
    monkeypatch.setattr(harness, "plan_sweep", lambda *_, **__: SimpleNamespace(cells=[0] * 16))
    monkeypatch.setattr(harness, "run_planned_sweep",
                        lambda *_, **__: SimpleNamespace(surface=surface))  # fmt: skip
    monkeypatch.setattr(harness, "choose_setting", choose)
    monkeypatch.setattr(harness, "_gated", gate)
    outcome = harness.run_optimiser(1, tmp_path, app=None, values=2)  # type: ignore[arg-type]
    assert chosen == want
    assert [int(p["entry_minute"]) - 10 for p, _ in gated] == want
    assert all(int(p["entry_minute"]) == v for p, v in gated)  # gated under its own spec
    results: list[object] = [outcome.best, outcome.suggested]
    assert outcome.cells == 16
    assert results == ["trial-1", None if suggested is None else "trial-2"]


def test_optimiser_part_refuses_a_sweep_with_no_defined_sharpe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(harness, "_market", lambda *_: (tmp_path / "snap", {"cash": "1"}))
    monkeypatch.setattr(harness, "plan_sweep", lambda *_, **__: SimpleNamespace(cells=[0]))
    surface = SimpleNamespace(best=(), suggested=None)
    monkeypatch.setattr(
        harness, "run_planned_sweep", lambda *_, **__: SimpleNamespace(surface=surface)
    )
    with pytest.raises(ValueError, match="defined Sharpe"):
        harness.run_optimiser(1, tmp_path, app=None)  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def synthetic_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("harness-market") / "snap"
    build_futures_snapshot(out, seed=0, start=harness.DATA_START, end=harness.DATA_END)
    return out


def _holdout(start: date, root: str = "SYN_NQ") -> HoldoutWindows:
    return HoldoutWindows(version=1, note="test", starts={root: start})


def test_the_real_check_refuses_a_snapshot_reaching_the_holdout(synthetic_snapshot: Path) -> None:
    # Gated trials read their whole snapshot: LEAN data, gate tables and permuted markets.
    # Only a snapshot that ends before the holdout keeps it unseen (CLAUDE.md rule 6).
    spec = random_entry_spec("SYN_NQ", harness.REAL_COSTS)
    last = max(d.date() for d in read_futures_snapshot(synthetic_snapshot).tables.sessions["date"])
    with pytest.raises(ValueError, match="into the holdout"):
        harness.real_market(synthetic_snapshot, spec, _holdout(last))  # last session is holdout
    with pytest.raises(ValueError, match="no holdout window"):
        harness.real_market(synthetic_snapshot, spec, _holdout(last, root="NQ"))
    params = harness.real_market(synthetic_snapshot, spec, _holdout(last + timedelta(days=1)))
    assert (params["start"], params["end"]) == (harness.START.isoformat(), harness.END.isoformat())
    assert params["slippage_ticks"] == "1" and params["commission"] == "2.25"


def test_real_specs_pay_real_costs_and_are_new_strategies() -> None:
    for make in (random_entry_spec, overfit_spec):
        real, synthetic = make("NQ", harness.REAL_COSTS), make()
        assert real.costs.model_dump() == {
            "slippage_ticks": 1,
            "commission_per_contract": Decimal("2.25"),
        }
        assert "real data" in real.name and "synthetic data" in synthetic.name
        assert real.parameters == synthetic.parameters
        assert spec_hash(real) != spec_hash(make("NQ"))


def test_the_real_check_gates_random_entry_then_the_best_overfit_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    holdout = _holdout(date(2023, 12, 1), root="NQ")
    seen: list[tuple[str, str]] = []

    def market(_: Path, spec: Any, h: HoldoutWindows) -> dict[str, str]:
        assert h is holdout and spec.costs.slippage_ticks == 1
        return {"root": "NQ"}

    def gate(*_: Any, strategy_id: str, params: dict[str, str], **__: Any) -> str:
        seen.append((strategy_id, params.get("entry_seed", "-")))
        return strategy_id

    def search(strategy_id: str, spec: Any, *args: Any) -> Any:
        seen.append((strategy_id, str(args[-3] is holdout)))  # research uses the real holdout
        return "searched"

    monkeypatch.setattr(harness, "real_market", market)
    monkeypatch.setattr(harness, "_gated", gate)
    monkeypatch.setattr(harness, "_search_and_gate", search)
    out = harness.run_real(tmp_path / "snap", tmp_path, app=None, holdout=holdout)  # type: ignore[arg-type]
    assert seen == [("harness-real-random-entry", "0"), ("harness-real-overfit", "True")]
    results: list[object] = [out.random_entry, out.overfit]
    assert results == ["harness-real-random-entry", "searched"]
