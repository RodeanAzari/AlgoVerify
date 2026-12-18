"""The hand-over rule sheet (decision 0062).

Why it matters: the owner trades the sheet by hand on a real account. Its rules must
say exactly what the tested code does, with the trial's own parameter values, and it
must refuse any rule it has no exact wording for rather than paraphrase. It must not
read as a hand-over unless gates 00 to 09 cleared in a standard trial (gate 09 passed),
the paper exit check passed on the owner's marks, the paper ran under the owner's risk
limits, and monitoring ran without an alert.
"""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from live.exit_check import ExitCheck, Judgement, Outcome, load_exit_config
from live.reconcile import RefusedError
from live.rule_sheet import Paper, render, roll_in_words, rules_in_words, unmet
from pipeline.futures_trial import opening_range_spec
from pipeline.gates.runner import GateResult, Mode
from pipeline.gates.runner import Outcome as G
from pipeline.gates.thresholds import Op
from pipeline.runs import RunRecord
from pipeline.spec.schema import FuturesUniverse, Spec

NQ = opening_range_spec("NQ")
T = datetime(2026, 12, 18, tzinfo=UTC)
OWNER_MARKS = load_exit_config(1).model_copy(update={"set_by_owner": True})
RISK = {"max_position": 1, "max_daily_loss": 1500, "max_open_orders": 2}


def _run(mode: Mode = Mode.STANDARD, range_minutes: str = "30") -> RunRecord:
    return RunRecord(
        workspace_id="w", run_id="t1", strategy_id="orb", trial_number=2, created_at=T,
        spec_hash=None, code_hash="a" * 64, parameters={"range_minutes": range_minutes,
        "cash": "1000000"}, seed=5, data_snapshot_id="b" * 64, engine_version="lean",
        pipeline_version="p1", thresholds_version="3", mode=mode,
    )  # fmt: skip


def _gates(**override: G) -> list[GateResult]:
    out = []
    for gate in ("00", "01", "02", "03", "04", "05", "06", "07", "08", "09"):
        default = G.REPORTED if gate == "08" else G.PASS
        out.append(GateResult(gate, override.get(f"g{gate}", default), "sharpe", Decimal("1.2"),
                              Op.GE, "0.5", {}, "3"))  # fmt: skip
    return out


def _paper(
    outcome: Outcome = Outcome.PASS, owner_limits: bool = True, marks_owner: bool = True,
    monitoring: dict[str, object] | None = None, deployed: bool = True,
) -> Paper:  # fmt: skip
    j = Judgement(outcome, 31, 0, 30, Decimal("0.4"), Decimal(-2), ())
    marks = OWNER_MARKS if marks_owner else load_exit_config(1)
    mon = monitoring if monitoring is not None else {
        "made_at": T.isoformat(), "sessions": [{}] * 31, "percentiles": [5, 95],
        "alert": False, "outside_run": 0,
    }  # fmt: skip
    return Paper(
        ["d1"] if deployed else [],
        ["c" * 64] if deployed else [],
        {2: (RISK, owner_limits)} if deployed else {},
        ExitCheck(j, Path("r.json")),
        marks,
        mon,
    )


def test_the_rules_state_the_trial_s_own_range_end() -> None:
    rules = rules_in_words(NQ, {"range_minutes": "30"})
    assert rules[0] == ("Opening range: the highest high and lowest low of the one-minute bars "
                        "ending 09:31 to 10:00 New York time (range_minutes = 30).")  # fmt: skip
    assert "ending 09:31 to 09:40" in rules_in_words(NQ, {"range_minutes": "10"})[0]
    assert "ending 09:31 to 10:30" in rules_in_words(NQ, {"range_minutes": "60"})[0]
    text = " ".join(rules)
    for said in (
        "first signal",
        "buy on a long signal, sell on a short one",
        "15:30",
        "at 15:45",
        "Contracts per entry: 1.",
        "at most 1.",
        "half days",
    ):
        assert said in text


def test_a_rule_without_exact_wording_or_a_missing_parameter_is_refused() -> None:
    body = NQ.model_dump(mode="json")
    changed = Spec.model_validate({**body, "exit": {"at": "15:50"}})
    with pytest.raises(RefusedError, match="no wording for the exit rule at"):
        rules_in_words(changed, {"range_minutes": "30"})
    with pytest.raises(RefusedError, match="does not state parameter range_minutes"):
        rules_in_words(NQ, {})


def test_the_roll_is_stated_from_the_spec() -> None:
    assert isinstance(NQ.universe, FuturesUniverse)
    assert roll_in_words(NQ.universe) == (
        "NQ: trade the front contract until 8 sessions before its last trading day, "
        "then the next contract."
    )


def test_everything_met_is_a_hand_over() -> None:
    assert unmet(_run(), _gates(), _paper()) == []
    # A gate that does not apply is not a failure.
    assert unmet(_run(), _gates(g02=G.NOT_APPLICABLE), _paper()) == []


@pytest.mark.parametrize(
    ("run", "gates", "paper", "why"),
    [
        (
            _run(Mode.DIAGNOSTIC),
            _gates(),
            _paper(),
            "the trial ran in diagnostic mode, not standard",
        ),
        (_run(), _gates(g06=G.FAIL), _paper(), "gate 06 result is fail"),
        (_run(), _gates(g03=G.ERROR), _paper(), "gate 03 result is error"),
        (_run(), _gates(g09=G.REPORTED), _paper(), "gate 09 result is reported"),
        (_run(), _gates(g09=G.NOT_APPLICABLE), _paper(), "gate 09 result is not_applicable"),
        (_run(), _gates()[:9], _paper(), "gate 09 has no result"),
        (_run(), _gates(), _paper(Outcome.INCOMPLETE), "the paper exit check is incomplete"),
        (
            _run(),
            _gates(),
            _paper(marks_owner=False),
            "the exit check's marks were not set by the owner",
        ),
        (
            _run(),
            _gates(),
            _paper(owner_limits=False),
            "a paper deployment ran under risk limits not set by the owner",
        ),
        (
            _run(),
            _gates(),
            _paper(deployed=False),
            "no paper deployment ran this trial's code and parameters",
        ),
        (
            _run(),
            _gates(),
            _paper(monitoring={"alert": True}),
            "monitoring's latest report has an alert",
        ),
    ],
)
def test_each_unmet_condition_is_named(
    run: RunRecord, gates: list[GateResult], paper: Paper, why: str
) -> None:
    assert unmet(run, gates, paper) == [why]


def test_no_monitoring_report_is_unmet() -> None:
    p = _paper()
    p = Paper(p.deployments, p.live_code, p.limits, p.exit, p.exit_config, None)
    assert unmet(_run(), _gates(), p) == ["monitoring has not been run for this trial"]


def test_a_draft_says_so_first_and_a_hand_over_does_not() -> None:
    draft = render(_run(), NQ, _gates(), _paper(), ["gate 06 result is fail"], T)
    assert draft.splitlines()[:3] == ["**DRAFT: NOT A HAND-OVER.** Conditions not met:", "",
                                      "- gate 06 result is fail"]  # fmt: skip
    sheet = render(_run(), NQ, _gates(), _paper(), [], T)
    assert sheet.startswith("# Rule sheet: orb\n") and "DRAFT" not in sheet
    for said in (
        "Hypothetical results", "it is not advice", "range_minutes = 30 (tested range 10 to 60)",
        "Slippage: 1 tick(s) a fill.", "Commission: $2.25 a contract a side.",
        "Cash stated: $1000000.", "Config 2: at most 1 contract(s), daily loss $1500",
        "| 06 | Significance | pass (sharpe = 1.2 >= 0.5) |", "| 08 | Risk sizing | reported",
        "Exit check: pass. 31 session(s) reconciled", "0.40 ticks worse", "largest difference -2",
        "no alert, 0 session(s) outside", "Code hash " + "a" * 64, "seed 5",
        "Live version paper traded: code hash " + "c" * 64,
    ):  # fmt: skip
        assert said in sheet, said


def test_one_deployment_under_placeholder_limits_is_enough_to_hold_it_back() -> None:
    p = _paper()
    mixed = Paper(p.deployments, p.live_code, {1: (RISK, False), 2: (RISK, True)}, p.exit,
                  p.exit_config, p.monitoring)  # fmt: skip
    assert unmet(_run(), _gates(), mixed) == [
        "a paper deployment ran under risk limits not set by the owner"
    ]
