"""Versioned config for deployments: risk limits and the paper period (docs/12-owner-first.md,
"Paper and live trading"; decision 0051).

One JSON file per version in ``live/config/``, never edited once a deployment has used
it: a change is a new version, and every deployment records the version and hash it ran
under. Risk limits are whole numbers (contracts, US dollars, orders), so the guard reads
them exactly. ``risk_set_by_owner`` is false while the limits are placeholders; such a
version allows paper trading only.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from pipeline.ledger.canonical import payload_hash

CONFIG_DIR = Path(__file__).resolve().parent / "config"


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class RiskLimits(_Strict):
    max_position: int = Field(ge=1)  # contracts per instrument, open orders included
    max_daily_loss: int = Field(ge=1)  # US dollars since the session's open, 18:00 New York
    max_open_orders: int = Field(ge=1)

    def parameters(self) -> dict[str, str]:
        """The limits as the guard reads them (live/lean/algoverify_guard.py)."""
        return {
            "risk_max_position": str(self.max_position),
            "risk_max_daily_loss": str(self.max_daily_loss),
            "risk_max_open_orders": str(self.max_open_orders),
        }


class LiveConfig(_Strict):
    version: int = Field(ge=1)
    note: str
    paper_trading_days: int = Field(ge=1)
    risk_set_by_owner: bool
    risk: RiskLimits

    @property
    def hash(self) -> str:
        return payload_hash(self.model_dump(mode="json"))


def load_live_config(version: int, directory: Path = CONFIG_DIR) -> LiveConfig:
    """Load one version. Raises if the file is missing, malformed or numbered wrongly."""
    config = LiveConfig.model_validate_json((directory / f"{version}.json").read_bytes())
    if config.version != version:
        raise ValueError(f"{version}.json declares version {config.version}")
    return config
