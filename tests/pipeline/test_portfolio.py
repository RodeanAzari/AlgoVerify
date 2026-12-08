"""The portfolio view's statistics (docs/12, "Portfolio view"; decision 0048).

Why each test matters: the owner sizes real money from these numbers, so each is
checked against a value worked out by hand. Two strategies whose returns are orthogonal
have correlation 0 and, at equal weights and variance, half the risk each; opposite
returns cancel to a flat combination with no Sharpe; overlapping dates means a session
one member lacks is left out; margin counts positions carried into a session and every
contract held; and "what a member adds" must equal the portfolio built without it.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import numpy as np
import pytest

from engine.runner import Fill
from pipeline.portfolio import Member, portfolio, session_peak_contracts

CASH = Decimal(100_000)
D0 = date(2024, 1, 1)


def _close(k: int) -> int:
    d = D0 + timedelta(days=k)
    return int(datetime(d.year, d.month, d.day, 21, tzinfo=UTC).timestamp())


def _member(name: str, returns: list[float], first: int = 0, weight: str = "1",
            fills: tuple[Fill, ...] = (), margin: int = 0) -> Member:  # fmt: skip
    equity, value = [], float(CASH)
    for k, r in enumerate(returns):
        value *= 1 + r
        equity.append((_close(first + k), Decimal(repr(value))))
    return Member(name, Decimal(weight), CASH, equity, fills, Decimal(margin))


def _rng() -> np.random.Generator:
    return np.random.default_rng(0)


R1 = [0.01, -0.01, 0.01, -0.01]
R2 = [0.01, 0.01, -0.01, -0.01]  # orthogonal to R1, same variance


def test_orthogonal_strategies_have_no_correlation_and_half_the_risk_each() -> None:
    p = portfolio([_member("a", R1), _member("b", R2)], _rng(), 1000)
    assert p.correlation[0][1] == pytest.approx(0.0, abs=1e-12)
    assert p.average_correlation == pytest.approx(0.0, abs=1e-12)
    assert [m.share_of_risk for m in p.members] == pytest.approx([0.5, 0.5])
    assert [m.weight for m in p.members] == [0.5, 0.5]
    # Combined returns 1%, 0, 0, -1%: equity 1.01, 1.01, 1.01, 0.9999.
    assert p.equity == pytest.approx([1.01, 1.01, 1.01, 0.9999])
    assert p.combined.max_drawdown == pytest.approx(0.01)
    assert p.combined.sharpe == pytest.approx(0.0, abs=1e-9)
    assert len(p.dates) == 4


def test_opposite_strategies_cancel_to_a_flat_combination() -> None:
    p = portfolio([_member("a", R1), _member("b", [-x for x in R1])], _rng(), 1000)
    assert p.correlation[0][1] == pytest.approx(-1.0)
    assert p.combined.sharpe is None
    assert p.combined.max_drawdown == pytest.approx(0.0, abs=1e-12)
    assert [m.share_of_risk for m in p.members] == [None, None]
    assert p.drawdown_range == pytest.approx((0.0, 0.0), abs=1e-12)


def test_identical_strategies_are_perfectly_correlated() -> None:
    p = portfolio([_member("a", R1), _member("b", R1)], _rng(), 1000)
    assert [c for row in p.correlation for c in row] == pytest.approx([1.0] * 4)


def test_drawdown_and_sharpe_by_hand() -> None:
    # +10%, -20%, +10%: equity 1.1, 0.88, 0.968; the worst fall is 0.88 from 1.1, 20%.
    p = portfolio([_member("a", [0.1, -0.2, 0.1])], _rng(), 1000)
    assert p.combined.max_drawdown == pytest.approx(0.2)
    assert p.members[0].max_drawdown == pytest.approx(0.2)
    assert p.combined.sharpe == pytest.approx(0.0, abs=1e-9)  # mean return 0
    # A first-session loss falls from the start: -10% then +5% is a 10% drawdown.
    assert portfolio(
        [_member("a", [-0.1, 0.05])], _rng(), 10
    ).combined.max_drawdown == pytest.approx(0.1)
    assert p.correlation == [[1.0]]
    assert p.average_correlation is None
    assert p.additions[0].without is None and p.additions[0].highest_correlation is None
    # Mean 1%, sample sd 2%: per-session Sharpe 0.5, annualised 0.5 * sqrt(252).
    q = portfolio([_member("a", [0.03, -0.01, 0.01])], _rng(), 1000)
    assert q.combined.sharpe == pytest.approx(0.5 * 252**0.5)


def test_only_overlapping_sessions_count_and_a_first_return_is_from_the_cash() -> None:
    a = _member("a", [0.01, 0.02, 0.03, 0.04])
    b = _member("b", [0.05, -0.05], first=2)  # sessions 2 and 3 only
    p = portfolio([a, b], _rng(), 1000)
    assert p.dates == [D0 + timedelta(days=2), D0 + timedelta(days=3)]
    # a's returns there are 3% and 4%; b's first is 5% over its cash.
    assert p.member_equity["a"] == pytest.approx([1.03, 1.03 * 1.04])
    assert p.member_equity["b"] == pytest.approx([1.05, 1.05 * 0.95])
    assert p.equity == pytest.approx([1 + (0.03 + 0.05) / 2, (1.04) * (1 + (0.04 - 0.05) / 2)])
    assert p.equity[1] == pytest.approx(1.04 * 0.995)


def test_weights_are_shares_of_the_capital() -> None:
    p = portfolio([_member("a", R1, weight="3"), _member("b", R2, weight="1")], _rng(), 1000)
    assert [m.weight for m in p.members] == [0.75, 0.25]
    expected = np.cumprod(1 + 0.75 * np.array(R1) + 0.25 * np.array(R2))
    assert p.equity == pytest.approx(list(expected))


def _fill(day: int, hour: int, symbol: str, qty: int) -> Fill:
    d = D0 + timedelta(days=day)
    return Fill(day * 100 + hour, symbol, f"{d.isoformat()}T{hour:02d}:00:00Z",
                Decimal(qty), Decimal(100))  # fmt: skip


def test_session_peak_contracts_counts_carried_positions_and_every_contract() -> None:
    fills = [
        _fill(0, 14, "NQH4", 2), _fill(0, 18, "NQH4", -2),  # 2 intraday, flat by the close
        _fill(1, 14, "NQH4", 1),                            # 1 held overnight
        _fill(2, 14, "NQM4", -1),                           # carried 1 long + 1 short: 2
        _fill(3, 14, "NQH4", -1), _fill(3, 15, "NQM4", 1),  # carried 2, then flat
    ]  # fmt: skip
    closes = [_close(k) for k in range(5)]
    assert session_peak_contracts(fills, closes) == [2, 1, 2, 2, 0]


def test_peak_margin_is_the_weighted_share_of_capital() -> None:
    fills = (_fill(0, 14, "NQH4", 2), _fill(0, 18, "NQH4", -2), _fill(2, 14, "NQH4", 1))
    a = _member("a", R1, fills=fills, margin=20_000)  # 2 contracts: 40% of the cash
    b = _member("b", R2, weight="3", fills=(_fill(2, 14, "ESH4", 1),), margin=10_000)
    p = portfolio([a, b], _rng(), 1000)
    assert [m.peak_margin for m in p.members] == pytest.approx([0.4, 0.1])
    # Session 0: 0.25 * 0.4 = 0.1. Session 2: 0.25 * 0.2 + 0.75 * 0.1 = 0.125.
    assert p.combined.peak_margin == pytest.approx(0.125)


def test_what_a_member_adds_equals_the_portfolio_without_it() -> None:
    c = _member("c", [0.02, -0.01, 0.0, 0.01])
    members = [_member("a", R1), _member("b", R2, weight="2"), c]
    p = portfolio(members, _rng(), 1000)
    alone = portfolio(members[:2], _rng(), 1000).combined
    added = p.additions[2]
    assert added.without is not None
    assert added.without.sharpe == pytest.approx(alone.sharpe)
    assert added.without.max_drawdown == pytest.approx(alone.max_drawdown)
    assert added.with_it == p.combined
    assert added.highest_correlation is not None
    name, value = added.highest_correlation
    assert value == max(x for x in (p.correlation[2][0], p.correlation[2][1]) if x is not None)
    assert name == ("a" if p.correlation[2][0] == value else "b")


def test_the_drawdown_range_brackets_resampled_paths_and_is_seeded() -> None:
    members = [_member("a", [0.1, -0.2, 0.1, 0.05, -0.05])]
    a = portfolio(members, np.random.default_rng(7), 2000)
    b = portfolio(members, np.random.default_rng(7), 2000)
    assert a.drawdown_range == b.drawdown_range
    low, high = a.drawdown_range
    assert 0.0 <= low <= a.combined.max_drawdown <= high < 1.0


@pytest.mark.parametrize(
    ("members", "match"),
    [
        ([], "at least one member"),
        ([_member("a", R1, weight="0")], "above zero"),
        ([_member("a", R1), _member("a", R2)], "distinct"),
        ([_member("a", R1), _member("b", R2, first=3)], "fewer than two sessions"),
        ([_member("a", [0.5, -1.0])], "above zero"),
    ],
)
def test_bad_portfolios_are_refused(members: list[Member], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        portfolio(members, _rng(), 100)
