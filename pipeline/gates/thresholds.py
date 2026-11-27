"""The thresholds config: pass marks, versioned, never in code (CLAUDE.md rule 3, docs/03).

One JSON file per version in ``pipeline/gates/thresholds/``, named ``<version>.json``.
Marks are decimal strings, never JSON numbers, so that a mark like 0.95 is exact and can
be hashed (decision 0001 refuses floats). A gate either has a comparison (``>=``, ``>``,
``<=``, ``<``) and a mark, or ``report``, which has no mark and never stops a run.

A version is either published, with a date, or unpublished. A run records the version it
used as ``thresholds_version``: ``"1"`` for a published version and ``"1-draft"`` for an
unpublished one, so a draft result can never be mistaken for a real one. Publishing,
and the ``threshold_change`` ledger event that goes with it, are not built yet: the owner
has not set the real marks (docs/10).
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pipeline.spec.schema import GateId

THRESHOLDS_DIR = Path(__file__).resolve().parent / "thresholds"

# Plain decimal text: optional minus, digits, optional fraction. No exponent, NaN or Infinity.
MarkText = Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")]


class Op(StrEnum):
    GE = ">="
    GT = ">"
    LE = "<="
    LT = "<"
    REPORT = "report"


class GateThreshold(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    statistic: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    op: Op
    mark: MarkText | None = None

    @model_validator(mode="after")
    def _mark_matches_op(self) -> Self:
        if (self.op is Op.REPORT) != (self.mark is None):
            raise ValueError("a comparison needs a mark; report takes none")
        return self

    def passes(self, value: Decimal) -> bool:
        """Whether ``value`` meets the mark. Only for comparisons; ``value`` must be finite."""
        if self.mark is None or not value.is_finite():
            raise ValueError("passes() needs a comparison and a finite value")
        mark = Decimal(self.mark)
        match self.op:
            case Op.GE:
                return value >= mark
            case Op.GT:
                return value > mark
            case Op.LE:
                return value <= mark
            case Op.LT:
                return value < mark
        raise ValueError(f"unhandled op {self.op}")


class Thresholds(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    version: int = Field(ge=1)
    published: bool
    published_at: date | None
    note: str
    gates: dict[GateId, GateThreshold]

    @model_validator(mode="after")
    def _published_has_a_date(self) -> Self:
        if self.published != (self.published_at is not None):
            raise ValueError("a published version needs published_at; a draft has none")
        return self

    @property
    def label(self) -> str:
        """The ``thresholds_version`` a run records."""
        return str(self.version) if self.published else f"{self.version}-draft"


def load_thresholds(version: int, directory: Path = THRESHOLDS_DIR) -> Thresholds:
    """Load one version. Raises if the file is missing, malformed or numbered wrongly."""
    # Strict JSON parsing: a mark written as a JSON number, or "true" for a bool, is refused.
    thresholds = Thresholds.model_validate_json((directory / f"{version}.json").read_bytes())
    if thresholds.version != version:
        raise ValueError(f"{version}.json declares version {thresholds.version}")
    return thresholds
