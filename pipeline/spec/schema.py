"""The strategy spec: a structured definition of one trial, validated before it can run.

The format is described in docs/04-ai-layer.md; decision 0002 records the choices.

- The envelope is closed: unknown fields are refused everywhere.
- The rule sections (signal, entry, exit, weighting) are open mappings of
  snake_case keys to scalar values. A closed rule vocabulary waits for the
  code template in phase 4.
- Every content section carries a provenance label, because the review screen
  shows where each one came from. A spec with an unanswered gap cannot be
  represented: drafts are not specs.
- A spec is for stocks (``Universe``, ``Costs``) or for one futures root
  (``FuturesUniverse`` with its stated roll rule, ``FuturesCosts``), never a mix.
- Numbers are integers or decimals, never floats, so ``spec_hash`` follows the
  canonical JSON rules of decision 0001. Equal values hash equally: ``5.0`` is
  stored as ``5`` and ``0.50`` as ``0.5``.
"""

import re
from collections.abc import Mapping
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    model_validator,
)

from pipeline.ledger.canonical import JSONValue, canonical_json, sha256_hex

SCHEMA_VERSION = 1


_DECIMAL_TEXT = re.compile(r"-?[0-9]+(\.[0-9]+)?")


def _to_number(value: object) -> int | Decimal:
    # bool is an int subclass; True is not a number in a spec.
    if isinstance(value, bool):
        raise ValueError("must be a number")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        # Decimal strings are how a dumped spec stores non-integers; accept them back.
        if not _DECIMAL_TEXT.fullmatch(value):
            raise ValueError("must be a number or a plain decimal string")
        number = Decimal(value)
    elif isinstance(value, float):
        number = Decimal(str(value))
    elif isinstance(value, Decimal):
        number = value
    else:
        raise ValueError("must be a number")
    if not number.is_finite():
        raise ValueError("must be finite")
    if number == number.to_integral_value():
        return int(number)
    return number.normalize()


def _number_text(value: int | Decimal) -> int | str:
    # Decimals are hashed as fixed-point strings (decision 0001), never exponent form.
    return value if isinstance(value, int) else format(value, "f")


Number = Annotated[
    int | Decimal,
    BeforeValidator(_to_number),
    PlainSerializer(_number_text, when_used="json"),
]
Scalar = Annotated[
    str | bool | int | Decimal,
    BeforeValidator(lambda v: v if isinstance(v, str | bool) else _to_number(v)),
    PlainSerializer(
        lambda v: v if isinstance(v, str | bool) else _number_text(v), when_used="json"
    ),
]
SnakeName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]
RuleSection = Annotated[dict[SnakeName, Scalar | list[Scalar]], Field(min_length=1)]

GateId = Literal["00", "01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11"]


class _Closed(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Source(StrEnum):
    PLAIN_ENGLISH = "plain_english"
    PAPER = "paper"
    CODE = "code"
    PLATFORM_SOURCE = "platform_source"


class Provenance(StrEnum):
    """Where a section's content came from (shown on the spec review screen)."""

    USER_TEXT = "user_text"
    PAPER = "paper"
    ANSWER = "answer"
    DEFAULT = "default"


class Section(StrEnum):
    """The content sections that each need a provenance label."""

    UNIVERSE = "universe"
    SIGNAL = "signal"
    ENTRY = "entry"
    EXIT = "exit"
    WEIGHTING = "weighting"
    INDEX_CHANGES = "index_changes"
    COSTS = "costs"
    PARAMETERS = "parameters"
    RATIONALE = "rationale"


class Universe(_Closed):
    """Either a named index or a fixed list of symbols, never both."""

    index: Annotated[str, Field(pattern=r"^[A-Z0-9_]{1,32}$")] | None = None
    symbols: (
        Annotated[
            list[Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,14}$")]],
            Field(min_length=1),
        ]
        | None
    ) = None
    point_in_time: bool
    include_delisted: bool

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        if (self.index is None) == (self.symbols is None):
            raise ValueError("give exactly one of index or symbols")
        if self.symbols is not None and len(set(self.symbols)) != len(self.symbols):
            raise ValueError("symbols must not repeat")
        return self


class Costs(_Closed):
    per_side_bps: Annotated[Number, Field(ge=0)]


# The calendar months a strategy holds contracts in, e.g. [3, 6, 9, 12]: CME FX futures
# also list thin serial months (0.14% of 6E's volume, decision 0074). Absent: every listed
# month. Left out of the spec's JSON when absent, so specs written before it keep their hash.
HeldMonths = Annotated[
    list[Annotated[int, Field(ge=1, le=12)]] | None,
    Field(default=None, min_length=1, exclude_if=lambda v: v is None),
]


def _check_months(months: list[int] | None) -> None:
    if months is not None and months != sorted(set(months)):
        raise ValueError("months must be in order, without repeats")


class SessionsBeforeLastTradeRoll(_Closed):
    """Hold the nearest contract with more than ``sessions`` sessions left (decision 0024),
    among ``months`` when given (0074)."""

    rule: Literal["sessions_before_last_trade"]
    sessions: Annotated[int, Field(ge=0, le=60)]
    months: HeldMonths

    @model_validator(mode="after")
    def _months(self) -> Self:
        _check_months(self.months)
        return self


class VolumeCrossoverRoll(_Closed):
    """Roll once the next contract outtraded the held one in the previous session (0024),
    among ``months`` when given (0074)."""

    rule: Literal["volume_crossover"]
    months: HeldMonths

    @model_validator(mode="after")
    def _months(self) -> Self:
        _check_months(self.months)
        return self


RollSpec = Annotated[SessionsBeforeLastTradeRoll | VolumeCrossoverRoll, Field(discriminator="rule")]


class FuturesUniverse(_Closed):
    """One futures root, every contract kept, and the stated roll rule (no default).

    ``root`` is the snapshot's root name (decision 0022); CME's FX roots start with a
    digit (6E, 6J; decision 0074)."""

    root: Annotated[str, Field(pattern=r"^[A-Z0-9][A-Z0-9_]{0,15}$")]
    roll: RollSpec


class FuturesCosts(_Closed):
    """Fills at the trade bar plus slippage in ticks per side, and a commission per
    contract per side, in dollars (decision 0025)."""

    slippage_ticks: Annotated[int, Field(ge=0, le=100)]
    commission_per_contract: Annotated[Number, Field(ge=0)]


class Parameter(_Closed):
    """A free parameter: its chosen value and the range gate 04 explores."""

    value: Number
    range: tuple[Number, Number]

    @model_validator(mode="after")
    def _value_in_range(self) -> Self:
        low, high = self.range
        if not low < high:
            raise ValueError("range must be [low, high] with low < high")
        if not low <= self.value <= high:
            raise ValueError("value must lie inside range")
        return self


class ExpectedBehaviour(_Closed):
    """What a correct build looks like; the fidelity checks compare against it."""

    positions: Annotated[int, Field(ge=1)]
    holding_days: Annotated[Number, Field(gt=0)]
    turnover_per_week: Annotated[Number, Field(ge=0)]
    trades_per_year: Annotated[int, Field(ge=1)]


class GateApplicability(_Closed):
    gate: GateId
    reason: Text


class DesignChoice(_Closed):
    """One answer to a gap question."""

    question: Text
    answer: Text


class Spec(_Closed):
    schema_version: Literal[1]
    name: Annotated[str, Field(min_length=1, max_length=200)]
    source: Source
    universe: Universe | FuturesUniverse
    signal: RuleSection
    entry: RuleSection
    exit: RuleSection
    weighting: RuleSection
    index_changes: SnakeName
    costs: Costs | FuturesCosts
    parameters: dict[SnakeName, Parameter]
    rationale: Text
    expected_behaviour: ExpectedBehaviour
    applicable_gates: Literal["all"] | Annotated[list[GateApplicability], Field(min_length=1)]
    design_choices: list[DesignChoice]
    provenance: dict[Section, Provenance]

    @model_validator(mode="after")
    def _checks(self) -> Self:
        if isinstance(self.universe, FuturesUniverse) != isinstance(self.costs, FuturesCosts):
            raise ValueError("a futures universe needs futures costs, and only it")
        missing = set(Section) - set(self.provenance)
        if missing:
            raise ValueError(f"provenance missing for: {', '.join(sorted(missing))}")
        if self.applicable_gates != "all":
            gates = [g.gate for g in self.applicable_gates]
            if len(set(gates)) != len(gates):
                raise ValueError("applicable_gates lists a gate twice")
        if Provenance.ANSWER in self.provenance.values() and not self.design_choices:
            raise ValueError("a section labelled answer needs its design_choices entry")
        return self

    def applies(self, gate: GateId) -> bool:
        """Whether the spec declares ``gate`` applicable. Unlisted gates are not applicable."""
        if self.applicable_gates == "all":
            return True
        return any(g.gate == gate for g in self.applicable_gates)


def with_parameter_values(spec: Spec, values: Mapping[str, str]) -> Spec:
    """``spec`` with each declared parameter's value set from ``values`` (a run's
    parameters, as text), ranges unchanged: the spec of a chosen setting, which its
    gated trial runs under. Raises if a declared parameter is missing or out of range."""
    missing = sorted(set(spec.parameters) - set(values))
    if missing:
        raise ValueError(f"no value for declared parameters {missing}")
    parameters = {name: {"value": values[name], "range": list(p.range)}
                  for name, p in spec.parameters.items()}  # fmt: skip
    return Spec.model_validate({**spec.model_dump(), "parameters": parameters})


def spec_hash(spec: Spec) -> str:
    """SHA-256 of the spec's canonical JSON (decision 0001 rules).

    This is the ``spec_hash`` recorded in the ledger. Any change to the spec,
    including one parameter value, gives a new hash and is a new trial.
    """
    body: JSONValue = spec.model_dump(mode="json")
    return sha256_hex(canonical_json(body))
