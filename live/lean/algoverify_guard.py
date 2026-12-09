# Risk guard for paper and live deployments (docs/12-owner-first.md, "Paper and live
# trading"; decision 0051). Copied next to the strategy by live/deploy.py; runs in LEAN.
#
# - Every order passes the brokerage model's can_submit_order, which LEAN calls before
#   it sends an order anywhere, whatever the strategy's code does. An order is refused
#   if it would take the position in its contract beyond "risk_max_position" contracts
#   (counting orders still open), or if "risk_max_open_orders" orders are already open.
#   An order that only reduces the position (open orders counted) is always allowed,
#   so the guard can flatten.
# - Each data slice, the loss since the session began (18:00 New York, the CME open)
#   is checked: total portfolio value at the session's first slice minus now. At
#   "risk_max_daily_loss" dollars or more, the guard stops the strategy.
# - The kill switch is a file, "/Control/kill", holding a UTC time (ISO 8601). Once the
#   algorithm's clock reaches it, the guard stops the strategy. Live, the clock is now.
#   A kill file that cannot be read as such a time stops the strategy at once.
# - Stopping: cancel open orders, sell or buy back every position, refuse every order
#   that does not reduce a position, stop calling the strategy, and quit once flat.
#   The reason is the runtime statistic "guard": "risk_breach" or "kill_switch".
#
# Messages carry no strategy content (CLAUDE.md rule 9): reasons and limits only.
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from AlgorithmImports import *  # noqa: F403

KILL_FILE = Path("/Control/kill")
NEW_YORK = ZoneInfo("America/New_York")
SESSION_SHIFT = timedelta(hours=6)  # 18:00 New York is 00:00 of the session's day


def _limit(algorithm, name: str) -> int:  # type: ignore[no-untyped-def]
    text = algorithm.get_parameter(name)
    if text is None or not text.isdigit() or int(text) <= 0:
        raise ValueError(f"the guard needs a positive whole number for {name}")
    return int(text)


class Guard:
    def __init__(self, algorithm) -> None:  # type: ignore[no-untyped-def]
        self.algorithm = algorithm
        self.max_position = _limit(algorithm, "risk_max_position")
        self.max_daily_loss = _limit(algorithm, "risk_max_daily_loss")
        self.max_open_orders = _limit(algorithm, "risk_max_open_orders")
        self.session = None
        self.session_start_value = None
        self.stopping = None  # the reason, once stopping

    def _held(self, symbol) -> float:  # type: ignore[no-untyped-def]
        return float(self.algorithm.portfolio[symbol].quantity)

    def _open_orders(self, exclude_id: int):  # type: ignore[no-untyped-def]
        return [o for o in self.algorithm.transactions.get_open_orders() if o.id != exclude_id]

    def refusal(self, order) -> str | None:  # type: ignore[no-untyped-def]
        """Why ``order`` may not be sent, or None."""
        others = self._open_orders(order.id)
        pending = sum(float(o.quantity) for o in others if o.symbol == order.symbol)
        exposure = self._held(order.symbol) + pending  # if every open order filled
        quantity = float(order.quantity)
        if exposure != 0 and quantity * exposure < 0 and abs(quantity) <= abs(exposure):
            return None  # it only reduces the position
        if self.stopping is not None:
            return f"guard: stopping ({self.stopping}); only orders that reduce a position"
        if len(others) + 1 > self.max_open_orders:
            return f"guard: more than {self.max_open_orders} open orders"
        if abs(exposure + quantity) > self.max_position:
            return f"guard: position beyond {self.max_position} contracts"
        return None

    def check(self) -> None:
        """Run on every data slice, before the strategy sees it."""
        algorithm = self.algorithm
        if self.stopping is None:
            requested = _kill_time()
            if requested is not None and algorithm.utc_time >= requested:
                self._stop("kill_switch")
        if self.stopping is None:
            value = float(algorithm.portfolio.total_portfolio_value)
            session = (algorithm.utc_time.astimezone(NEW_YORK) + SESSION_SHIFT).date()
            if session != self.session:
                self.session, self.session_start_value = session, value
            elif self.session_start_value - value >= self.max_daily_loss:
                self._stop("risk_breach")
        if self.stopping is not None:
            self._flatten()

    def _stop(self, reason: str) -> None:
        self.stopping = reason
        self.algorithm.set_runtime_statistic("guard", reason)
        self.algorithm.log(f"guard: stopping, {reason}")

    def _flatten(self) -> None:
        algorithm = self.algorithm
        algorithm.transactions.cancel_open_orders()
        invested = [h.symbol for h in algorithm.portfolio.values() if h.invested]
        for symbol in invested:
            algorithm.liquidate(symbol)
        if not invested and not algorithm.transactions.get_open_orders():
            algorithm.quit(f"guard: stopped, {self.stopping}")


def _kill_time() -> datetime | None:
    try:
        text = KILL_FILE.read_text().strip()
    except FileNotFoundError:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)  # unreadable: kill now, never ignore it
    if when.utcoffset() is None:
        return datetime.min.replace(tzinfo=UTC)
    return when.astimezone(UTC)


def guarded_model(base, guard: Guard):  # type: ignore[no-untyped-def]
    """An instance of brokerage model class ``base`` whose can_submit_order asks the
    guard first."""

    class GuardedBrokerageModel(base):
        def can_submit_order(self, security, order, message):  # type: ignore[no-untyped-def]
            reason = guard.refusal(order)
            if reason is not None:
                warning = BrokerageMessageType.WARNING  # noqa: F405
                return False, BrokerageMessageEvent(warning, "AlgoVerifyGuard", reason)  # noqa: F405
            return super().can_submit_order(security, order, message)

    return GuardedBrokerageModel()
