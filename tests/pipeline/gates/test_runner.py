"""The gate runner (CLAUDE.md rules 3, 4 and 5; docs/03 "Two run modes", "Three rules").

Why it matters: the verdict is the first failed gate, whatever comes after; a gate that
could not run is an error, never a pass; a diagnostic run sees everything up to gate 08
but never the holdout; not-applicable is never shown as passed; and marks come only from
the config, so the same measurement judged against a different version can change result.
"""

import json
from decimal import Decimal

import pytest

from pipeline.gates.runner import Gate, GateResult, Measurement, Mode, Outcome, run_gates
from pipeline.gates.thresholds import GateThreshold, Op, Thresholds
from pipeline.spec.schema import GateId

STAT = {f"{g:02d}": f"stat_{g:02d}" for g in range(12)}


GATE_MODES = [Mode.STANDARD, Mode.DIAGNOSTIC]  # research runs have no gates


def _thresholds(**marks: str) -> Thresholds:
    """Gates 00 to 11 with ``>= 1`` unless overridden; ``"report"`` means a report gate."""
    gates = {}
    for g, stat in STAT.items():
        mark = marks.get(f"g{g}", "1")
        gates[g] = (
            GateThreshold(statistic=stat, op=Op.REPORT)
            if mark == "report"
            else GateThreshold(statistic=stat, op=Op.GE, mark=mark)
        )
    return Thresholds(version=1, published=False, published_at=None, note="", gates=gates)  # type: ignore[arg-type]


def _gate(g: str, value: str | None, calls: list[str] | None = None) -> Gate:
    def measure() -> Measurement:
        if calls is not None:
            calls.append(g)
        return Measurement(STAT[g], None if value is None else Decimal(value))

    return Gate(g, measure)  # type: ignore[arg-type]


def _raising(g: str, exc: Exception) -> Gate:
    def measure() -> Measurement:
        raise exc

    return Gate(g, measure)  # type: ignore[arg-type]


def _all(gate_id: GateId) -> bool:
    return True


def _outcomes(results: list[GateResult]) -> list[str]:
    return [r.result.value for r in results]


# values: 00 pass, 01 fail, 02 pass, 03 fail, 04 pass
VALUES = ["2", "0", "5", "0", "3"]


def test_standard_run_stops_at_the_first_failure() -> None:
    calls: list[str] = []
    gates = [_gate(f"0{i}", v, calls) for i, v in enumerate(VALUES)]
    verdict = run_gates(gates, _thresholds(), mode=Mode.STANDARD, applies=_all)

    assert verdict.first_failed == "01"
    assert _outcomes(verdict.results) == ["pass", "fail", "not_run", "not_run", "not_run"]
    assert calls == ["00", "01"]  # later gates never ran
    assert verdict.thresholds_version == "1-draft"
    assert all(r.thresholds_version == "1-draft" for r in verdict.results)


def test_diagnostic_run_continues_but_keeps_the_first_failure_as_verdict() -> None:
    gates = [_gate(f"0{i}", v) for i, v in enumerate(VALUES)]
    verdict = run_gates(gates, _thresholds(), mode=Mode.DIAGNOSTIC, applies=_all)

    assert verdict.first_failed == "01"
    assert _outcomes(verdict.results) == ["pass", "fail", "pass", "fail", "pass"]
    assert [r.after_rejection for r in verdict.results] == [False, False, True, True, True]


def test_only_gates_that_ran_are_marked_after_rejection() -> None:
    gates = [_gate("00", "0"), _gate("01", "2"), _gate("02", "2")]
    verdict = run_gates(gates, _thresholds(), mode=Mode.DIAGNOSTIC, applies=lambda g: g != "02")
    assert _outcomes(verdict.results) == ["fail", "pass", "not_applicable"]
    assert [r.after_rejection for r in verdict.results] == [False, True, False]


@pytest.mark.parametrize("mode", GATE_MODES)
def test_all_passing_has_no_failed_gate(mode: Mode) -> None:
    gates = [_gate(f"0{i}", "1") for i in range(9)]
    verdict = run_gates(gates, _thresholds(), mode=mode, applies=_all)
    assert verdict.first_failed is None
    assert set(_outcomes(verdict.results)) == {"pass"}


@pytest.mark.parametrize("gate_id", ["09", "10", "11"])
def test_diagnostic_run_refuses_gates_after_08(gate_id: str) -> None:
    gates = [_gate("08", "1"), _gate(gate_id, "1")]
    with pytest.raises(ValueError, match="never opens the holdout"):
        run_gates(gates, _thresholds(), mode=Mode.DIAGNOSTIC, applies=_all)


def test_a_research_run_has_no_gates() -> None:
    # Research mode never runs the gates (docs/12, decision 0036); asking is a bug.
    with pytest.raises(ValueError, match="no gates"):
        run_gates([_gate("00", "1")], _thresholds(), mode=Mode.RESEARCH, applies=_all)
    with pytest.raises(ValueError, match="no gates"):
        run_gates([], _thresholds(), mode=Mode.RESEARCH, applies=_all)


def test_standard_run_may_include_later_gates() -> None:
    gates = [_gate("08", "1"), _gate("09", "1")]
    assert run_gates(gates, _thresholds(), mode=Mode.STANDARD, applies=_all).first_failed is None


@pytest.mark.parametrize("mode", GATE_MODES)
def test_an_exception_is_an_error_that_stops_the_run_and_hides_its_message(mode: Mode) -> None:
    gates = [_gate("00", "2"), _raising("01", ValueError("fast=5 is secret")), _gate("02", "2")]
    verdict = run_gates(gates, _thresholds(), mode=mode, applies=_all)

    assert verdict.first_failed == "01"
    assert _outcomes(verdict.results) == ["pass", "error", "not_run"]
    assert verdict.results[1].details == {"error": "ValueError"}


@pytest.mark.parametrize(
    ("gate", "reason"),
    [
        (_gate("00", "NaN"), "not a finite number"),
        (_gate("00", "Infinity"), "not a finite number"),
        (_gate("00", None), "not a finite number"),
        (Gate("00", lambda: Measurement("other_stat", Decimal(5))), "config expects stat_00"),
        (
            Gate("00", lambda: Measurement("stat_00", Decimal(5), {"x": 0.5})),  # type: ignore[dict-item]
            "canonical JSON",
        ),
    ],
)
def test_a_value_that_cannot_be_judged_is_an_error(gate: Gate, reason: str) -> None:
    verdict = run_gates([gate], _thresholds(), mode=Mode.STANDARD, applies=_all)
    result = verdict.results[0]
    assert result.result is Outcome.ERROR
    assert reason in str(result.details["error"])
    assert result.value is None  # an error keeps no value
    assert verdict.first_failed == "00"


def test_a_gate_missing_from_the_config_is_an_error_and_does_not_run() -> None:
    calls: list[str] = []
    t = _thresholds()
    partial = t.model_copy(update={"gates": {k: v for k, v in t.gates.items() if k != "01"}})
    gates = [_gate("00", "2", calls), _gate("01", "2", calls)]
    verdict = run_gates(gates, partial, mode=Mode.STANDARD, applies=_all)
    assert _outcomes(verdict.results) == ["pass", "error"]
    assert calls == ["00"]


def test_not_applicable_gates_do_not_run_and_are_not_passes() -> None:
    calls: list[str] = []
    gates = [_gate(f"0{i}", "2", calls) for i in range(3)]
    verdict = run_gates(gates, _thresholds(), mode=Mode.STANDARD, applies=lambda g: g != "01")
    assert _outcomes(verdict.results) == ["pass", "not_applicable", "pass"]
    assert calls == ["00", "02"]
    assert verdict.first_failed is None


def test_a_report_gate_never_stops_the_run() -> None:
    gates = [_gate("07", "2"), _gate("08", "-1000")]
    verdict = run_gates(gates, _thresholds(g08="report"), mode=Mode.STANDARD, applies=_all)
    assert _outcomes(verdict.results) == ["pass", "reported"]
    assert verdict.first_failed is None
    report_with_no_value = run_gates([_gate("08", None)], _thresholds(g08="report"),
                                     mode=Mode.STANDARD, applies=_all)  # fmt: skip
    assert report_with_no_value.results[0].result is Outcome.REPORTED


def test_the_mark_comes_from_the_config() -> None:
    gate = _gate("06", "0.95")
    strict = run_gates([gate], _thresholds(g06="0.96"), mode=Mode.STANDARD, applies=_all)
    lenient = run_gates([gate], _thresholds(g06="0.95"), mode=Mode.STANDARD, applies=_all)
    assert strict.results[0].result is Outcome.FAIL
    assert lenient.results[0].result is Outcome.PASS
    assert (lenient.results[0].op, lenient.results[0].mark) == (Op.GE, "0.95")


@pytest.mark.parametrize("ids", [["01", "00"], ["00", "00"]])
def test_gates_must_be_in_order_and_unique(ids: list[str]) -> None:
    with pytest.raises(ValueError, match="ascending"):
        run_gates([_gate(i, "1") for i in ids], _thresholds(), mode=Mode.STANDARD,
                  applies=_all)  # fmt: skip


# --- Checks beyond the gate's statistic (decision 0029) ---------------------------------


def _with_checks() -> Thresholds:
    gate = GateThreshold.model_validate_json(json.dumps(
        {"statistic": "trades", "op": ">=", "mark": "200",
         "checks": [{"statistic": "years", "op": ">=", "mark": "5"},
                    {"statistic": "match", "op": ">=", "mark": "1"}]}
    ))  # fmt: skip
    return Thresholds(version=1, published=False, published_at=None, note="",
                      gates={"00": gate})  # fmt: skip


def _checked(
    trades: str, checks: dict[str, str], details: dict[str, object] | None = None
) -> GateResult:
    m = Measurement("trades", Decimal(trades), dict(details or {}),  # type: ignore[arg-type]
                    {k: Decimal(v) for k, v in checks.items()})  # fmt: skip
    gate = Gate("00", lambda: m)
    return run_gates([gate], _with_checks(), mode=Mode.STANDARD, applies=_all).results[0]


def test_a_gate_passes_only_if_its_statistic_and_every_check_pass() -> None:
    assert _checked("200", {"years": "5", "match": "1"}).result is Outcome.PASS
    # Each part alone fails the gate, at the boundary on the wrong side.
    assert _checked("199", {"years": "5", "match": "1"}).result is Outcome.FAIL
    assert _checked("500", {"years": "4.99", "match": "1"}).result is Outcome.FAIL
    assert _checked("500", {"years": "9", "match": "0.999"}).result is Outcome.FAIL


def test_each_checks_value_mark_and_result_are_recorded() -> None:
    r = _checked("250", {"years": "4", "match": "1"}, {"n": 3})
    assert (r.statistic, r.value, r.mark) == ("trades", Decimal(250), "200")
    assert r.details == {
        "n": 3,
        "checks": {
            "years": {"value": "4", "op": ">=", "mark": "5", "result": "fail"},
            "match": {"value": "1", "op": ">=", "mark": "1", "result": "pass"},
        },
    }


@pytest.mark.parametrize(
    "checks",
    [{"years": "5"}, {"years": "5", "match": "1", "extra": "1"}, {"years": "5", "match": "NaN"}],
)
def test_missing_extra_or_non_finite_checks_are_errors(checks: dict[str, str]) -> None:
    r = _checked("500", checks)
    assert r.result is Outcome.ERROR and r.value is None


def test_the_checks_key_in_details_is_reserved() -> None:
    r = _checked("500", {"years": "5", "match": "1"}, {"checks": "mine"})
    assert r.result is Outcome.ERROR


@pytest.mark.parametrize("mode", GATE_MODES)
def test_watchers_hear_every_result_and_each_gate_before_it_measures(mode: Mode) -> None:
    # The live page (decision 0068) shows what run_gates decided, gate by gate: every
    # result the verdict keeps, skipped gates included, and a gate as running only
    # just before it measures. Watching changes nothing.
    events: list[tuple[str, str]] = []
    calls: list[str] = []

    def measuring(g: str) -> Gate:
        inner = _gate(g, VALUES[int(g)], calls)

        def measure() -> Measurement:
            events.append(("measure", g))
            return inner.measure()

        return Gate(g, measure)  # type: ignore[arg-type]

    gates = [measuring(f"0{i}") for i in range(5)]
    applies = lambda g: g != "02"  # noqa: E731
    watched = run_gates(gates, _thresholds(), mode=mode, applies=applies,
                        starting=lambda g: events.append(("start", g)),
                        judged=lambda r: events.append(("judged", r.gate)))  # fmt: skip
    plain = run_gates([_gate(f"0{i}", v) for i, v in enumerate(VALUES)], _thresholds(),
                      mode=mode, applies=applies)  # fmt: skip
    assert watched == plain
    judged = [g for kind, g in events if kind == "judged"]
    assert judged == [r.gate for r in watched.results] == ["00", "01", "02", "03", "04"]
    for g in calls:  # each gate that measured was started just before it measured
        i = events.index(("measure", g))
        assert events[i - 1] == ("start", g)
    assert [g for kind, g in events if kind == "start"] == calls
    assert ("start", "02") not in events  # not applicable: never measured
