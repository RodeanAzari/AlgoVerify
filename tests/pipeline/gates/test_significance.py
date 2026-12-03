"""Gate 06: the Deflated Sharpe of a run, given its trial history (decisions 0014, 0015).

Why it matters: this gate is what stops a strategy found by trying many variants. The
tests check the value against a hand computation, that the owner's variance rule
(measured, never below 1/T) is applied, that undefined input is an error and not a pass,
and, judged against the owner's 0.95 mark, that the best of hundreds of zero-skill trials
is rejected once its trials are counted while a genuinely strong one is not.
"""

import statistics
from decimal import Decimal

import numpy as np
import pytest

from engine.runner import RunOutput
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.significance import gate_06, measure_deflated_sharpe
from pipeline.gates.thresholds import load_thresholds
from pipeline.runs import GridRun, TrialHistory
from pipeline.stats.annualisation import sharpe_ratio

DAY = 86_400


def _output(returns: list[float] | np.ndarray) -> RunOutput:
    equity = 100_000.0 * np.cumprod(np.concatenate([[1.0], 1.0 + np.asarray(returns)]))
    return RunOutput([], [(i * DAY, Decimal(repr(float(v)))) for i, v in enumerate(equity)], "")


def _judge(output: RunOutput, history: TrialHistory) -> Outcome:
    verdict = run_gates([gate_06(output, history)], load_thresholds(2), mode=Mode.STANDARD,
                        applies=lambda _g: True)  # fmt: skip
    return verdict.results[0].result


def test_one_trial_hand_computed() -> None:
    # Returns 0.01, -0.02, 0.03, 0: Sharpe 0.24019, skewness 0, kurtosis 1.85207 (exact
    # decimals by hand). N = 1 so the bar is 0: Z(0.41349) = 0.66038.
    output = _output([0.01, -0.02, 0.03, 0.0])
    m = measure_deflated_sharpe(output, TrialHistory(1, (0.2401922307076307,)))
    assert m.statistic == "deflated_sharpe"
    assert float(m.value or 0) == pytest.approx(0.6603769465599171, rel=1e-9)
    assert m.details["n_trials"] == 1
    assert m.details["expected_max_sharpe"] == "0.0"
    assert float(str(m.details["kurtosis"])) == pytest.approx(1.852071005917160, rel=1e-9)
    assert m.details["sharpe_variance_measured"] is None
    assert m.details["sharpe_variance"] == m.details["sharpe_variance_floor"] == repr(1 / 4)


def _series(seed: int, n: int, mean: float = 0.0) -> np.ndarray:
    return np.random.default_rng(seed).normal(mean, 0.01, n)


def test_floor_applies_when_trials_barely_differ() -> None:
    r = _series(1, 1000)
    s = sharpe_ratio(r)
    m = measure_deflated_sharpe(_output(r), TrialHistory(5, (s, s + 1e-6, s)))
    measured = float(str(m.details["sharpe_variance_measured"]))
    assert 0 < measured < 1 / 1000
    assert m.details["sharpe_variance"] == repr(1 / 1000)


def test_measured_variance_used_when_above_floor() -> None:
    r = _series(2, 1000)
    sharpes = (0.2, -0.15, 0.05, sharpe_ratio(r))
    m = measure_deflated_sharpe(_output(r), TrialHistory(4, sharpes))
    assert float(str(m.details["sharpe_variance"])) == pytest.approx(
        statistics.variance(sharpes), rel=1e-12
    )


def test_more_trials_lower_the_value() -> None:
    r = _series(3, 750, mean=0.001)
    s = sharpe_ratio(r)
    values = [
        float(measure_deflated_sharpe(_output(r), TrialHistory(n, (s,))).value or 0)
        for n in (1, 2, 10, 100, 1000)
    ]
    assert values == sorted(values, reverse=True)
    assert len(set(values)) == len(values)


@pytest.mark.parametrize("returns", [[0.0, 0.0, 0.0], [0.01]], ids=["flat equity", "one return"])
def test_undefined_input_is_an_error_not_a_pass(returns: list[float]) -> None:
    assert _judge(_output(returns), TrialHistory(1, ())) is Outcome.ERROR


def test_wiped_out_equity_is_an_error() -> None:
    output = RunOutput([], [(0, Decimal(100)), (DAY, Decimal(0)), (2 * DAY, Decimal(5))], "")
    assert _judge(output, TrialHistory(1, ())) is Outcome.ERROR


def test_details_are_canonical_and_value_exact() -> None:
    r = _series(4, 500, mean=0.002)
    gate = gate_06(_output(r), TrialHistory(1, (sharpe_ratio(r),)))
    verdict = run_gates([gate], load_thresholds(2), mode=Mode.STANDARD, applies=lambda _g: True)
    result = verdict.results[0]
    assert result.result is Outcome.PASS  # an error here would mean non-canonical details
    m = measure_deflated_sharpe(_output(r), TrialHistory(1, (sharpe_ratio(r),)))
    assert result.value == m.value
    assert m.value == Decimal(repr(float(m.value or 0)))  # the float's shortest exact form


@pytest.mark.parametrize("seed", [11, 12, 13, 14, 15])
def test_best_of_300_zero_skill_trials_is_rejected(seed: int) -> None:
    # 300 variants with no edge, three years of daily returns each; keep the best.
    rng = np.random.default_rng(seed)
    trials = rng.normal(0.0, 0.01, (300, 756))
    sharpes = tuple(sharpe_ratio(t) for t in trials)
    best = trials[int(np.argmax(sharpes))]
    # Judged alone it looks significant, which is the trap the gate exists for.
    assert _judge(_output(best), TrialHistory(1, (max(sharpes),))) is Outcome.PASS
    assert _judge(_output(best), TrialHistory(300, sharpes)) is Outcome.FAIL


@pytest.mark.parametrize("seed", [21, 22, 23])
def test_a_strong_strategy_tried_a_few_times_passes(seed: int) -> None:
    # True per-period Sharpe 0.15 (about 2.4 a year) over five years. Five variants of one
    # idea share most of their returns and differ a little.
    rng = np.random.default_rng(seed)
    base = rng.normal(0.0015, 0.01, 1260)
    trials = base + rng.normal(0.0, 0.002, (5, 1260))
    sharpes = tuple(sharpe_ratio(t) for t in trials)
    assert _judge(_output(trials[-1]), TrialHistory(5, sharpes)) is Outcome.PASS


def _runs(*series: list[float] | np.ndarray) -> list[GridRun]:
    return [GridRun({}, _output(s)) for s in series]


def test_permutation_p_value_counts_ties_and_flat_runs() -> None:
    # Decision 0033: p = (1 + k) / (B + 1), k = permuted Sharpes at or above the trial's.
    r = [0.01, -0.005, 0.02, 0.0, 0.004]
    better = [0.01, -0.001, 0.02, 0.0, 0.004]
    worse = [0.01, -0.02, 0.02, 0.0, 0.004]
    flat = [0.0] * 5
    runs = _runs(r, better, worse, flat)  # tie and better count; worse and flat (0) not
    m = measure_deflated_sharpe(_output(r), TrialHistory(1, (sharpe_ratio(r),)), runs)
    assert m.details["permutation_test"] == {
        "n_permutations": 4, "at_or_above": 2, "flat_runs": 1, "p_value": repr(3 / 5),
    }  # fmt: skip
    plain = measure_deflated_sharpe(_output(r), TrialHistory(1, (sharpe_ratio(r),)))
    assert m.value == plain.value  # reported beside the statistic, never part of it
    assert plain.details["permutation_test"] is None  # equity trials have no permutations


def test_a_flat_permuted_run_beats_a_losing_trial() -> None:
    r = [-0.01, 0.002, -0.02, 0.001, -0.004]
    m = measure_deflated_sharpe(_output(r), TrialHistory(1, (sharpe_ratio(r),)),
                                _runs([0.0] * 5))  # fmt: skip
    assert m.details["permutation_test"] == {
        "n_permutations": 1, "at_or_above": 1, "flat_runs": 1, "p_value": repr(2 / 2),
    }  # fmt: skip


def test_missing_permutation_runs_are_an_error_not_a_pass() -> None:
    r = _series(4, 500, mean=0.002)
    gate = gate_06(_output(r), TrialHistory(1, (sharpe_ratio(r),)), permutations=())
    verdict = run_gates([gate], load_thresholds(2), mode=Mode.STANDARD, applies=lambda _g: True)
    assert verdict.results[0].result is Outcome.ERROR
