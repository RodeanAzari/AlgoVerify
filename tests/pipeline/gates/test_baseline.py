"""Gate 02: the strategy against random entries with the same holding periods (0019).

Why it matters: this gate asks whether the timing of the strategy's trades beats chance.
Both sides must be priced by the same rules, so the repricer must reproduce what LEAN
books, with splits, dividends and delistings, checked here against hand arithmetic and
against engine/reference.py, which matches LEAN exactly. The p-value must follow the
owner's formula, p = (k+1)/(n+1) with ties against the strategy (decision 0010). Draws
must stay inside the backtest window and the security's life. A strategy with no edge
must pass only about 5% of the time, and one that sees the future must fail to look
random. Anything the gate cannot price honestly must raise, so the runner reports an
error, never a pass (rule 5).
"""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from engine.reference import simulate_sma_crossover
from engine.runner import Fill, RunOutput
from pipeline.gates.baseline import (
    CLOSE,
    OPEN,
    gate_02,
    measure_random_entries,
    trade_net_pnl,
    trades_from_fills,
)
from pipeline.gates.runner import Mode, Outcome, run_gates
from pipeline.gates.thresholds import load_thresholds
from pipeline.marketdata.snapshot import SnapshotTables, empty_table, read_snapshot
from pipeline.marketdata.synthetic import SyntheticParams, build_snapshot

NY = ZoneInfo("America/New_York")
BPS0 = Decimal(0)


def _at(day: date, hour: int = 16) -> int:
    return int(datetime(day.year, day.month, day.day, hour, tzinfo=NY).timestamp())


def _fill(order_id: int, day: date, quantity: int, price: str, hour: int = 16) -> Fill:
    # LEAN stamps a fill at the open with 16:00 New York; the time is not used.
    utc = datetime.fromtimestamp(_at(day, hour)).astimezone(ZoneInfo("UTC"))
    return Fill(order_id, "X", utc.strftime("%Y-%m-%dT%H:%M:%SZ"), Decimal(quantity),
                Decimal(price))  # fmt: skip


def _window(first: date, last: date) -> list[tuple[int, Decimal]]:
    return [(_at(first), Decimal(1)), (_at(last), Decimal(1))]


def _tables(
    rows: dict[str, list[tuple[date, str, str]]],
    *,
    splits: Sequence[tuple[str, date, int, int]] = (),
    dividends: Sequence[tuple[str, date, str]] = (),
    delisted: dict[str, date] | None = None,
    symbols: dict[str, str] | None = None,
) -> SnapshotTables:
    """Hand-made tables: per security, (session, open, close) in dollars."""

    def e4(dollars: str) -> int:
        return int(Decimal(dollars) * 10_000)

    prices = pd.DataFrame(
        [(sid, pd.Timestamp(d), e4(o), max(e4(o), e4(c)), min(e4(o), e4(c)), e4(c), 1000)
         for sid, r in rows.items() for d, o, c in r],
        columns=list(empty_table("prices").columns),
    )  # fmt: skip
    securities = pd.DataFrame({
        "security_id": list(rows),
        "symbol": [(symbols or {}).get(s, "X") for s in rows],
        "listed_on": [pd.Timestamp(r[0][0]) for r in rows.values()],
        "delisted_on": pd.Series(
            [pd.Timestamp((delisted or {})[s]) if s in (delisted or {}) else pd.NaT for s in rows],
            dtype="datetime64[ns]",
        ),
    })  # fmt: skip
    return SnapshotTables(
        sessions=empty_table("sessions"),
        securities=securities,
        prices=prices,
        splits=pd.DataFrame(
            [(s, pd.Timestamp(d), t, f) for s, d, t, f in splits],
            columns=list(empty_table("splits").columns),
        ),
        dividends=pd.DataFrame(
            [(s, pd.Timestamp(d), e4(a)) for s, d, a in dividends],
            columns=list(empty_table("dividends").columns),
        ),
        membership=empty_table("membership"),
    )


# --- Repricing, worked by hand ---------------------------------------------------------

D = {d: date(2020, 1, d) for d in (2, 3, 6, 7, 8, 9)}
# A 2-for-1 split with ex-date 7 Jan and a $0.50 dividend with ex-date 8 Jan.
HAND = _tables(
    {"A": [(D[2], "10", "10"), (D[3], "10", "10.5"), (D[6], "10.4", "10.2"),
           (D[7], "5.1", "5.0"), (D[8], "4.9", "5.2"), (D[9], "6.0", "6.1")]},
    splits=[("A", D[7], 2, 1)],
    dividends=[("A", D[8], "0.50")],
)  # fmt: skip


def _pnls(fills: list[Fill], bps: Decimal = BPS0, last: date = D[9]) -> list[float]:
    trades, secs = trades_from_fills(fills, HAND, last)
    return [trade_net_pnl(secs[t.security_id], t, bps) for t in trades]


def test_long_through_a_split_and_a_dividend_by_hand() -> None:
    # 100 shares at $10 become 200; 200 x $0.50 dividend; sold at $6.
    # Gross 200*6 + 100 - 1000 = 300. Cost 10 bps on 1000 and on 1200 = 2.2.
    fills = [_fill(1, D[3], 100, "10"), _fill(2, D[9], -200, "6.0")]
    assert _pnls(fills) == pytest.approx([300.0])
    assert _pnls(fills, Decimal(10)) == pytest.approx([297.8])


def test_short_pays_the_dividend_by_hand() -> None:
    fills = [_fill(1, D[3], -100, "10"), _fill(2, D[9], 200, "6.0")]
    assert _pnls(fills, Decimal(10)) == pytest.approx([-302.2])


def test_dividend_belongs_to_whoever_held_at_the_previous_close() -> None:
    # Bought at the ex-date's open: no dividend. 100 x (5.2 - 4.9) = 30.
    assert _pnls([_fill(1, D[8], 100, "4.9"), _fill(2, D[8], -100, "5.2")]) == pytest.approx([30.0])
    # Held at the close before the ex-date, sold at its open: 100 x (4.9 - 5.0) + 50 = 40.
    assert _pnls([_fill(1, D[7], 100, "5.0"), _fill(2, D[8], -100, "4.9")]) == pytest.approx([40.0])


def test_a_fill_through_zero_closes_one_trade_and_opens_the_next() -> None:
    # Long 100 from $10 to $10.4 (+40); short 100 at $10.4 = 1040, becomes 200 after the
    # split, pays 200 x 0.5, bought back at $6: -(1200 + 100 - 1040) = -260.
    fills = [_fill(1, D[2], 100, "10"), _fill(2, D[6], -200, "10.4"), _fill(3, D[9], 200, "6.0")]
    trades, _ = trades_from_fills(fills, HAND, D[9])
    assert [(t.sign, t.shares, t.entry, t.exit) for t in trades] == [
        (1, Fraction(100), (0, OPEN), (2, OPEN)),
        (-1, Fraction(100), (2, OPEN), (5, OPEN)),
    ]
    assert _pnls(fills) == pytest.approx([40.0, -260.0])


def test_a_position_open_at_the_end_is_valued_at_the_last_close() -> None:
    # 100 at $10.4 = 1040; 200 x 6.1 + 100 - 1040 = 280.
    trades, _ = trades_from_fills([_fill(1, D[6], 100, "10.4")], HAND, D[9])
    assert [(t.exit, t.open_at_end) for t in trades] == [((5, CLOSE), True)]
    assert _pnls([_fill(1, D[6], 100, "10.4")]) == pytest.approx([280.0])


def test_a_delisting_sale_dated_the_next_day_is_at_the_last_close() -> None:
    tables = _tables({"Y": [(D[2], "10", "10"), (D[3], "10", "11")]}, delisted={"Y": D[6]})
    fills = [_fill(1, D[2], 100, "10"), _fill(2, D[6], -100, "11", hour=0)]
    trades, secs = trades_from_fills(fills, tables, D[6])
    assert [(t.entry, t.exit) for t in trades] == [((0, OPEN), (1, CLOSE))]
    assert trade_net_pnl(secs["Y"], trades[0], BPS0) == pytest.approx(100.0)


def test_a_reused_symbol_is_matched_by_date() -> None:
    tables = _tables(
        {"OLD": [(D[2], "10", "10")], "NEW": [(D[6], "20", "20"), (D[7], "20", "22")]},
        delisted={"OLD": D[3]},
    )
    trades, _ = trades_from_fills([_fill(1, D[6], 1, "20"), _fill(2, D[7], -1, "22")], tables,
                                  D[7])  # fmt: skip
    assert [t.security_id for t in trades] == ["NEW"]


@pytest.mark.parametrize(
    ("fills", "message"),
    [
        ([_fill(1, D[3], 100, "10.25")], "not at a session's open or close"),
        ([_fill(1, D[3], 100, "10"), _fill(2, D[6], 100, "10.4")], "not supported"),
        ([_fill(1, D[3], 100, "10"), _fill(2, D[6], -50, "10.4")], "not supported"),
        ([Fill(1, "Z", "2020-01-03T21:00:00Z", Decimal(1), Decimal(10))], "matches 0 securities"),
    ],
)
def test_fills_that_cannot_be_priced_honestly_raise(fills: list[Fill], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        trades_from_fills(fills, HAND, D[9])


# --- Against the reference simulator, which matches LEAN -------------------------------

START, END = date(2000, 1, 3), date(2009, 12, 31)
CASES = ["S0001", "S0005", "S0033", "S0040"]  # split, reverse split, dividends, delisting


@pytest.fixture(scope="module")
def market(tmp_path_factory: pytest.TempPathFactory) -> SnapshotTables:
    root = tmp_path_factory.mktemp("market") / "snap"
    params = SyntheticParams(
        n_securities=40, index_size=10, bankruptcy_share=0.2, acquisition_share=0.2
    )
    build_snapshot(root, seed=3, start=START, end=END, params=params)
    return read_snapshot(root).tables


@pytest.mark.parametrize("symbol", CASES)
def test_repriced_trades_add_up_to_the_reference_result(
    market: SnapshotTables, symbol: str
) -> None:
    ref = simulate_sma_crossover(market, symbol=symbol, start=START, end=END, cash=100_000,
                                 fast=50, slow=200, lot=10)  # fmt: skip
    last = ref.closes[-1][0]
    fills = []
    for i, f in enumerate(ref.fills):
        hour = 0 if f.day > last else 16  # LEAN's stamp for a delisting sale
        utc = datetime.fromtimestamp(_at(f.day, hour)).astimezone(ZoneInfo("UTC"))
        fills.append(Fill(i, symbol, utc.strftime("%Y-%m-%dT%H:%M:%SZ"), f.quantity, f.price))
    trades, secs = trades_from_fills(fills, market, last)
    total = sum(trade_net_pnl(secs[t.security_id], t, BPS0) for t in trades)
    assert len(trades) >= 2
    assert total == pytest.approx(float(ref.final_equity) - 100_000, rel=1e-12, abs=1e-6)


# --- The p-value -----------------------------------------------------------------------

SESSIONS = [d.date() for d in pd.bdate_range("2020-01-01", periods=40)]
LO, HI = 10, 29  # the backtest window: 20 sessions


def _ladder(jumps: dict[int, str]) -> SnapshotTables:
    """Flat $10 except, at the given sessions, a close above the open."""
    return _tables({"A": [(d, "10", jumps.get(i, "10")) for i, d in enumerate(SESSIONS)]})


def _one_day_trade(i: int, close: str) -> RunOutput:
    fills = [_fill(1, SESSIONS[i], 100, "10"), _fill(2, SESSIONS[i], -100, close)]
    return RunOutput(fills, _window(SESSIONS[LO], SESSIONS[HI]), "")


def test_best_start_inside_the_window_gives_p_near_one_over_the_number_of_starts() -> None:
    # Only session 15 rises, besides sessions just outside the window, where a draw that
    # leaked past either end would also win. Draws are uniform over 20 starts, so
    # k ~ Binomial(10,000, 1/20): 500 on average, standard deviation about 22.
    tables = _ladder({15: "11", LO - 1: "50", HI + 1: "50"})
    m = measure_random_entries(_one_day_trade(15, "11"), tables, BPS0, np.random.default_rng(1))
    k = m.details["n_draws_at_or_above"]
    assert isinstance(k, int) and 410 <= k <= 590
    assert m.value == Decimal(k + 1) / Decimal(10_001)


def test_ties_count_against_the_strategy() -> None:
    m = measure_random_entries(_one_day_trade(15, "10"), _ladder({}), BPS0,
                               np.random.default_rng(1))  # fmt: skip
    assert m.value == Decimal(1)
    assert m.details["n_draws_at_or_above"] == 10_000


def test_measurement_is_reproducible_from_the_seed() -> None:
    tables = _ladder({12: "11", 15: "10.5", 20: "12"})

    def run(seed: int) -> Decimal | None:
        return measure_random_entries(_one_day_trade(15, "10.5"), tables, BPS0,
                                      np.random.default_rng(seed)).value  # fmt: skip

    assert run(7) == run(7)
    assert run(7) != run(8)


def test_details_hold_counts_and_cost_only() -> None:
    m = measure_random_entries(_one_day_trade(15, "11"), _ladder({15: "11"}), Decimal("2.5"),
                               np.random.default_rng(1))  # fmt: skip
    assert set(m.details) == {"n_trades", "n_draws", "n_draws_at_or_above",
                              "positions_open_at_end", "per_side_bps"}  # fmt: skip
    assert (m.details["n_trades"], m.details["n_draws"]) == (1, 10_000)
    assert m.details["per_side_bps"] == "2.5"


def test_no_trades_or_no_window_raise() -> None:
    rng = np.random.default_rng(1)
    with pytest.raises(ValueError, match="no trades"):
        measure_random_entries(RunOutput([], _window(SESSIONS[LO], SESSIONS[HI]), ""),
                               _ladder({}), BPS0, rng)  # fmt: skip
    with pytest.raises(ValueError, match="window is unknown"):
        measure_random_entries(RunOutput(_one_day_trade(15, "11").fills, [], ""),
                               _ladder({15: "11"}), BPS0, rng)  # fmt: skip


def test_a_trade_outside_the_window_raises() -> None:
    with pytest.raises(ValueError, match="outside the backtest window"):
        measure_random_entries(_one_day_trade(LO - 1, "10"), _ladder({}), BPS0,
                               np.random.default_rng(1))  # fmt: skip


def test_runner_judges_it_against_the_owners_mark() -> None:
    thresholds = load_thresholds(2)

    def judge(output: RunOutput, tables: SnapshotTables) -> Outcome:
        gate = gate_02(output, tables, BPS0, np.random.default_rng(1))
        verdict = run_gates([gate], thresholds, mode=Mode.STANDARD, applies=lambda _g: True)
        return verdict.results[0].result

    assert judge(_one_day_trade(15, "10"), _ladder({})) is Outcome.FAIL  # p = 1
    empty = RunOutput([], _window(SESSIONS[LO], SESSIONS[HI]), "")
    assert judge(empty, _ladder({})) is Outcome.ERROR


# --- Calibration and power on synthetic data -------------------------------------------

CAL_START, CAL_END = date(2000, 1, 3), date(2003, 12, 31)


@pytest.fixture(scope="module")
def cal_market(tmp_path_factory: pytest.TempPathFactory) -> SnapshotTables:
    root = tmp_path_factory.mktemp("cal") / "snap"
    build_snapshot(root, seed=11, start=CAL_START, end=CAL_END,
                   params=SyntheticParams(n_securities=20, index_size=10))  # fmt: skip
    return read_snapshot(root).tables


def _strategy(tables: SnapshotTables, rng: np.random.Generator, *, peek: bool = False) -> RunOutput:
    """Long round trips, open to open, on six securities. With ``peek`` a trade is kept
    only if the price rises by the exit: a strategy that sees the future."""
    sids = rng.choice(tables.securities["security_id"].to_numpy(), size=6, replace=False)
    fills: list[Fill] = []
    for sid in sids:
        p = tables.prices[tables.prices["security_id"] == sid].sort_values("date")
        symbol = tables.securities.set_index("security_id").loc[sid, "symbol"]
        splits = tables.splits[tables.splits["security_id"] == sid]
        dates, opens = list(p["date"]), list(p["open_e4"])
        i = int(rng.integers(0, 30))
        while True:
            h = int(rng.integers(1, 15))
            if i + h >= len(dates):
                break
            if not peek or opens[i + h] > opens[i] * 1.01:
                ratio = Fraction(1)
                for ex, to, frm in zip(splits["ex_date"], splits["ratio_to"],
                                       splits["ratio_from"], strict=True):  # fmt: skip
                    if dates[i] < ex <= dates[i + h]:
                        ratio *= Fraction(int(to), int(frm))
                for day, qty, px in ((dates[i], Fraction(1000), opens[i]),
                                     (dates[i + h], -1000 * ratio, opens[i + h])):  # fmt: skip
                    utc = datetime.fromtimestamp(_at(day.date())).astimezone(ZoneInfo("UTC"))
                    fills.append(Fill(len(fills), str(symbol),
                                      utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                      Decimal(qty.numerator) / qty.denominator,
                                      Decimal(int(px)) / 10_000))  # fmt: skip
            i += h + int(rng.integers(1, 30))
    first = tables.prices["date"].min().date()
    last = tables.prices["date"].max().date()
    return RunOutput(fills, _window(first, last), "")


def test_a_strategy_with_no_edge_passes_at_most_about_five_percent_of_the_time(
    cal_market: SnapshotTables,
) -> None:
    # The strategy's entries are random, the null hypothesis itself, so p centres on 0.5
    # (sd of the mean over 200 strategies about 0.02) and at most about 5% pass.
    # Fewer may pass: its trades on one security never overlap, while draws may (no
    # capital model, decision 0019), so draw totals spread wider. Over 1,000 strategies
    # on 1 Dec 2026: 2.2% passed, mean p 0.496.
    ps = []
    for seed in range(200):
        rng = np.random.default_rng(seed)
        m = measure_random_entries(_strategy(cal_market, rng), cal_market, Decimal(5), rng,
                                   n_draws=2_000)  # fmt: skip
        assert m.value is not None
        ps.append(float(m.value))
    passed = np.mean(np.array(ps) <= 0.05)
    assert passed <= 0.08
    assert 0.45 <= np.mean(ps) <= 0.55


def test_a_strategy_that_sees_the_future_is_not_random(cal_market: SnapshotTables) -> None:
    for seed in range(5):
        rng = np.random.default_rng(seed)
        out = _strategy(cal_market, rng, peek=True)
        m = measure_random_entries(out, cal_market, Decimal(5), rng)
        assert m.value is not None and m.value <= Decimal("0.001")
