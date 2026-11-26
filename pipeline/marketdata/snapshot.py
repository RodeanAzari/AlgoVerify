"""Data snapshots: a frozen, self-checking set of daily US equity data.

A run pins one snapshot (docs/02-architecture.md). The format is the same for synthetic
and vendor data (decisions 0004 and 0006). A snapshot is a directory:

    manifest.json        format version, as-of date, source, SHA-256 of every table file
    sessions.parquet     exchange sessions covered, from an exchange calendar
    securities.parquet   every security ever listed in the window, delisted ones included
    prices.parquet       as-traded daily OHLCV; prices in ten-thousandths of a dollar
    splits.parquet       split ex-dates and ratios (ratio_to new shares for ratio_from old)
    dividends.parquet    cash dividend ex-dates and amounts per share
    membership.parquet   point-in-time index membership, [from_date, to_date)

``snapshot_id`` is the SHA-256 of the canonical manifest, so it covers every byte of
every table. Dates are exchange session labels (tz-naive midnight), not instants.
Prices are integers so that nothing is lost to floating point. Adjusted prices are never
stored: they change whenever a new action appears, so they are derived on demand.

Nothing is filled or dropped. A table that breaks a rule is refused with the rule named.
A security must have exactly one price on every session from ``listed_on`` up to ``delisted_on``
(exclusive), so a gap is an error, not something to fill.
"""

import json
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path

import pandas as pd

from pipeline.ledger.canonical import JSONValue, canonical_json, sha256_hex

FORMAT_VERSION = 1

# Column name -> kind. "date?" may be NaT; nothing else may be missing.
SCHEMA: dict[str, dict[str, str]] = {
    "sessions": {"date": "date"},
    "securities": {
        "security_id": "str",
        "symbol": "str",
        "listed_on": "date",
        "delisted_on": "date?",
    },
    "prices": {
        "security_id": "str",
        "date": "date",
        "open_e4": "int",
        "high_e4": "int",
        "low_e4": "int",
        "close_e4": "int",
        "volume": "int",
    },
    "splits": {"security_id": "str", "ex_date": "date", "ratio_to": "int", "ratio_from": "int"},
    "dividends": {"security_id": "str", "ex_date": "date", "amount_e4": "int"},
    "membership": {
        "index_id": "str",
        "security_id": "str",
        "from_date": "date",
        "to_date": "date?",
    },
}
# Sort order on write, which is also each table's unique key.
KEYS: dict[str, list[str]] = {
    "sessions": ["date"],
    "securities": ["security_id"],
    "prices": ["security_id", "date"],
    "splits": ["security_id", "ex_date"],
    "dividends": ["security_id", "ex_date"],
    "membership": ["index_id", "security_id", "from_date"],
}


class SnapshotError(ValueError):
    """The data breaks a rule of the snapshot format."""


@dataclass(frozen=True)
class SnapshotTables:
    sessions: pd.DataFrame
    securities: pd.DataFrame
    prices: pd.DataFrame
    splits: pd.DataFrame
    dividends: pd.DataFrame
    membership: pd.DataFrame

    def items(self) -> list[tuple[str, pd.DataFrame]]:
        return [(f.name, getattr(self, f.name)) for f in fields(self)]


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str
    manifest: dict[str, JSONValue]
    tables: SnapshotTables


def empty_table(name: str) -> pd.DataFrame:
    """A table with the right columns and types and no rows."""
    kinds = {"str": "str", "int": "int64", "date": "datetime64[ns]", "date?": "datetime64[ns]"}
    return pd.DataFrame({c: pd.Series(dtype=kinds[k]) for c, k in SCHEMA[name].items()})


def _fail(table: str, rule: str, rows: pd.DataFrame | None = None) -> SnapshotError:
    # Only keys and dates go into the message: never prices (vendor data, CLAUDE.md rule 14).
    sample = ""
    if rows is not None and len(rows):
        cols = [c for c in KEYS[table] if c in rows.columns]
        sample = f"; first: {rows[cols].iloc[0].to_dict()} ({len(rows)} rows)"
    return SnapshotError(f"{table}: {rule}{sample}")


def _check_columns(name: str, df: pd.DataFrame) -> None:
    expected = SCHEMA[name]
    if list(df.columns) != list(expected):
        raise _fail(name, f"columns must be {list(expected)}, got {list(df.columns)}")
    for col, kind in expected.items():
        s = df[col]
        if kind == "str":
            if not pd.api.types.is_string_dtype(s) or s.isna().any() or (s == "").any():
                raise _fail(name, f"{col} must be non-empty strings")
        elif kind == "int":
            if s.dtype != "int64":
                raise _fail(name, f"{col} must be int64, got {s.dtype}")
        else:
            if s.dtype != "datetime64[ns]":
                raise _fail(name, f"{col} must be tz-naive datetime64[ns], got {s.dtype}")
            if kind == "date" and s.isna().any():
                raise _fail(name, f"{col} is missing", df[s.isna()])
            present = s.dropna()
            if (present != present.dt.normalize()).any():
                raise _fail(name, f"{col} must be dates at midnight")


def _duplicates(name: str, df: pd.DataFrame) -> None:
    dup = df.duplicated(KEYS[name], keep=False)
    if dup.any():
        raise _fail(name, f"duplicate {KEYS[name]}", df[dup])


def _not_session(name: str, col: str, df: pd.DataFrame, sessions: pd.Series) -> None:
    present = df[df[col].notna()]
    bad = ~present[col].isin(sessions)
    if bad.any():
        raise _fail(name, f"{col} is not an exchange session", present[bad])


def validate(tables: SnapshotTables) -> None:
    """Raise SnapshotError on the first broken rule. Returns None if the data is valid."""
    for name, df in tables.items():
        _check_columns(name, df)
        _duplicates(name, df)

    sessions = tables.sessions["date"]
    if sessions.empty:
        raise _fail("sessions", "no sessions")
    if not sessions.is_monotonic_increasing:
        raise _fail("sessions", "dates must increase")
    session_pos = pd.Series(range(len(sessions)), index=sessions.to_numpy())

    sec = tables.securities
    _not_session("securities", "listed_on", sec, sessions)
    _not_session("securities", "delisted_on", sec, sessions)
    bad = sec["delisted_on"].notna() & (sec["delisted_on"] <= sec["listed_on"])
    if bad.any():
        raise _fail("securities", "delisted_on must be after listed_on", sec[bad])
    window = sec.set_index("security_id")[["listed_on", "delisted_on"]]

    _validate_prices(tables.prices, window, sessions, session_pos)
    prior_close = _prior_close(tables.prices, session_pos)
    for name in ("splits", "dividends"):
        _validate_action(name, getattr(tables, name), window, sessions)
    _validate_ratios(tables.splits)
    _validate_dividends(tables.dividends, prior_close)
    _validate_membership(tables.membership, window, sessions)


def _unknown_security(name: str, df: pd.DataFrame, window: pd.DataFrame) -> None:
    bad = ~df["security_id"].isin(window.index)
    if bad.any():
        raise _fail(name, "unknown security_id", df[bad])


def _validate_prices(
    prices: pd.DataFrame, window: pd.DataFrame, sessions: pd.Series, session_pos: pd.Series
) -> None:
    _unknown_security("prices", prices, window)
    _not_session("prices", "date", prices, sessions)
    w = window.loc[prices["security_id"]].reset_index(drop=True)
    outside = (prices["date"].to_numpy() < w["listed_on"].to_numpy()) | (
        w["delisted_on"].notna() & (prices["date"].to_numpy() >= w["delisted_on"].to_numpy())
    ).to_numpy()
    if outside.any():
        raise _fail("prices", "price outside the listing window", prices[outside])

    # Exactly one price per session in the window. Rows outside it were refused above, so
    # a count below the session count is a gap; a count above it is a defect too.
    first = session_pos.loc[window["listed_on"].to_numpy()].to_numpy()
    end = window["delisted_on"].map(lambda d: session_pos[d] if pd.notna(d) else len(sessions))
    expected = pd.Series(end.to_numpy() - first, index=window.index)
    actual = prices.groupby("security_id").size().reindex(window.index, fill_value=0)
    wrong = actual != expected
    if wrong.any():
        bad_ids = pd.DataFrame({"security_id": window.index[wrong.to_numpy()]})
        raise _fail("prices", "missing sessions inside the listing window", bad_ids)

    p = prices
    if (p[["open_e4", "high_e4", "low_e4", "close_e4"]] < 1).any(axis=None):
        raise _fail("prices", "prices must be at least 1 (0.0001 dollars)")
    lo_ok = (p["low_e4"] <= p["open_e4"]) & (p["low_e4"] <= p["close_e4"])
    hi_ok = (p["high_e4"] >= p["open_e4"]) & (p["high_e4"] >= p["close_e4"])
    if not (lo_ok & hi_ok).all():
        raise _fail("prices", "low must be <= open, close <= high", p[~(lo_ok & hi_ok)])
    if (p["volume"] < 0).any():
        raise _fail("prices", "volume must not be negative", p[p["volume"] < 0])


def _prior_close(prices: pd.DataFrame, session_pos: pd.Series) -> pd.Series:
    """Close on the previous session, indexed by (security_id, date)."""
    p = prices.sort_values(["security_id", "date"])
    prev = p.groupby("security_id")["close_e4"].shift(1)
    return pd.Series(prev.to_numpy(), index=pd.MultiIndex.from_frame(p[["security_id", "date"]]))


def _validate_action(
    name: str, df: pd.DataFrame, window: pd.DataFrame, sessions: pd.Series
) -> None:
    _unknown_security(name, df, window)
    _not_session(name, "ex_date", df, sessions)
    w = window.loc[df["security_id"]].reset_index(drop=True)
    # Strictly after listing: an adjustment needs the previous session's close.
    inside = (df["ex_date"].to_numpy() > w["listed_on"].to_numpy()) & ~(
        w["delisted_on"].notna() & (df["ex_date"].to_numpy() >= w["delisted_on"].to_numpy())
    ).to_numpy()
    if not inside.all():
        raise _fail(
            name, "ex_date must be after the first session and before delisting", df[~inside]
        )


def _validate_ratios(splits: pd.DataFrame) -> None:
    bad = (splits["ratio_to"] < 1) | (splits["ratio_from"] < 1)
    bad |= splits["ratio_to"] == splits["ratio_from"]
    if bad.any():
        raise _fail("splits", "ratios must be positive and differ", splits[bad])


def _validate_dividends(dividends: pd.DataFrame, prior_close: pd.Series) -> None:
    if (dividends["amount_e4"] < 1).any():
        raise _fail("dividends", "amount must be positive", dividends[dividends["amount_e4"] < 1])
    keys = pd.MultiIndex.from_frame(dividends[["security_id", "ex_date"]])
    prev = prior_close.reindex(keys).to_numpy()
    bad = dividends["amount_e4"].to_numpy() >= prev
    if bad.any():
        raise _fail("dividends", "amount must be below the previous close", dividends[bad])


def _validate_membership(m: pd.DataFrame, window: pd.DataFrame, sessions: pd.Series) -> None:
    _unknown_security("membership", m, window)
    _not_session("membership", "from_date", m, sessions)
    _not_session("membership", "to_date", m, sessions)
    if (m["to_date"].notna() & (m["to_date"] <= m["from_date"])).any():
        raise _fail("membership", "to_date must be after from_date")
    w = window.loc[m["security_id"]].reset_index(drop=True)
    before = m["from_date"].to_numpy() < w["listed_on"].to_numpy()
    delisted = w["delisted_on"].notna().to_numpy()
    after = delisted & (
        m["to_date"].isna().to_numpy() | (m["to_date"].to_numpy() > w["delisted_on"].to_numpy())
    )
    if (before | after).any():
        raise _fail("membership", "member outside the listing window", m[before | after])

    s = m.sort_values(KEYS["membership"])
    same = (s["index_id"] == s["index_id"].shift()) & (s["security_id"] == s["security_id"].shift())
    prev_to = s["to_date"].shift()
    overlap = same & (prev_to.isna() | (s["from_date"] < prev_to))
    if overlap.any():
        raise _fail("membership", "overlapping membership", s[overlap])


def _file_name(table: str) -> str:
    return f"{table}.parquet"


def write_snapshot(
    directory: Path, tables: SnapshotTables, *, as_of: date, source: dict[str, JSONValue]
) -> str:
    """Validate and write a snapshot to a new, empty directory. Returns the snapshot_id."""
    validate(tables)
    last = tables.sessions["date"].iloc[-1].date()
    if last > as_of:
        raise SnapshotError(f"sessions run past as_of ({last} > {as_of})")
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
        "as_of": as_of.isoformat(),
        "source": source,
        "files": files,
    }
    (directory / "manifest.json").write_bytes(canonical_json(manifest))
    return sha256_hex(canonical_json(manifest))


def read_snapshot(directory: Path) -> Snapshot:
    """Read a snapshot, check every file's hash and every rule, and return it."""
    raw = (directory / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_VERSION:
        raise SnapshotError(f"unsupported snapshot format in {directory}")
    if canonical_json(manifest) != raw:
        raise SnapshotError("manifest.json is not in canonical form")
    files = manifest["files"]
    expected = {_file_name(name) for name in SCHEMA}
    if not isinstance(files, dict) or set(files) != expected:
        raise SnapshotError(f"manifest must list exactly {sorted(expected)}")
    present = {p.name for p in directory.iterdir()} - {"manifest.json"}
    if present != expected:
        raise SnapshotError(f"unexpected files in snapshot: {sorted(present - expected)}")

    frames: dict[str, pd.DataFrame] = {}
    for name in SCHEMA:
        path = directory / _file_name(name)
        if sha256_hex(path.read_bytes()) != files[path.name]:
            raise SnapshotError(f"{path.name}: hash does not match the manifest")
        frames[name] = pd.read_parquet(path)
    tables = SnapshotTables(**frames)
    validate(tables)
    if tables.sessions["date"].iloc[-1].date() > date.fromisoformat(manifest["as_of"]):
        raise SnapshotError("sessions run past as_of")
    return Snapshot(sha256_hex(raw), manifest, tables)
