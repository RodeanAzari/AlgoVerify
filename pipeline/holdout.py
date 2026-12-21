"""Holdout windows: where development data ends for each futures root (docs/03, "The
holdout lock"; docs/12, "Research mode"; decision 0036).

The holdout is the most recent slice of history, cut by date. Each root's start date
comes from versioned config (``holdout_windows/<n>.json``). A session dated on or after
the start is holdout. Research runs see only the sessions before it; gate 09 (phase A3)
will be the only reader of the rest.

A root with no window cannot be researched: nothing would keep its holdout unseen.
"""

from collections.abc import Sequence
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

HOLDOUT_WINDOWS_DIR = Path(__file__).parent / "holdout_windows"
HOLDOUT_WINDOWS_VERSION = 3


class HoldoutWindows(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    version: int = Field(ge=1)
    note: str
    starts: dict[str, date]

    def last_development_session(self, root: str, sessions: Sequence[date]) -> date:
        """The last of ``sessions`` before ``root``'s holdout starts.

        Raises if the root has no window or no session comes before it.
        """
        if root not in self.starts:
            raise ValueError(f"no holdout window is set for root {root}")
        before = [d for d in sessions if d < self.starts[root]]
        if not before:
            raise ValueError(f"no development data: every session of {root} is holdout")
        return max(before)


def load_holdout_windows(
    version: int = HOLDOUT_WINDOWS_VERSION, directory: Path = HOLDOUT_WINDOWS_DIR
) -> HoldoutWindows:
    """Load one version. Raises if the file is missing, malformed or numbered wrongly."""
    windows = HoldoutWindows.model_validate_json((directory / f"{version}.json").read_bytes())
    if windows.version != version:
        raise ValueError(f"{version}.json declares version {windows.version}")
    return windows
