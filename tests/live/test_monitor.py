"""Monitoring's arithmetic (decision 0056): live session P&L from the record, and the
live cumulative P&L against resampled development paths.

Why it matters: monitoring is how the owner learns that a strategy's live results have
left the range its trial predicted. A wrong sign, a lost commission, a session counted
twice or dropped, or a range that does not match gate 08's method would all hide that or
raise false alarms. The P&L figures below are worked out by hand.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from live.broker import Commission, Contract, Execution
from live.ledger import DeploymentOnRecord
from live.monitor import (
    LiveSession,
    MonitorConfig,
    assess,
    counted,
    development_pnl,
    live_sessions,
    load_monitor_config,
)
from live.record import Entry, RecordError
from pipeline.futures_trial import opening_range_spec
from pipeline.ledger.canonical import JSONValue, payload_hash

H24, M24 = Contract("NQ", 202403), Contract("NQ", 202406)
TWENTY = Decimal(20)
D1, D2, D3 = date(2024, 3, 4), date(2024, 3, 5), date(2024, 3, 6)


def _x(i: str, day: date, hour: int, qty: int, price: str, c: Contract = H24) -> Execution:
    t = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
    return Execution(i, 1, c, t, qty, Decimal(price))


def _fee(i: str, amount: str = "2.25") -> Commission:
    return Commission(i, Decimal(amount))


def _trade(i: str, day: date, qty: int, entry: str, exit_: str) -> list[Entry]:
    return [_x(f"{i}a", day, 15, qty, entry), _fee(f"{i}a"),
            _x(f"{i}b", day, 19, -qty, exit_), _fee(f"{i}b")]  # fmt: skip


def _config(**changes: object) -> MonitorConfig:
    base: dict[str, object] = {"version": 1, "note": "t", "set_by_owner": False,
                               "n_paths": 10_000, "lower_percentile": 5,
                               "upper_percentile": 95, "alert_after_sessions": 5}  # fmt: skip
    return MonitorConfig.model_validate({**base, **changes})


def test_a_long_and_a_short_session_by_hand() -> None:
    # Long: (17010.25 - 17000) * 20 - 2 * 2.25 = 200.50.
    # Short: sold 17100, bought back 17112.50: -12.50 * 20 - 4.50 = -254.50.
    entries = _trade("1", D1, 1, "17000", "17010.25") + _trade("2", D2, -1, "17100", "17112.50")
    sessions, open_ = live_sessions(entries, TWENTY, [D1, D2], running=False)
    assert sessions == [LiveSession(D1, Decimal("200.50"), 2),
                        LiveSession(D2, Decimal("-254.50"), 2)]  # fmt: skip
    assert open_ is None


def test_a_full_session_without_trades_counts_as_zero_and_a_cut_one_does_not_count() -> None:
    entries = _trade("1", D2, 1, "17000", "17001")
    sessions, _ = live_sessions(entries, TWENTY, [D1, D2], running=False)
    assert [(s.day, s.pnl) for s in sessions] == [(D1, Decimal(0)), (D2, Decimal("15.50"))]
    # D3 was not recorded in full and had no trade: it is not a session.
    sessions, _ = live_sessions(entries, TWENTY, [D2], running=False)
    assert [s.day for s in sessions] == [D2]


def test_an_execution_belongs_to_its_new_york_date() -> None:
    # 00:30 UTC on 5 March is 19:30 on 4 March in New York.
    late = Execution("z", 1, H24, datetime(2024, 3, 5, 0, 30, tzinfo=UTC), -1, Decimal("17001"))
    entries: list[Entry] = [_x("y", D1, 15, 1, "17000"), _fee("y"), late, _fee("z")]
    sessions, _ = live_sessions(entries, TWENTY, [], running=False)
    assert [(s.day, s.pnl) for s in sessions] == [(D1, Decimal("15.50"))]


def test_a_roll_day_trades_two_contracts_flat_each() -> None:
    entries: list[Entry] = [
        _x("a", D2, 15, 1, "100", H24), _fee("a"), _x("b", D2, 16, -1, "101", H24), _fee("b"),
        _x("c", D2, 17, 1, "200", M24), _fee("c"), _x("d", D2, 18, -1, "199", M24), _fee("d"),
    ]  # fmt: skip
    sessions, _ = live_sessions(entries, TWENTY, [D2], running=False)
    assert sessions[0].pnl == Decimal(20 - 20 - 9)  # +1 point, -1 point, 4 commissions


def test_long_one_contract_short_the_other_is_not_flat() -> None:
    entries: list[Entry] = [_x("a", D2, 15, 1, "100", H24), _fee("a"),
                            _x("b", D2, 16, -1, "101", M24), _fee("b")]  # fmt: skip
    with pytest.raises(RecordError, match="still open"):
        live_sessions(entries, TWENTY, [D2], running=False)


def test_a_repeated_execution_counts_once_and_a_conflicting_one_is_an_error() -> None:
    entries = _trade("1", D1, 1, "17000", "17010.25")
    again = [*entries, entries[0], entries[1]]
    assert live_sessions(again, TWENTY, [D1], running=False)[0][0].pnl == Decimal("200.50")
    changed = [*entries, _x("1a", D1, 15, 1, "17000.25")]
    with pytest.raises(RecordError, match="differently"):
        live_sessions(changed, TWENTY, [D1], running=False)
    fee = [*entries, _fee("1a", "3.00")]
    with pytest.raises(RecordError, match="two different commissions"):
        live_sessions(fee, TWENTY, [D1], running=False)


def test_a_missing_commission_is_an_error_not_a_zero() -> None:
    entries = _trade("1", D1, 1, "17000", "17010.25")[:-1]
    with pytest.raises(RecordError, match="no commission"):
        live_sessions(entries, TWENTY, [D1], running=False)


def test_an_open_position_is_in_progress_only_on_the_last_session_while_running() -> None:
    entries = [*_trade("1", D1, 1, "17000", "17001"), _x("2a", D2, 15, 1, "17000"), _fee("2a")]
    sessions, open_ = live_sessions(entries, TWENTY, [D1, D2], running=True)
    assert [s.day for s in sessions] == [D1] and open_ == D2
    with pytest.raises(RecordError, match="still open"):
        live_sessions(entries, TWENTY, [D1, D2], running=False)
    # An open position before the last session is an error even while running.
    early = [_x("0a", D1, 15, 1, "17000"), _fee("0a"), *_trade("3", D2, 1, "1", "2")]
    with pytest.raises(RecordError, match="still open"):
        live_sessions(early, TWENTY, [D1, D2], running=True)


def test_the_last_session_not_yet_recorded_in_full_waits_while_running() -> None:
    entries = _trade("1", D2, 1, "17000", "17001")
    sessions, open_ = live_sessions(entries, TWENTY, [D1], running=True)
    assert [s.day for s in sessions] == [D1] and open_ == D2
    sessions, open_ = live_sessions(entries, TWENTY, [D1], running=False)
    assert [s.day for s in sessions] == [D1, D2] and open_ is None


def _live(*pnl: int) -> list[LiveSession]:
    return [LiveSession(date(2024, 1, 1 + k), Decimal(p), 0) for k, p in enumerate(pnl)]


def test_a_constant_development_gives_a_range_of_one_line() -> None:
    dev = np.full(50, 100.0)
    a = assess(_live(100, 100, 99), dev, _config(), np.random.default_rng(1))
    assert [(p.low, p.median, p.high) for p in a.points] == [(100, 100, 100), (200, 200, 200),
                                                             (300, 300, 300)]  # fmt: skip
    assert [p.outside for p in a.points] == [None, None, "below"]
    assert [p.live for p in a.points] == [Decimal(100), Decimal(200), Decimal(299)]
    assert a.points[2].percentile == 0.0 and a.outside_run == 1 and not a.alert


def test_the_live_position_is_the_share_of_paths_strictly_below() -> None:
    # Development is +100 or -100 with equal weight. After one session at 0, about half
    # the paths are below; at +100, about half (the -100s), none equal counts as below.
    dev = np.array([100.0, -100.0] * 50)
    one = assess(_live(0), dev, _config(), np.random.default_rng(2)).points[0]
    assert abs(one.percentile - 0.5) < 0.03
    top = assess(_live(100), dev, _config(), np.random.default_rng(2)).points[0]
    assert abs(top.percentile - 0.5) < 0.03 and top.outside is None
    # After two sessions the paths are -200, 0 (half) or +200: 0 sits above a quarter.
    two = assess(_live(0, 0), dev, _config(), np.random.default_rng(3)).points[1]
    assert abs(two.percentile - 0.25) < 0.03 and two.median == 0.0


def test_the_alert_counts_the_latest_sessions_in_a_row_outside() -> None:
    dev = np.full(20, 10.0)
    cfg = _config(alert_after_sessions=3)
    # Below on sessions 1, 3, 4: the latest run is 2, no alert.
    a = assess(_live(0, 20, 0, 0), dev, cfg, np.random.default_rng(1))
    assert [p.outside is not None for p in a.points] == [True, False, True, True]
    assert a.outside_run == 2 and not a.alert
    # A third in a row: the alert, at exactly the configured count.
    a = assess(_live(0, 20, 0, 0, 0), dev, cfg, np.random.default_rng(1))
    assert a.outside_run == 3 and a.alert
    # Back inside on the last session: no alert.
    a = assess(_live(0, 0, 0, 40), dev, cfg, np.random.default_rng(1))
    assert a.points[-1].outside is None and a.outside_run == 0 and not a.alert


def test_above_the_range_is_outside_too() -> None:
    a = assess(_live(500, 500), np.full(20, 10.0), _config(alert_after_sessions=2),
               np.random.default_rng(1))  # fmt: skip
    assert [p.outside for p in a.points] == ["above", "above"] and a.alert


def test_the_range_uses_the_configured_percentiles_and_seed() -> None:
    dev = np.arange(-50.0, 51.0)
    narrow = assess(_live(0, 0), dev, _config(lower_percentile=40, upper_percentile=60),
                    np.random.default_rng(5)).points[1]  # fmt: skip
    wide = assess(_live(0, 0), dev, _config(), np.random.default_rng(5)).points[1]
    assert wide.low < narrow.low < narrow.high < wide.high
    again = assess(_live(0, 0), dev, _config(), np.random.default_rng(5)).points[1]
    assert again == wide


def test_no_live_session_is_no_measurement_and_too_little_development_raises() -> None:
    assert assess([], np.full(5, 1.0), _config(), np.random.default_rng(1)).points == []
    with pytest.raises(ValueError, match="fewer than two"):
        assess(_live(1), np.array([1.0]), _config(), np.random.default_rng(1))


def test_development_pnl_counts_the_first_session_from_the_cash() -> None:
    result: JSONValue = {"equity": [[1, "1000100"], [2, "1000050.5"], [3, "1000050.5"]]}
    assert development_pnl(result, Decimal(1_000_000)).tolist() == [100.0, -49.5, 0.0]
    with pytest.raises(ValueError, match="no equity"):
        development_pnl({"fills": []}, Decimal(1))


def test_config_version_1_is_the_designs_values_not_set_by_the_owner(tmp_path: Path) -> None:
    c = load_monitor_config(1)
    assert (c.lower_percentile, c.upper_percentile, c.alert_after_sessions) == (5, 95, 5)
    assert c.n_paths == 10_000 and not c.set_by_owner
    with pytest.raises(ValidationError):
        _config(lower_percentile=95, upper_percentile=5)
    (tmp_path / "2.json").write_text(c.model_copy(update={"version": 3}).model_dump_json())
    with pytest.raises(ValueError, match="declares version 3"):
        load_monitor_config(2, tmp_path)


def _on(
    code: str = "c" * 64, minutes: str = "30", broker: str = "ibkr-paper", root: str | None = "NQ"
) -> DeploymentOnRecord:
    started = {"parameters_hash": payload_hash({"range_minutes": minutes}), "broker": broker}
    if root is not None:
        started["root"] = root
    return DeploymentOnRecord("orb", code, started, True)  # type: ignore[arg-type]


def test_only_deployments_of_the_trials_code_parameters_broker_and_market_count() -> None:
    # NQ and MNQ run the same algorithm with the same parameters, so only the recorded
    # market keeps an MNQ deployment (and its $2 points) out of an NQ trial's record.
    found = {"a": _on(), "b": _on(code="d" * 64), "c": _on(minutes="31"),
             "d": _on(broker="ibkr"), "e": _on(), "f": _on(root="MNQ"),
             "g": _on(root=None)}  # fmt: skip
    params = {"range_minutes": "30", "start": "x"}  # the trial has more than the strategy's
    ok, other = counted(found, "c" * 64, params, opening_range_spec("NQ"), "ibkr-paper")
    assert ok == ["a", "e"]
    assert other == {"b": "different code", "c": "different parameters",
                     "d": "a different broker", "f": "a different market",
                     "g": "a different market"}  # fmt: skip
    ok, _ = counted(found, "c" * 64, params, opening_range_spec("MNQ"), "ibkr-paper")
    assert ok == ["f"]


def test_uneven_percentiles_give_the_known_bounds() -> None:
    # One session drawn evenly from -50..50: the 10th percentile is -40, the 60th is +10.
    dev = np.arange(-50.0, 51.0)
    cfg = _config(lower_percentile=10, upper_percentile=60)
    p = assess(_live(0), dev, cfg, np.random.default_rng(7)).points[0]
    assert abs(p.low + 40) <= 2 and abs(p.high - 10) <= 2 and abs(p.median) <= 2
