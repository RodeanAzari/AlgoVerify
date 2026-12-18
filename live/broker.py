"""What a deployment needs from a broker, and what the broker tells it (decision 0052).

The runner talks to IBKR through ``live/ibkr.py`` and, in tests, to a fake; both meet
``Broker``. Everything the broker reports arrives as an event, in order, from
``events``; the runner keeps its own book of orders and positions from those events and
records every one (``live/record.py``). Contracts are named by root and month, as in the
snapshot; the adapter turns them into the broker's own contracts.

Prices and money are ``Decimal`` as the broker sent them; ``None`` where it sent
nothing. Times are timezone-aware UTC.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

PAPER_PREFIX = "DU"  # IBKR names its paper accounts DU...


def is_paper(accounts: Sequence[str]) -> bool:
    """Every account the login manages is a paper account (and there is at least one)."""
    return bool(accounts) and all(a.startswith(PAPER_PREFIX) for a in accounts)


@dataclass(frozen=True)
class Contract:
    root: str
    month: int  # e.g. 202603

    @property
    def key(self) -> str:
        """The name the guard and the records use, e.g. "NQ 202603"."""
        return f"{self.root} {self.month}"


@dataclass(frozen=True)
class FiveSecondBar:
    contract: Contract
    start: datetime
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal | None
    volume: Decimal | None


@dataclass(frozen=True)
class HistoryMinute:
    """One completed minute of trades from the broker's history; ``start`` is its UTC
    start."""

    contract: Contract
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class Execution:
    exec_id: str
    order_id: int
    contract: Contract
    time: datetime
    quantity: int  # signed: positive bought, negative sold
    price: Decimal


@dataclass(frozen=True)
class Commission:
    exec_id: str
    amount: Decimal  # US dollars, commission and fees together


@dataclass(frozen=True)
class OrderUpdate:
    order_id: int
    status: str  # the broker's word: Submitted, Filled, Cancelled, Inactive, ...
    filled: int
    remaining: int


@dataclass(frozen=True)
class Connection:
    connected: bool  # False: logged out, gateway gone or the link to IBKR lost


@dataclass(frozen=True)
class BrokerMessage:
    code: int
    text: str
    order_id: int | None  # the order it is about, if any


Event = FiveSecondBar | Execution | Commission | OrderUpdate | Connection | BrokerMessage


class Broker(Protocol):
    def subscribe(self, contract: Contract) -> None:
        """Start five-second trade bars for ``contract``."""

    def minute_history(
        self, contract: Contract, start: datetime, end: datetime
    ) -> list[HistoryMinute]:
        """One-minute trade bars starting in [``start``, ``end``), oldest first; minutes
        without trades are absent. Waits for the answer."""

    def events(self, timeout: float) -> list[Event]:
        """Everything reported since the last call, waiting up to ``timeout`` seconds
        for the first."""

    def place_market(self, contract: Contract, quantity: int, ref: str) -> int:
        """Send a market order for ``quantity`` (signed) tagged ``ref``; its order id."""

    def cancel(self, order_id: int) -> None: ...

    def positions(self) -> dict[Contract, int]:
        """The account's positions in futures, from every source, not only ours."""
