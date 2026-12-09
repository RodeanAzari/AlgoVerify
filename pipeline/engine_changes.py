"""Changes to how the engine simulates, as ledger events (decision 0054).

A trial's result depends on the rules the engine simulates by, such as how a market
order fills. When one changes, ``record_engine_change`` writes ``engine_change`` to a
workspace's ledger, once (migration 0012), so every trial before it in the chain is
visibly on the old rule. The event names the change in ``engine_version``; its payload
hash commits to the description below, which never changes once written.
"""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine

from pipeline.ledger.canonical import JSONValue, payload_hash
from pipeline.ledger.chain import EventKind, LedgerEntry, LedgerRecord
from pipeline.ledger.store import append_event, set_workspace

CHANGES: dict[str, dict[str, JSONValue]] = {
    "futures-fills-2": {
        "decision": "0054",
        "applies_to": "futures market orders, in LEAN and in gates 01, 02 and 03",
        "rule": "fills at the open of the contract's next one-minute bar that traded, after"
        " the bar the order was sent on, plus the stated slippage",
        "replaces": "filled at the close of the bar the order was sent on, plus the stated"
        " slippage (decision 0025)",
    },
}


def record_engine_change(
    db: Engine, workspace_id: str, change: str, clock: Callable[[], datetime]
) -> LedgerRecord:
    """Write ``engine_change`` for ``change``. The database refuses a second one."""
    if change not in CHANGES:
        raise ValueError(f"no engine change named {change}")
    with db.begin() as conn:
        set_workspace(conn, workspace_id)
        return append_event(conn, LedgerEntry(
            workspace_id=workspace_id, kind=EventKind.ENGINE_CHANGE, created_at=clock(),
            payload_hash=payload_hash({"change": change, **CHANGES[change]}),
            engine_version=change,
        ))  # fmt: skip
