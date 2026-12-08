"""Gate 09's statistic: where the holdout Sharpe falls among development windows (0047).

docs/03: gate 09 passes if the holdout result is inside the range the earlier gates
predicted. The owner's rule (8 Dec 2026): resample the trial's development session
returns i.i.d. with replacement, as gate 08 does (decision 0035), into ``paths`` windows
as long as the holdout; take each window's Sharpe; the statistic is the share of windows
whose Sharpe is strictly below the holdout Sharpe. The mark (thresholds config) is 0.05:
a holdout Sharpe below the 5th percentile of the windows fails. A holdout Sharpe above
the 95th percentile is reported in the details, never failed.

Sharpe is per period, on simple returns of session-close equity, the convention every
other gate uses (decision 0013). Sessions are treated as independent, so clustered
returns can make the range too narrow, as in gate 08.
"""

from collections.abc import Sequence
from decimal import Decimal

import numpy as np

from pipeline.gates.runner import Measurement
from pipeline.ledger.canonical import JSONValue
from pipeline.stats.annualisation import sharpe_ratio, sharpe_ratios, simple_returns

STATISTIC = "holdout_sharpe_percentile"
PATHS = 10_000


def _text(x: float) -> str:
    return f"{x:.6f}"


def holdout_sharpe_percentile(
    development_equity: Sequence[Decimal],
    holdout_equity: Sequence[Decimal],
    rng: np.random.Generator,
    paths: int = PATHS,
) -> Measurement:
    """Gate 09's measurement from two session-close equity curves, oldest first.

    Raises if the holdout has fewer than three closes, or if the holdout or any resampled
    window has no variation (Sharpe undefined): the gate is then an error."""
    if paths < 1:
        raise ValueError("paths must be at least 1")
    development = simple_returns([float(v) for v in development_equity])
    holdout = simple_returns([float(v) for v in holdout_equity])
    if holdout.size < 2:
        raise ValueError("the holdout needs at least two session returns")
    if development.size < 2:
        raise ValueError("the development run needs at least two session returns")
    observed = sharpe_ratio(holdout)
    windows = rng.choice(development, size=(holdout.size, paths), replace=True)
    sharpes = sharpe_ratios(windows)
    below = int(np.count_nonzero(sharpes < observed))
    p05, p50, p95 = (float(x) for x in np.percentile(sharpes, [5, 50, 95]))
    details: dict[str, JSONValue] = {
        "holdout_sharpe": _text(observed),
        "window_sharpe_p05": _text(p05),
        "window_sharpe_p50": _text(p50),
        "window_sharpe_p95": _text(p95),
        "above_range": observed > p95,
        "holdout_returns": int(holdout.size),
        "development_returns": int(development.size),
        "paths": paths,
    }
    return Measurement(STATISTIC, Decimal(below) / Decimal(paths), details)
