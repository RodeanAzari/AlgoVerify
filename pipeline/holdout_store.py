"""The holdout store: the one folder that may hold holdout data (decision 0045).

docs/03, "The holdout lock": the holdout is stored apart from everything else, and only
gate 09 reads it. Locally that is one folder, ``ALGOVERIFY_HOLDOUT_DIR`` or
``~/algoverify-data/holdout``. Every snapshot whose sessions reach a root's holdout lives
there; ``read_futures_snapshot``, which every run, gate, sample and the exit harness read
through, refuses any path inside it (``refuse_holdout_store``); and the Databento builder
writes a snapshot that reaches the holdout nowhere else (``refuse_holdout_outside``). Only
gate 09's runner (phase A3, step 4) may read the store.

This is a guard against mistakes, not against the owner: a copy made by hand outside
the store is not caught, and the raw vendor files also hold the holdout period.
"""

import os
from datetime import date
from pathlib import Path

from pipeline.holdout import HoldoutWindows

HOLDOUT_DIR_ENV = "ALGOVERIFY_HOLDOUT_DIR"


def holdout_store_dir() -> Path:
    """The store's folder, resolved. Only the store's own code and the builder call this."""
    configured = os.environ.get(HOLDOUT_DIR_ENV)
    path = Path(configured) if configured else Path.home() / "algoverify-data" / "holdout"
    return path.expanduser().resolve()


def in_holdout_store(path: Path) -> bool:
    """Whether ``path`` is the store or inside it, after following links."""
    return path.resolve().is_relative_to(holdout_store_dir())


def refuse_holdout_store(path: Path) -> None:
    """Raise if ``path`` is in the holdout store: only gate 09 reads it."""
    if in_holdout_store(path):
        raise PermissionError("that path is in the holdout store; only gate 09 reads it")


def refuse_holdout_outside(
    out: Path, root: str, sessions: list[date], holdout: HoldoutWindows
) -> None:
    """Raise if a snapshot of ``root`` with ``sessions`` would be written outside the store
    while reaching the root's holdout, or for a root with no holdout window."""
    if in_holdout_store(out):
        return
    if root not in holdout.starts:
        raise ValueError(f"no holdout window is set for root {root}: set one first")
    start = holdout.starts[root]
    if any(d >= start for d in sessions):
        raise PermissionError(
            f"the data reaches {root}'s holdout (from {start.isoformat()}): write it into"
            " the holdout store, or end it before the holdout"
        )
