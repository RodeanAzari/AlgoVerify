"""The record of a deployment: every event from the broker and every minute bar the
strategy saw, in the order they happened (decision 0052).

One file, ``<deployment folder>/events.jsonl``: one canonical JSON object a line,
numbered from 0, written and flushed to disk before the runner acts on it. A LEAN
rerun over the recorded bars (A4 step 3, reconciliation) reads it back. The file stays
on this machine with the deployment; it holds trades and prices, so it is never
logged or sent anywhere (CLAUDE.md rule 9).

Besides what the broker reports, the runner records its own decisions: each order it
asks for (before sending it) and the id it got, each order refused and why, orders
the session's rebuilt history would have triggered and that were not sent, alerts,
and the reason it began stopping. The bars rebuilt from IBKR's history after a late
start are their own kind, so a rerun knows which bars came from where.

Reading checks the numbering. A last line cut short (a crash while writing) is
reported as ``partial_end``, never dropped silently.
"""

import json
import os
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import IO, Any, get_args, get_type_hints

from live.bars import MinuteBar
from live.broker import (
    BrokerMessage,
    Commission,
    Connection,
    Contract,
    Event,
    Execution,
    FiveSecondBar,
    OrderUpdate,
)
from pipeline.ledger.canonical import JSONValue, canonical_json

FILE = "events.jsonl"


@dataclass(frozen=True)
class HistoryBar(MinuteBar):
    """A minute bar rebuilt from IBKR's one-minute history after a late start; ``parts``
    is 0."""


@dataclass(frozen=True)
class OrderRequest:
    time: datetime
    ref: str
    contract: Contract
    quantity: int


@dataclass(frozen=True)
class OrderPlaced:
    ref: str
    order_id: int


@dataclass(frozen=True)
class OrderRefused:
    time: datetime
    contract: Contract
    quantity: int
    reason: str


@dataclass(frozen=True)
class OrderNotSent:
    """An order the rebuilt history triggered: it was due before the runner started."""

    time: datetime  # when it was due: the end of the bar that triggered it
    contract: Contract
    quantity: int


@dataclass(frozen=True)
class Alert:
    time: datetime
    text: str


@dataclass(frozen=True)
class Stopping:
    time: datetime
    reason: str  # a StopReason value
    error: str | None  # an error's name, never its message


Decision = OrderRequest | OrderPlaced | OrderRefused | OrderNotSent | Alert | Stopping
Entry = Event | MinuteBar | Decision
_KINDS: dict[str, type[Any]] = {
    "five_second_bar": FiveSecondBar,
    "minute_bar": MinuteBar,
    "execution": Execution,
    "commission": Commission,
    "order_update": OrderUpdate,
    "connection": Connection,
    "broker_message": BrokerMessage,
    "history_bar": HistoryBar,
    "order_request": OrderRequest,
    "order_placed": OrderPlaced,
    "order_refused": OrderRefused,
    "order_not_sent": OrderNotSent,
    "alert": Alert,
    "stopping": Stopping,
}
_KIND_OF = {cls: kind for kind, cls in _KINDS.items()}


class RecordError(ValueError):
    """The record cannot be read as written."""


def _encode(value: object) -> JSONValue:
    if isinstance(value, bool | int | str) or value is None:
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise RecordError("a naive time cannot be recorded")
        return value.astimezone(UTC).isoformat()
    if isinstance(value, Contract):
        return {"root": value.root, "month": value.month}
    raise RecordError(f"cannot record a {type(value).__name__}")


def _decode(cls: type[Any], data: dict[str, JSONValue]) -> Entry:
    hints = get_type_hints(cls)
    if set(data) != set(hints):
        raise RecordError(f"a {cls.__name__} with other fields than its own")
    values: dict[str, object] = {}
    for name, hint in hints.items():
        raw, types = data[name], set(get_args(hint)) or {hint}
        if raw is None and type(None) in types:
            values[name] = None
        elif datetime in types and isinstance(raw, str):
            values[name] = datetime.fromisoformat(raw)
        elif Decimal in types and isinstance(raw, str):
            values[name] = Decimal(raw)
        elif Contract in types and isinstance(raw, dict):
            values[name] = Contract(str(raw["root"]), int(str(raw["month"])))
        elif any(t in (bool, int, str) and type(raw) is t for t in types):
            values[name] = raw
        else:
            raise RecordError(f"a {cls.__name__}'s {name} of the wrong type")
    entry: Entry = cls(**values)
    return entry


class Recorder:
    """Appends entries to a new record in ``folder``."""

    def __init__(self, folder: Path) -> None:
        self._file: IO[bytes] = (folder / FILE).open("xb")  # never over an earlier record
        self._seq = 0

    def write(self, entry: Entry) -> None:
        payload: dict[str, JSONValue] = {"seq": self._seq, "kind": _KIND_OF[type(entry)]}
        for f in fields(entry):
            payload[f.name] = _encode(getattr(entry, f.name))
        self._file.write(canonical_json(payload) + b"\n")
        self._file.flush()
        os.fsync(self._file.fileno())
        self._seq += 1

    def close(self) -> None:
        self._file.close()


@dataclass(frozen=True)
class Record:
    entries: list[Entry]
    partial_end: bool  # the last line was cut short and is not in ``entries``


def read_record(folder: Path) -> Record:
    data = (folder / FILE).read_bytes()
    lines = data.split(b"\n")
    partial_end = lines[-1] != b""
    entries: list[Entry] = []
    for seq, line in enumerate(lines[:-1]):
        try:
            payload = json.loads(line)
            if not isinstance(payload, dict) or payload.pop("seq", None) != seq:
                raise RecordError(f"line {seq} is out of sequence")
            cls = _KINDS.get(payload.pop("kind", None))
            if cls is None:
                raise RecordError(f"line {seq} is of no known kind")
            entries.append(_decode(cls, payload))
        except RecordError:
            raise
        except (ValueError, KeyError, TypeError, InvalidOperation) as e:
            raise RecordError(f"line {seq} cannot be read") from e
    return Record(entries, partial_end)
