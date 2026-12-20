"""Futures snapshots: every individual contract, as traded, in minute bars.

Phase A1 (docs/12-owner-first.md): the futures data adapter keeps every contract
separately; continuous series and rolls are derived from it by explicit rules, never
stored. Like the equity snapshot (``snapshot.py``, decision 0006), a futures snapshot
is a directory of Parquet tables and a manifest, written once and checked on every read:

    manifest.json       format, kind "futures", as-of date, source, SHA-256 of every file
    roots.parquet       one row per product: exchange calendar, tick size, multiplier
    sessions.parquet    each calendar's sessions: label date, open and close in UTC
    contracts.parquet   every contract month, expired ones included, with its first and
                        last trading session
    bars.parquet        one-minute trade bars per contract; prices in ticks
    indices.parquet     optional: daily closes of indices such as VIX (decision 0073)

Prices are integers counted in the root's tick size, so ES 4800.25 is 19201 at a 0.25
tick and a price off the tick grid cannot be stored. Tick size and multiplier are
decimal strings. Bar times are the UTC start of the minute; session dates are labels
(tz-naive midnight), as in the equity format.

A minute with no bar had no trades. Gaps are kept as gaps: nothing is filled, and code
that needs a price in a missing minute must say how it chose one. Error messages carry
keys and times only, never prices (CLAUDE.md rule 14).
"""

import json
import re
from dataclasses import dataclass, fields
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline.holdout_store import refuse_holdout_store
from pipeline.ledger.canonical import JSONValue, canonical_json, sha256_hex
from pipeline.marketdata.snapshot import SnapshotError

FORMAT_VERSION = 1
KIND = "futures"

# Column name -> kind. "utc" is tz-aware datetime64[ns, UTC]; "decimal" a decimal string.
SCHEMA: dict[str, dict[str, str]] = {
    "roots": {
        "root": "str",
        "calendar": "str",
        "tick_size": "decimal",
        "multiplier": "decimal",
        "currency": "str",
    },
    "sessions": {"calendar": "str", "date": "date", "open": "utc", "close": "utc"},
    "contracts": {"root": "str", "month": "int", "first_trade": "date", "last_trade": "date"},
    "bars": {
        "root": "str",
        "month": "int",
        "time": "utc",
        "open": "int",
        "high": "int",
        "low": "int",
        "close": "int",
        "volume": "int",
    },
    "indices": {"index": "str", "date": "date", "close": "decimal"},
}
OPTIONAL = {"indices"}  # tables a snapshot may leave out; the manifest says which it has
# Sort order on write, which is also each table's unique key.
KEYS: dict[str, list[str]] = {
    "roots": ["root"],
    "sessions": ["calendar", "date"],
    "contracts": ["root", "month"],
    "bars": ["root", "month", "time"],
    "indices": ["index", "date"],
}
_MINUTE = np.int64(60 * 10**9)


@dataclass(frozen=True)
class FuturesTables:
    roots: pd.DataFrame
    sessions: pd.DataFrame
    contracts: pd.DataFrame
    bars: pd.DataFrame
    indices: pd.DataFrame | None = None  # daily index closes, if the snapshot has them

    def items(self) -> list[tuple[str, pd.DataFrame]]:
        """The tables present, in schema order."""
        return [(f.name, getattr(self, f.name)) for f in fields(self)
                if getattr(self, f.name) is not None]  # fmt: skip


@dataclass(frozen=True)
class FuturesSnapshot:
    snapshot_id: str
    manifest: dict[str, JSONValue]
    tables: FuturesTables


def empty_table(name: str) -> pd.DataFrame:
    """A table with the right columns and types and no rows."""
    kinds = {"str": "str", "decimal": "str", "int": "int64", "date": "datetime64[ns]",
             "utc": "datetime64[ns, UTC]"}  # fmt: skip
    return pd.DataFrame({c: pd.Series(dtype=kinds[k]) for c, k in SCHEMA[name].items()})


def _ns(s: pd.Series) -> np.ndarray:
    """UTC times as int64 nanoseconds since the epoch."""
    return pd.DatetimeIndex(s).asi8


def _fail(table: str, rule: str, rows: pd.DataFrame | None = None) -> SnapshotError:
    sample = ""
    if rows is not None and len(rows):
        cols = [c for c in KEYS[table] if c in rows.columns]
        sample = f"; first: {rows[cols].iloc[0].to_dict()} ({len(rows)} rows)"
    return SnapshotError(f"{table}: {rule}{sample}")


def _positive_decimal(text: str) -> bool:
    """Digits with an optional fraction, above zero: '0.25' and '50', not '5e1' or '-1'."""
    return re.fullmatch(r"\d+(\.\d+)?", text) is not None and Decimal(text) > 0


def _check_columns(name: str, df: pd.DataFrame) -> None:
    expected = SCHEMA[name]
    if list(df.columns) != list(expected):
        raise _fail(name, f"columns must be {list(expected)}, got {list(df.columns)}")
    for col, kind in expected.items():
        s = df[col]
        if kind in ("str", "decimal"):
            if not pd.api.types.is_string_dtype(s) or s.isna().any() or (s == "").any():
                raise _fail(name, f"{col} must be non-empty strings")
            if kind == "decimal" and not s.map(_positive_decimal).all():
                raise _fail(name, f"{col} must be positive decimals written plainly")
        elif kind == "int":
            if s.dtype != "int64":
                raise _fail(name, f"{col} must be int64, got {s.dtype}")
        elif kind == "date":
            if s.dtype != "datetime64[ns]":
                raise _fail(name, f"{col} must be tz-naive datetime64[ns], got {s.dtype}")
            if s.isna().any():
                raise _fail(name, f"{col} is missing", df[s.isna()])
            if (s != s.dt.normalize()).any():
                raise _fail(name, f"{col} must be dates at midnight")
        else:
            if str(s.dtype) != "datetime64[ns, UTC]":
                raise _fail(name, f"{col} must be datetime64[ns, UTC], got {s.dtype}")
            if s.isna().any():
                raise _fail(name, f"{col} is missing", df[s.isna()])
            off = _ns(s) % _MINUTE != 0
            if off.any():
                raise _fail(name, f"{col} must be on a whole minute", df[off])


def validate(tables: FuturesTables) -> None:
    """Raise SnapshotError on the first broken rule. Returns None if the data is valid."""
    for name, df in tables.items():
        _check_columns(name, df)
        dup = df.duplicated(KEYS[name], keep=False)
        if dup.any():
            raise _fail(name, f"duplicate {KEYS[name]}", df[dup])
    _validate_sessions(tables.sessions)
    roots = tables.roots.set_index("root")
    unknown = ~roots["calendar"].isin(tables.sessions["calendar"])
    if unknown.any():
        raise _fail("roots", "calendar has no sessions", tables.roots[unknown.to_numpy()])
    _validate_contracts(tables.contracts, roots, tables.sessions)
    if tables.indices is not None:
        bad = ~tables.indices["index"].str.fullmatch(r"[A-Z0-9]+")
        if bad.any():
            raise _fail("indices", "index names must be capital letters and digits",
                        tables.indices[bad.to_numpy()])  # fmt: skip
    _validate_bars(tables.bars, tables.contracts, roots, tables.sessions)


def _validate_sessions(sessions: pd.DataFrame) -> None:
    if sessions.empty:
        raise _fail("sessions", "no sessions")
    s = sessions.sort_values(KEYS["sessions"])
    if (s["open"] >= s["close"]).any():
        raise _fail("sessions", "open must be before close", s[s["open"] >= s["close"]])
    same = s["calendar"] == s["calendar"].shift()
    overlap = same & (s["open"] < s["close"].shift())
    if overlap.any():
        raise _fail("sessions", "sessions overlap or are out of order", s[overlap])


def _validate_contracts(
    contracts: pd.DataFrame, roots: pd.DataFrame, sessions: pd.DataFrame
) -> None:
    c = contracts
    if not c["root"].isin(roots.index).all():
        raise _fail("contracts", "unknown root", c[~c["root"].isin(roots.index)])
    year, mm = c["month"] // 100, c["month"] % 100
    bad = (year < 1900) | (year > 2200) | (mm < 1) | (mm > 12)
    if bad.any():
        raise _fail("contracts", "month must be YYYYMM", c[bad])
    if (c["first_trade"] > c["last_trade"]).any():
        raise _fail(
            "contracts", "first_trade is after last_trade", c[c["first_trade"] > c["last_trade"]]
        )
    # A contract listed before the snapshot's first session, or expiring after its last,
    # is normal: its dates come from the contract terms. Inside the covered range they
    # must be sessions, and the contract's life must overlap the range.
    known = pd.MultiIndex.from_frame(sessions[["calendar", "date"]])
    cal = roots.loc[c["root"], "calendar"].to_numpy()
    span = sessions.groupby("calendar")["date"].agg(["min", "max"])
    lo = span["min"].reindex(cal).to_numpy()
    hi = span["max"].reindex(cal).to_numpy()
    disjoint = (c["last_trade"].to_numpy() < lo) | (c["first_trade"].to_numpy() > hi)
    if disjoint.any():
        raise _fail("contracts", "trading life does not overlap the sessions", c[disjoint])
    for col in ("first_trade", "last_trade"):
        d = c[col].to_numpy()
        keys = pd.MultiIndex.from_arrays([cal, d])
        missing = ~keys.isin(known) & (d >= lo) & (d <= hi)
        if missing.any():
            raise _fail("contracts", f"{col} is not a session of the root's calendar", c[missing])


def _validate_bars(
    bars: pd.DataFrame, contracts: pd.DataFrame, roots: pd.DataFrame, sessions: pd.DataFrame
) -> None:
    b = bars
    keys = pd.MultiIndex.from_frame(b[["root", "month"]])
    known = pd.MultiIndex.from_frame(contracts[["root", "month"]])
    if not keys.isin(known).all():
        raise _fail("bars", "unknown contract", b[~keys.isin(known)])
    lo_ok = (b["low"] <= b["open"]) & (b["low"] <= b["close"])
    hi_ok = (b["high"] >= b["open"]) & (b["high"] >= b["close"])
    if not (lo_ok & hi_ok).all():
        raise _fail("bars", "low must be <= open, close <= high", b[~(lo_ok & hi_ok)])
    if (b["volume"] < 0).any():
        raise _fail("bars", "volume must not be negative", b[b["volume"] < 0])

    # Each bar must fall inside a session of its root's calendar, [open, close), and that
    # session must lie within the contract's trading life.
    life = contracts.set_index(["root", "month"])
    first = life["first_trade"].reindex(keys).to_numpy()
    last = life["last_trade"].reindex(keys).to_numpy()
    session_date = np.full(len(b), np.datetime64("NaT", "ns"))
    cal = roots.loc[b["root"], "calendar"].to_numpy()
    times = _ns(b["time"])
    for name, s in sessions.groupby("calendar"):
        rows = np.flatnonzero(cal == name)
        session_date[rows] = session_dates(times[rows], s)
    outside = np.isnat(session_date)
    if outside.any():
        raise _fail("bars", "bar outside the root's sessions", b[outside])
    off_life = (session_date < first) | (session_date > last)
    if off_life.any():
        raise _fail("bars", "bar outside the contract's trading life", b[off_life])


def session_dates(times_ns: np.ndarray, calendar_sessions: pd.DataFrame) -> np.ndarray:
    """The session label of each time (int64 UTC nanoseconds), NaT where a time lies
    outside every session. A session holds times in ``[open, close)``.
    ``calendar_sessions`` is one calendar's rows of the sessions table."""
    s = calendar_sessions.sort_values("open")
    opens, closes = _ns(s["open"]), _ns(s["close"])
    i = np.searchsorted(opens, times_ns, side="right") - 1
    inside = (i >= 0) & (times_ns < closes[np.maximum(i, 0)])
    out = np.full(len(times_ns), np.datetime64("NaT", "ns"))
    out[inside] = s["date"].to_numpy()[i[inside]]
    return out


def _last_date(tables: FuturesTables) -> date:
    """The latest session or index date: neither may pass the snapshot's as-of date, so
    a snapshot cut before a holdout holds no index value from inside it either."""
    last = tables.sessions["date"].max()
    if tables.indices is not None and len(tables.indices):
        last = max(last, tables.indices["date"].max())
    return pd.Timestamp(last).date()


def _file_name(table: str) -> str:
    return f"{table}.parquet"


def write_futures_snapshot(
    directory: Path, tables: FuturesTables, *, as_of: date, source: dict[str, JSONValue]
) -> str:
    """Validate and write a snapshot to a new, empty directory. Returns the snapshot_id."""
    validate(tables)
    last = _last_date(tables)
    if last > as_of:
        raise SnapshotError(f"sessions or indices run past as_of ({last} > {as_of})")
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise SnapshotError(f"{directory} is not empty; snapshots are never overwritten")
    files: dict[str, JSONValue] = {}
    for name, df in tables.items():
        path = directory / _file_name(name)
        df.sort_values(KEYS[name]).reset_index(drop=True).to_parquet(
            path, index=False, compression="zstd"
        )
        files[path.name] = sha256_hex(path.read_bytes())
    manifest: dict[str, JSONValue] = {
        "format": FORMAT_VERSION,
        "kind": KIND,
        "as_of": as_of.isoformat(),
        "source": source,
        "files": files,
    }
    (directory / "manifest.json").write_bytes(canonical_json(manifest))
    return sha256_hex(canonical_json(manifest))


def read_futures_snapshot(directory: Path) -> FuturesSnapshot:
    """Read a snapshot, check every file's hash and every rule, and return it.

    Refuses a snapshot in the holdout store (decision 0045): only gate 09 reads those."""
    refuse_holdout_store(directory)
    return _read_futures_snapshot(directory)


def _read_futures_snapshot(directory: Path) -> FuturesSnapshot:
    """The reader without the store check. Only gate 09's runner may call it."""
    raw = (directory / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != FORMAT_VERSION
        or manifest.get("kind") != KIND
    ):
        raise SnapshotError(f"not a futures snapshot of format {FORMAT_VERSION}: {directory}")
    if canonical_json(manifest) != raw:
        raise SnapshotError("manifest.json is not in canonical form")
    files = manifest["files"]
    if not isinstance(files, dict):
        raise SnapshotError("manifest files must be a mapping")
    names = [n for n in SCHEMA if n not in OPTIONAL or _file_name(n) in files]
    expected = {_file_name(name) for name in names}
    if set(files) != expected:
        raise SnapshotError(f"manifest must list exactly {sorted(expected)}")
    present = {p.name for p in directory.iterdir()} - {"manifest.json"}
    if present != expected:
        raise SnapshotError(f"unexpected files in snapshot: {sorted(present ^ expected)}")
    frames: dict[str, pd.DataFrame] = {}
    for name in names:
        path = directory / _file_name(name)
        if sha256_hex(path.read_bytes()) != files[path.name]:
            raise SnapshotError(f"{path.name}: hash does not match the manifest")
        frames[name] = pd.read_parquet(path)
    tables = FuturesTables(**frames)
    validate(tables)
    if _last_date(tables) > date.fromisoformat(manifest["as_of"]):
        raise SnapshotError("sessions or indices run past as_of")
    return FuturesSnapshot(sha256_hex(raw), manifest, tables)
