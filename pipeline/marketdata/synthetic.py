"""Synthetic daily US equity data with known properties (decision 0004).

The data carries what makes real backtests go wrong: late listings, bankruptcies,
takeovers, splits, reverse splits, cash dividends and point-in-time index membership.
Because it is generated, the truth is known: ``SyntheticData.true_log_returns`` is each
security's return net of corporate actions, which adjusted prices must reproduce, and
``shares`` lets a test recompute index membership.

Price model, per security and session ``k`` after listing:

    pre_k   = (close_{k-1} - dividend_k) * ratio_from_k / ratio_to_k
    close_k = round(pre_k * exp(r_k))           in ten-thousandths, at least 1

so the backward-adjusted close moves by exactly ``exp(r_k)`` up to rounding.
``r_k`` is Gaussian with a per-security drift and volatility. Bankrupt securities drift
to a few cents over their last 120 sessions; acquired ones jump 30% and then sit still
for 20 sessions before delisting.

All randomness comes from the ``numpy.random.Generator`` passed in. The same seed and
the same numpy version give the same data.
"""

import math
from dataclasses import asdict, dataclass
from datetime import date
from importlib.metadata import version
from pathlib import Path

import exchange_calendars
import numpy as np
import pandas as pd

from pipeline.ledger.canonical import JSONValue
from pipeline.marketdata.snapshot import SnapshotTables, write_snapshot

GENERATOR_VERSION = 1
CALENDAR = "XNYS"
INDEX_ID = "SYN"
MIN_LIFE = 252  # sessions a security trades at least
BANKRUPT_DECLINE = 120  # sessions of decline before a bankruptcy delisting
ACQUIRED_HOLD = 20  # sessions between a takeover jump and delisting
DIVIDEND_EVERY = 63  # sessions between ex-dates, about a quarter
SPLIT_GAP = 252  # sessions between splits of one security


@dataclass(frozen=True)
class SyntheticParams:
    n_securities: int = 200
    index_size: int = 50
    late_listing_share: float = 0.3
    bankruptcy_share: float = 0.08
    acquisition_share: float = 0.10
    dividend_payer_share: float = 0.5

    def __post_init__(self) -> None:
        if self.n_securities < 1 or not 1 <= self.index_size <= self.n_securities:
            raise ValueError("need 1 <= index_size <= n_securities")
        shares = (self.late_listing_share, self.bankruptcy_share, self.acquisition_share)
        if not all(0 <= s <= 1 for s in (*shares, self.dividend_payer_share)):
            raise ValueError("shares must be between 0 and 1")
        if self.bankruptcy_share + self.acquisition_share > 1:
            raise ValueError("bankruptcy_share + acquisition_share must not exceed 1")

    def as_json(self) -> dict[str, JSONValue]:
        # Canonical JSON refuses floats (decision 0001): record them as their repr.
        return {k: v if isinstance(v, int) else repr(v) for k, v in asdict(self).items()}


@dataclass(frozen=True)
class SyntheticData:
    tables: SnapshotTables
    true_log_returns: pd.DataFrame  # security_id, date, log_return; from the 2nd session
    shares: pd.DataFrame  # security_id, date, shares outstanding at that session's close


def xnys_sessions(start: date, end: date) -> pd.DatetimeIndex:
    """NYSE sessions from ``start`` to ``end`` inclusive, from exchange_calendars."""
    cal = exchange_calendars.get_calendar(CALENDAR, start=start.isoformat(), end=end.isoformat())
    return pd.DatetimeIndex(cal.sessions_in_range(start.isoformat(), end.isoformat()))


@dataclass
class _Security:
    security_id: str
    start: int  # session index of listing
    end: int  # session index of delisting (exclusive); len(sessions) if still listed


def generate(
    rng: np.random.Generator, sessions: pd.DatetimeIndex, params: SyntheticParams
) -> SyntheticData:
    n = len(sessions)
    if n < 2 * MIN_LIFE:
        raise ValueError(f"need at least {2 * MIN_LIFE} sessions, got {n}")

    securities: list[_Security] = []
    columns: dict[str, list[np.ndarray]] = {
        k: [] for k in ("sid", "k", "open", "high", "low", "close", "volume", "r", "shares")
    }
    splits: list[tuple[str, int, int, int]] = []
    dividends: list[tuple[str, int, int]] = []

    for i in range(params.n_securities):
        sid = f"SYN{i + 1:04d}"
        start = (
            int(rng.integers(1, n - MIN_LIFE)) if rng.random() < params.late_listing_share else 0
        )
        draw = rng.random()
        fate = (
            "bankrupt"
            if draw < params.bankruptcy_share
            else "acquired"
            if draw < params.bankruptcy_share + params.acquisition_share
            else "survives"
        )
        end = n
        if fate != "survives" and n - start > 2 * MIN_LIFE:
            end = int(rng.integers(start + MIN_LIFE + BANKRUPT_DECLINE, n))
        else:
            fate = "survives"
        securities.append(_Security(sid, start, end))
        days = end - start

        mu = rng.normal(0.07, 0.05) / 252
        sigma = rng.uniform(0.15, 0.6) / math.sqrt(252)
        r = mu - 0.5 * sigma**2 + sigma * rng.standard_normal(days)
        if fate == "bankrupt":
            r[-BANKRUPT_DECLINE:] -= 4.0 / BANKRUPT_DECLINE  # about -98% in all
        elif fate == "acquired":
            jump = days - ACQUIRED_HOLD
            r[jump] += math.log(1.3)
            r[jump + 1 :] = rng.normal(0.0, 0.002, days - jump - 1)
        gap = rng.normal(0.0, 0.3 * sigma, days)
        wick = np.abs(rng.normal(0.0, 0.5 * sigma, (days, 2)))
        volume = np.exp(rng.normal(math.log(1e6), 0.5, days)).astype(np.int64)
        payer = rng.random() < params.dividend_payer_share
        quarterly_yield = rng.uniform(0.01, 0.04) / 4
        first_dividend = int(rng.integers(20, 20 + DIVIDEND_EVERY))
        close = max(1, round(math.exp(rng.normal(math.log(30.0), 0.6)) * 10_000))
        shares = int(math.exp(rng.normal(math.log(1e8), 1.0)))

        o = np.empty(days, np.int64)
        c = np.empty(days, np.int64)
        sh = np.empty(days, np.int64)
        last_split = -SPLIT_GAP
        o[0], c[0], sh[0] = close, close, shares
        for k in range(1, days):
            prev = int(c[k - 1])
            dividend, ratio_to, ratio_from = 0, 1, 1
            if payer and k >= first_dividend and (k - first_dividend) % DIVIDEND_EVERY == 0:
                dividend = round(quarterly_yield * prev / 100) * 100  # whole cents
                if not 0 < dividend < prev:
                    dividend = 0
            if dividend == 0 and k - last_split >= SPLIT_GAP:
                if prev > 3_000_000:
                    ratio_to = 3
                elif prev > 1_500_000:
                    ratio_to = 2
                elif prev < 10_000:
                    ratio_from = 10
            if ratio_to != ratio_from:
                splits.append((sid, start + k, ratio_to, ratio_from))
                shares = shares * ratio_to // ratio_from
                last_split = k
            if dividend:
                dividends.append((sid, start + k, dividend))
            pre = (prev - dividend) * ratio_from / ratio_to
            c[k] = max(1, round(pre * math.exp(r[k])))
            o[k] = max(1, round(pre * math.exp(gap[k])))
            sh[k] = shares
        high = np.rint(np.maximum(o, c) * np.exp(wick[:, 0])).astype(np.int64)
        low = np.maximum(1, np.rint(np.minimum(o, c) * np.exp(-wick[:, 1]))).astype(np.int64)

        columns["sid"].append(np.full(days, sid, dtype=object))
        columns["k"].append(np.arange(start, end))
        for key, arr in (("open", o), ("high", high), ("low", low), ("close", c)):
            columns[key].append(arr)
        columns["volume"].append(volume)
        columns["r"].append(r)
        columns["shares"].append(sh)

    cat = {key: np.concatenate(parts) for key, parts in columns.items()}
    dates = sessions[cat["k"]]
    sid_col = pd.array(cat["sid"], dtype="str")
    prices = pd.DataFrame(
        {
            "security_id": sid_col,
            "date": dates,
            "open_e4": cat["open"],
            "high_e4": cat["high"],
            "low_e4": cat["low"],
            "close_e4": cat["close"],
            "volume": cat["volume"],
        }
    )
    first_day = np.concatenate([[True], cat["sid"][1:] != cat["sid"][:-1]])
    true_returns = pd.DataFrame({"security_id": sid_col, "date": dates, "log_return": cat["r"]})[
        ~first_day
    ].reset_index(drop=True)
    shares_df = pd.DataFrame({"security_id": sid_col, "date": dates, "shares": cat["shares"]})

    tables = SnapshotTables(
        sessions=pd.DataFrame({"date": sessions}),
        securities=pd.DataFrame(
            {
                "security_id": pd.array([s.security_id for s in securities], dtype="str"),
                "symbol": pd.array([f"S{s.security_id[3:]}" for s in securities], dtype="str"),
                "listed_on": sessions[[s.start for s in securities]],
                "delisted_on": pd.DatetimeIndex(
                    [sessions[s.end] if s.end < n else pd.NaT for s in securities]
                ).as_unit("ns"),
            }
        ),
        prices=prices,
        splits=_frame(
            ["security_id", "ex_date", "ratio_to", "ratio_from"],
            [(s, sessions[k], t, f) for s, k, t, f in splits],
        ),
        dividends=_frame(
            ["security_id", "ex_date", "amount_e4"], [(s, sessions[k], a) for s, k, a in dividends]
        ),
        membership=_membership(sessions, securities, prices, shares_df, params.index_size),
    )
    return SyntheticData(tables, true_returns, shares_df)


def _frame(columns: list[str], rows: list[tuple[object, ...]]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=columns)
    df["security_id"] = df["security_id"].astype("str")
    for col in columns[1:]:
        df[col] = df[col].astype("datetime64[ns]" if col == "ex_date" else "int64")
    return df


def rebalance_positions(sessions: pd.DatetimeIndex) -> list[int]:
    """Session 1, then the first session of every later month."""
    month = sessions.year * 12 + sessions.month
    return [1] + [k for k in range(2, len(sessions)) if month[k] != month[k - 1]]


def _membership(
    sessions: pd.DatetimeIndex,
    securities: list[_Security],
    prices: pd.DataFrame,
    shares: pd.DataFrame,
    size: int,
) -> pd.DataFrame:
    """Top ``size`` by market cap at each rebalance, ranked on the previous session's close.

    Point in time: a rebalance on session ``k`` uses only data up to session ``k - 1``.
    A member that delists leaves on its delisting date and is replaced at the next
    rebalance.
    """
    n = len(sessions)
    ids = [s.security_id for s in securities]
    cap = (
        prices.assign(cap=prices["close_e4"].astype(float) * shares["shares"].astype(float))
        .pivot(index="date", columns="security_id", values="cap")
        .reindex(index=sessions, columns=ids)
        .to_numpy()
    )
    end = {s.security_id: s.end for s in securities}
    open_from: dict[str, int] = {}
    rows: list[tuple[str, int, int | None]] = []

    for k in rebalance_positions(sessions):
        for sid in [s for s in open_from if end[s] <= k]:
            rows.append((sid, open_from.pop(sid), end[sid]))
        # Candidates trade on k - 1 (to rank) and on k (to join).
        ranked = cap[k - 1]
        tradable = ~np.isnan(ranked) & ~np.isnan(cap[k])
        order = [j for j in np.argsort(-np.where(tradable, ranked, -np.inf), kind="stable")]
        members = {ids[j] for j in order[:size] if tradable[j]}
        for sid in [s for s in open_from if s not in members]:
            rows.append((sid, open_from.pop(sid), k))
        for sid in members - open_from.keys():
            open_from[sid] = k
    for sid, k in open_from.items():
        rows.append((sid, k, end[sid] if end[sid] < n else None))

    df = pd.DataFrame(
        {
            "index_id": pd.array([INDEX_ID] * len(rows), dtype="str"),
            "security_id": pd.array([r[0] for r in rows], dtype="str"),
            "from_date": sessions[[r[1] for r in rows]],
            "to_date": pd.DatetimeIndex(
                [sessions[r[2]] if r[2] is not None else pd.NaT for r in rows]
            ).as_unit("ns"),
        }
    )
    return df.sort_values(["index_id", "security_id", "from_date"]).reset_index(drop=True)


def build_snapshot(
    directory: Path, *, seed: int, start: date, end: date, params: SyntheticParams
) -> str:
    """Generate synthetic data from ``seed`` and write it as a snapshot. Returns its id."""
    sessions = xnys_sessions(start, end)
    data = generate(np.random.default_rng(seed), sessions, params)
    source: dict[str, JSONValue] = {
        "kind": "synthetic",
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "params": params.as_json(),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "calendar": CALENDAR,
        "exchange_calendars": version("exchange-calendars"),
        "numpy": version("numpy"),
    }
    return write_snapshot(directory, data.tables, as_of=end, source=source)
