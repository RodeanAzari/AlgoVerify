"""Run gates in order and decide the verdict (docs/03, CLAUDE.md rules 3, 4 and 5).

A gate only measures: it returns its statistic's value and details. The runner looks up
the mark in the thresholds config and judges, so no gate can hold a pass mark.

- The verdict is the first gate whose result is ``fail`` or ``error``.
- ``error`` means the gate could not produce a trustworthy value: it raised, the config has
  no threshold for it, it measured a different statistic or set of checks than the config
  names, or a value is not a finite number. An error stops the run in both modes.
- A gate with checks (decision 0029) passes only if its statistic and every check pass.
  Each check's value, mark and result are recorded under ``details["checks"]``.
- A gate the spec declares not applicable is ``not_applicable`` and never runs.
- Standard mode stops at the first failure; later gates are ``not_run``.
- Diagnostic mode continues after a failure through gate 08 and marks the results of gates
  that ran after it ``after_rejection`` (shown as "diagnostic, after rejection"). It
  refuses any gate after 08, so it can never open the holdout.

Error details carry the exception type only: a message could quote strategy content.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import StrEnum

from pipeline.gates.thresholds import Op, Thresholds
from pipeline.ledger.canonical import CanonicalJSONError, JSONValue, canonical_json
from pipeline.spec.schema import GateId

_DIAGNOSTIC_LAST_GATE = "08"


class Mode(StrEnum):
    STANDARD = "standard"
    DIAGNOSTIC = "diagnostic"
    RESEARCH = "research"  # a research run: no gates (docs/12, decision 0036)


class Outcome(StrEnum):
    PASS = "pass"  # noqa: S105 (a result label, not a password)
    FAIL = "fail"
    ERROR = "error"
    REPORTED = "reported"
    NOT_RUN = "not_run"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class Measurement:
    """What a gate returns. ``value`` is None only for a gate whose op is ``report``.
    ``checks`` holds the value of each further check the config lists for the gate."""

    statistic: str
    value: Decimal | None
    details: dict[str, JSONValue] = field(default_factory=dict)
    checks: dict[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class Gate:
    id: GateId
    measure: Callable[[], Measurement]


@dataclass(frozen=True)
class GateResult:
    gate: GateId
    result: Outcome
    statistic: str | None
    value: Decimal | None
    op: Op | None
    mark: str | None
    details: dict[str, JSONValue]
    thresholds_version: str
    after_rejection: bool = False


@dataclass(frozen=True)
class Verdict:
    mode: Mode
    thresholds_version: str
    results: list[GateResult]

    @property
    def first_failed(self) -> GateId | None:
        """The verdict: the first gate that failed or errored, or None if none did."""
        return next(
            (r.gate for r in self.results if r.result in (Outcome.FAIL, Outcome.ERROR)), None
        )


def _judge(gate: Gate, thresholds: Thresholds) -> GateResult:
    version = thresholds.label
    threshold = thresholds.gates.get(gate.id)

    def error(reason: str, m: Measurement | None = None) -> GateResult:
        # An error keeps no value: there is none that can be trusted.
        return GateResult(
            gate.id, Outcome.ERROR, m.statistic if m else None, None,
            threshold.op if threshold else None, threshold.mark if threshold else None,
            {"error": reason}, version,
        )  # fmt: skip

    if threshold is None:
        return error(f"thresholds {version} has no entry for gate {gate.id}")
    try:
        m = gate.measure()
    except Exception as exc:  # noqa: BLE001 (docs/03: any exception in a gate is an error)
        return error(type(exc).__name__)
    if m.statistic != threshold.statistic:
        return error(f"gate measured {m.statistic}, config expects {threshold.statistic}", m)
    try:
        canonical_json(m.details)  # details are hashed into the ledger
    except CanonicalJSONError:
        return error("details are not canonical JSON (a float or unsupported type)", m)
    if threshold.op is Op.REPORT:
        outcome = Outcome.REPORTED
        if m.value is not None and not m.value.is_finite():
            return error("value is not a finite number", m)
        details = m.details
    else:
        if m.value is None or not m.value.is_finite():
            return error("value is not a finite number", m)
        wanted = {c.statistic for c in threshold.checks}
        if set(m.checks) != wanted:
            return error(f"gate measured checks {sorted(m.checks)}, config expects "
                         f"{sorted(wanted)}", m)  # fmt: skip
        if "checks" in m.details:
            return error("details use the reserved key 'checks'", m)
        if any(not v.is_finite() for v in m.checks.values()):
            return error("a check's value is not a finite number", m)
        passed = threshold.passes(m.value)
        judged: dict[str, JSONValue] = {}
        for c in threshold.checks:
            ok = c.passes(m.checks[c.statistic])
            passed = passed and ok
            judged[c.statistic] = {"value": str(m.checks[c.statistic]), "op": c.op.value,
                                   "mark": c.mark, "result": "pass" if ok else "fail"}  # fmt: skip
        outcome = Outcome.PASS if passed else Outcome.FAIL
        details = {**m.details, "checks": judged} if judged else m.details
    return GateResult(gate.id, outcome, m.statistic, m.value, threshold.op, threshold.mark,
                      details, version)  # fmt: skip


def _skipped(gate: GateId, outcome: Outcome, version: str) -> GateResult:
    return GateResult(gate, outcome, None, None, None, None, {}, version)


def run_gates(
    gates: Sequence[Gate],
    thresholds: Thresholds,
    *,
    mode: Mode,
    applies: Callable[[GateId], bool],
    starting: Callable[[GateId], None] | None = None,
    judged: Callable[[GateResult], None] | None = None,
) -> Verdict:
    """Run ``gates`` in order. ``applies`` is the spec's declaration (``Spec.applies``).
    ``starting`` is told each gate that is about to measure, ``judged`` every result as
    it is decided, including gates not run or not applicable (progress, decision 0068);
    neither changes a result."""
    ids = [g.id for g in gates]
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        raise ValueError("gates must be in ascending order, each once")
    if mode is Mode.RESEARCH:
        raise ValueError("a research run has no gates")
    if mode is Mode.DIAGNOSTIC and any(i > _DIAGNOSTIC_LAST_GATE for i in ids):
        raise ValueError("a diagnostic run stops at gate 08 and never opens the holdout")

    version = thresholds.label
    results: list[GateResult] = []
    rejected = stopped = False

    def keep(result: GateResult) -> None:
        results.append(result)
        if judged is not None:
            judged(result)

    for gate in gates:
        if stopped:
            keep(_skipped(gate.id, Outcome.NOT_RUN, version))
            continue
        if not applies(gate.id):
            keep(_skipped(gate.id, Outcome.NOT_APPLICABLE, version))
            continue
        if starting is not None:
            starting(gate.id)
        result = _judge(gate, thresholds)
        if rejected:
            result = replace(result, after_rejection=True)
        keep(result)
        if result.result is Outcome.ERROR or (
            result.result is Outcome.FAIL and mode is Mode.STANDARD
        ):
            stopped = True
        rejected = rejected or result.result in (Outcome.FAIL, Outcome.ERROR)
    return Verdict(mode, version, results)
