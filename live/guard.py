"""The risk guard between a strategy's live version and the broker (docs/12-owner-first.md,
"Paper and live trading"; decisions 0051 and 0052).

The rules are 0051's, now in plain Python because trading no longer runs in LEAN:

- Before every order: refused if it would take the position in its contract beyond
  ``max_position`` contracts, counting orders still open, or if ``max_open_orders``
  orders are already open. An order that only reduces the position (open orders
  counted) is always allowed, so the guard can flatten.
- On every bar, before the strategy sees it: the kill switch, then the day's loss. The
  loss is the deployment's value at its first check of the session (CME, 18:00 New
  York) minus its value now; at ``max_daily_loss`` dollars or more the guard stops.
- The kill switch is a file holding a UTC time (ISO 8601); once the clock reaches it the
  guard stops. A kill file that cannot be read as such a time stops it at once.
- Once stopping, only orders that reduce a position are allowed. The runner cancels
  open orders, closes every position and ends the deployment once flat.

The guard decides; it holds no broker connection. Its messages name limits and
reasons, never strategy content (CLAUDE.md rule 9).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from live.config import RiskLimits
from live.ledger import StopReason

NEW_YORK = ZoneInfo("America/New_York")
SESSION_SHIFT = timedelta(hours=6)  # 18:00 New York is 00:00 of the session's day
_KILL_NOW = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Order:
    id: int
    contract: str
    quantity: int  # signed: positive buys, negative sells


class Guard:
    def __init__(self, limits: RiskLimits) -> None:
        self.limits = limits
        self.stopping: StopReason | None = None
        self._session: object = None
        self._session_start_value = Decimal(0)

    def refusal(self, order: Order, held: int, open_orders: Sequence[Order]) -> str | None:
        """Why ``order`` may not be sent, or None. ``held`` is the position in its
        contract; ``open_orders`` are every order still open at the broker."""
        if order.quantity == 0:
            return "guard: an order for no contracts"
        others = [o for o in open_orders if o.id != order.id]
        pending = sum(o.quantity for o in others if o.contract == order.contract)
        exposure = held + pending  # if every open order filled
        if exposure != 0 and order.quantity * exposure < 0 and abs(order.quantity) <= abs(exposure):
            return None  # it only reduces the position
        if self.stopping is not None:
            return f"guard: stopping ({self.stopping}); only orders that reduce a position"
        if len(others) + 1 > self.limits.max_open_orders:
            return f"guard: more than {self.limits.max_open_orders} open orders"
        if abs(exposure + order.quantity) > self.limits.max_position:
            return f"guard: position beyond {self.limits.max_position} contracts"
        return None

    def check(self, now: datetime, value: Decimal, kill_at: datetime | None) -> StopReason | None:
        """Run on every bar before the strategy sees it. ``value`` is the deployment's
        value now (cash and open positions marked, after costs). Returns the reason
        once stopping."""
        if now.utcoffset() is None:
            raise ValueError("the guard needs a timezone-aware time")
        if self.stopping is None and kill_at is not None and now >= kill_at:
            self.stopping = StopReason.KILL_SWITCH
        if self.stopping is None:
            session = (now.astimezone(NEW_YORK) + SESSION_SHIFT).date()
            if session != self._session:
                self._session, self._session_start_value = session, value
            elif self._session_start_value - value >= self.limits.max_daily_loss:
                self.stopping = StopReason.RISK_BREACH
        return self.stopping


def read_kill_time(path: Path) -> datetime | None:
    """The kill time in ``path``, None if there is no file, or the earliest time if the
    file cannot be read as a UTC time: an unreadable kill is never ignored."""
    try:
        content = path.read_text().strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        return _KILL_NOW
    try:
        when = datetime.fromisoformat(content.replace("Z", "+00:00"))
    except ValueError:
        return _KILL_NOW
    if when.utcoffset() is None:
        return _KILL_NOW
    return when.astimezone(UTC)
