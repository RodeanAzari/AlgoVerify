"""The deployment record (decision 0052).

Why it matters: reconciliation reruns LEAN on exactly what the strategy saw and
compares the fills, so the record must read back exactly what was written, in order,
with prices and money unrounded. A record that has been cut short, reordered or edited
must be reported, never read as if whole, and a new deployment must never write over
an old record.
"""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from live.bars import MinuteBar
from live.broker import (
    BrokerMessage,
    Commission,
    Connection,
    Contract,
    Execution,
    FiveSecondBar,
    OrderUpdate,
)
from live.record import (
    FILE,
    Alert,
    Entry,
    HistoryBar,
    OrderNotSent,
    OrderPlaced,
    OrderRefused,
    OrderRequest,
    Recorder,
    RecordError,
    Stopping,
    read_record,
)

NQ = Contract("NQ", 202406)
T = datetime(2024, 3, 5, 15, 11, tzinfo=UTC)
ENTRIES: list[Entry] = [
    Connection(connected=True),
    FiveSecondBar(
        NQ,
        T,
        Decimal("17002.25"),
        Decimal("17002.50"),
        Decimal("17002.00"),
        Decimal("17002.25"),
        Decimal("3"),
    ),
    FiveSecondBar(NQ, T + timedelta(seconds=5), None, None, None, None, Decimal("0")),
    MinuteBar("NQ", 202406, T, 68009, 68010, 68008, 68009, 3, parts=12),
    OrderUpdate(order_id=7, status="Submitted", filled=0, remaining=1),
    Execution("0001.01", 7, NQ, T + timedelta(minutes=1, seconds=2), 1, Decimal("17002.50")),
    Commission("0001.01", Decimal("2.2500000001")),
    BrokerMessage(1100, "Connectivity between IB and TWS has been lost.", None),
    BrokerMessage(201, "Order rejected", 8),
    HistoryBar("NQ", 202406, T - timedelta(minutes=1), 68000, 68011, 67999, 68009, 40, parts=0),
    OrderRequest(T, "d1:0", NQ, -1),
    OrderPlaced("d1:0", 9),
    OrderRefused(T, NQ, 2, "guard: position beyond 1 contracts"),
    OrderNotSent(T, NQ, 1),
    Alert(T, "IBKR connection lost"),
    Stopping(T, "risk_breach", None),
    Stopping(T, "error", "DelayedBars"),
]


def _write(folder: Path, entries: list[Entry]) -> None:
    recorder = Recorder(folder)
    for e in entries:
        recorder.write(e)
    recorder.close()


def test_every_kind_reads_back_exactly_in_order(tmp_path: Path) -> None:
    _write(tmp_path, ENTRIES)
    record = read_record(tmp_path)
    assert record.entries == ENTRIES and not record.partial_end


def test_times_are_recorded_in_utc(tmp_path: Path) -> None:
    new_york = datetime(2024, 3, 5, 10, 11, tzinfo=timezone(timedelta(hours=-5)))
    _write(tmp_path, [Execution("x", 1, NQ, new_york, -1, Decimal("1"))])
    assert b'"time":"2024-03-05T15:11:00+00:00"' in (tmp_path / FILE).read_bytes()
    (entry,) = read_record(tmp_path).entries
    assert isinstance(entry, Execution) and entry.time == T


def test_a_naive_time_is_refused(tmp_path: Path) -> None:
    recorder = Recorder(tmp_path)
    with pytest.raises(RecordError, match="naive"):
        recorder.write(Execution("x", 1, NQ, datetime(2024, 3, 5, 15), 1, Decimal("1")))


def test_a_new_record_never_writes_over_an_old_one(tmp_path: Path) -> None:
    _write(tmp_path, ENTRIES[:1])
    with pytest.raises(FileExistsError):
        Recorder(tmp_path)
    assert read_record(tmp_path).entries == ENTRIES[:1]


def test_a_last_line_cut_short_is_reported_not_read(tmp_path: Path) -> None:
    _write(tmp_path, ENTRIES[:3])
    path = tmp_path / FILE
    path.write_bytes(path.read_bytes()[:-20])
    record = read_record(tmp_path)
    assert record.entries == ENTRIES[:2] and record.partial_end


def _lines(folder: Path) -> list[bytes]:
    return (folder / FILE).read_bytes().split(b"\n")[:-1]


def _rewrite(folder: Path, lines: list[bytes]) -> None:
    (folder / FILE).write_bytes(b"".join(line + b"\n" for line in lines))


def test_a_missing_or_reordered_line_is_an_error(tmp_path: Path) -> None:
    _write(tmp_path, ENTRIES[:3])
    lines = _lines(tmp_path)
    _rewrite(tmp_path, [lines[0], lines[2]])
    with pytest.raises(RecordError, match="line 1 is out of sequence"):
        read_record(tmp_path)
    _rewrite(tmp_path, [lines[1], lines[0], lines[2]])
    with pytest.raises(RecordError, match="line 0 is out of sequence"):
        read_record(tmp_path)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        (b'{"seq":0,"kind":"trade","connected":true}', "no known kind"),
        (b'{"seq":0,"kind":"connection","connected":true,"extra":1}', "other fields"),
        (b'{"seq":0,"kind":"connection"}', "other fields"),
        (b'{"seq":0,"kind":"connection","connected":1}', "wrong type"),
        (b'{"seq":0,"kind":"commission","exec_id":"x","amount":2.25}', "wrong type"),
        (b'{"seq":0,"kind":"order_update","order_id":true,"status":"x","filled":0,'
         b'"remaining":1}', "wrong type"),
        (b'{"seq":0,"kind":"commission","exec_id":"x","amount":"lots"}', "cannot be read"),
        (b"[1, 2]", "out of sequence"),
        (b"not json", "cannot be read"),
    ],
)  # fmt: skip
def test_an_edited_line_is_an_error(tmp_path: Path, line: bytes, message: str) -> None:
    (tmp_path / FILE).write_bytes(line + b"\n")
    with pytest.raises(RecordError, match=message):
        read_record(tmp_path)
