"""Roll rules: which contract is held each session, with no look-ahead.

Why it matters: a continuous futures backtest is only as honest as its roll. A rule
that peeks at the session it is deciding for (today's volume, say) leaks the future
into every roll. A rule that silently holds an expiring contract trades something that
stops trading at 09:30. The expected schedules come from the contract calendar
(third Fridays, exchange_calendars) and from the generator's recorded most active
contract, not from the rule code.
"""

from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest

from pipeline.marketdata.futures import FuturesTables
from pipeline.marketdata.rolls import (
    RollError,
    SessionsBeforeLastTrade,
    VolumeCrossover,
    roll_schedule,
    rolls,
)
from pipeline.marketdata.synthetic_futures import SyntheticFutures, generate

ROOT = "SYN_NQ"
START, END = date(2024, 2, 20), date(2024, 3, 20)


@pytest.fixture(scope="module")
def data() -> SyntheticFutures:
    return generate(np.random.default_rng(11), START, END)


def _held(schedule: pd.DataFrame) -> dict[str, int]:
    return {
        d.strftime("%Y-%m-%d"): int(m)
        for d, m in zip(schedule["date"], schedule["month"], strict=True)
    }


def _truncate(tables: FuturesTables, last: str) -> FuturesTables:
    """The snapshot as it was on ``last``: later sessions and their bars removed."""
    cut = pd.Timestamp(last)
    sessions = tables.sessions[tables.sessions["date"] <= cut].reset_index(drop=True)
    close = sessions["close"].max()
    bars = tables.bars[tables.bars["time"] < close].reset_index(drop=True)
    contracts = tables.contracts[tables.contracts["first_trade"] <= cut].reset_index(drop=True)
    return replace(tables, sessions=sessions, bars=bars, contracts=contracts)


def _with_volume(tables: FuturesTables, month: int, day: str, volume: int) -> FuturesTables:
    s = tables.sessions.set_index("date")
    o, c = s.loc[pd.Timestamp(day), "open"], s.loc[pd.Timestamp(day), "close"]
    bars = tables.bars.copy()
    rows = (bars["month"] == month) & (bars["time"] >= o) & (bars["time"] < c)
    bars.loc[rows, "volume"] = volume
    return replace(tables, bars=bars)


def test_eight_sessions_before_last_trade_rolls_nq_march_2024_on_5_march(
    data: SyntheticFutures,
) -> None:
    schedule = roll_schedule(data.tables, ROOT, SessionsBeforeLastTrade(8))
    r = rolls(schedule)
    assert list(r["date"]) == [pd.Timestamp("2024-03-05")]
    assert (r["from_month"].iloc[0], r["to_month"].iloc[0], r["reason"].iloc[0]) == (
        202403,
        202406,
        "rule",
    )
    # The generator's recorded most active contract follows the same calendar rule.
    assert (schedule.set_index("date")["month"] == data.most_active).all()
    assert schedule["reason"].iloc[0] == "start"


def test_zero_sessions_still_never_holds_a_contract_on_its_last_session(
    data: SyntheticFutures,
) -> None:
    held = _held(roll_schedule(data.tables, ROOT, SessionsBeforeLastTrade(0)))
    assert held["2024-03-14"] == 202403
    assert held["2024-03-15"] == 202406  # March stops at 09:30 that day


def test_volume_rule_rolls_the_session_after_the_crossover(data: SyntheticFutures) -> None:
    # The true crossover session is 5 March; the rule sees it only once it is complete.
    r = rolls(roll_schedule(data.tables, ROOT, VolumeCrossover()))
    assert list(r["date"]) == [pd.Timestamp("2024-03-06")]
    assert r["reason"].iloc[0] == "rule"


def test_volume_rule_never_uses_the_session_it_decides(data: SyntheticFutures) -> None:
    # A volume spike in June on 26 February moves the roll to 27 February, not the 26th.
    spiked = _with_volume(data.tables, 202406, "2024-02-26", 10**6)
    held = _held(roll_schedule(spiked, ROOT, VolumeCrossover()))
    assert held["2024-02-26"] == 202403
    assert held["2024-02-27"] == 202406


def test_volume_rule_never_rolls_back(data: SyntheticFutures) -> None:
    spiked = _with_volume(data.tables, 202406, "2024-02-26", 10**6)
    back = _with_volume(spiked, 202403, "2024-02-27", 10**6)
    schedule = roll_schedule(back, ROOT, VolumeCrossover())
    # March outtraded June on 27 February, but the rule moves only forward.
    assert _held(schedule)["2024-02-28"] != 202403
    assert schedule["month"].is_monotonic_increasing


def test_volume_rule_is_forced_off_an_expiring_contract(data: SyntheticFutures) -> None:
    t = data.tables
    no_june = replace(t, bars=t.bars[t.bars["month"] != 202406].reset_index(drop=True))
    schedule = roll_schedule(no_june, ROOT, VolumeCrossover())
    # June never trades, so March never loses on volume and is held until its last
    # session. (Afterwards June, with no volume, loses to September by the same rule.)
    first = rolls(schedule).iloc[0]
    assert (first["date"], first["to_month"], first["reason"]) == (
        pd.Timestamp("2024-03-15"),
        202406,
        "expiry",
    )
    assert _held(schedule)["2024-03-14"] == 202403


@pytest.mark.parametrize("rule", [SessionsBeforeLastTrade(8), VolumeCrossover()])
@pytest.mark.parametrize("last", ["2024-02-28", "2024-03-05", "2024-03-06", "2024-03-14"])
def test_no_look_ahead_the_past_does_not_change_when_data_is_added(
    data: SyntheticFutures, rule: SessionsBeforeLastTrade | VolumeCrossover, last: str
) -> None:
    full = roll_schedule(data.tables, ROOT, rule)
    early = roll_schedule(_truncate(data.tables, last), ROOT, rule)
    pd.testing.assert_frame_equal(early, full[full["date"] <= last].reset_index(drop=True))


def test_first_session_is_chosen_by_the_calendar(data: SyntheticFutures) -> None:
    # Starting on 11 March, after the true crossover: the sessions rule already holds
    # June; the volume rule starts on the nearest contract and rolls once it has seen a
    # completed session.
    t = data.tables
    late = replace(
        t, sessions=t.sessions[t.sessions["date"] >= "2024-03-11"].reset_index(drop=True)
    )
    late = replace(late, bars=late.bars[late.bars["time"] >= late.sessions["open"].min()])
    assert _held(roll_schedule(late, ROOT, SessionsBeforeLastTrade(8)))["2024-03-11"] == 202406
    volume = roll_schedule(late, ROOT, VolumeCrossover())
    assert _held(volume)["2024-03-11"] == 202403
    assert _held(volume)["2024-03-12"] == 202406


def test_expiry_after_the_snapshot_is_counted_on_the_exchange_calendar(
    data: SyntheticFutures,
) -> None:
    # Ends 4 March: March expires 15 March, eight CME sessions after 4 March are not in
    # the data. 5 March to 15 March holds nine sessions, so March is still held on the 4th.
    held = _held(
        roll_schedule(_truncate(data.tables, "2024-03-04"), ROOT, SessionsBeforeLastTrade(8))
    )
    assert held["2024-03-04"] == 202403
    held = _held(
        roll_schedule(_truncate(data.tables, "2024-03-04"), ROOT, SessionsBeforeLastTrade(9))
    )
    assert held["2024-03-04"] == 202406


def test_unknown_calendar_after_the_snapshot_is_an_error(data: SyntheticFutures) -> None:
    t = _truncate(data.tables, "2024-03-04")
    renamed = replace(
        t,
        roots=t.roots.assign(calendar="NOT_A_CALENDAR"),
        sessions=t.sessions.assign(calendar="NOT_A_CALENDAR"),
    )
    with pytest.raises(RollError, match="cannot count"):
        roll_schedule(renamed, ROOT, SessionsBeforeLastTrade(8))


def test_bad_arguments() -> None:
    with pytest.raises(ValueError):
        SessionsBeforeLastTrade(-1)
    t = generate(np.random.default_rng(0), date(2024, 2, 20), date(2024, 2, 21)).tables
    with pytest.raises(RollError, match="unknown root"):
        roll_schedule(t, "NQ", VolumeCrossover())


def test_equal_volume_is_not_a_crossover(data: SyntheticFutures) -> None:
    # Make June's total on 26 February exactly equal March's: the rule needs more, not as much.
    t = data.tables
    s = t.sessions.set_index("date")
    o, c = s.loc[pd.Timestamp("2024-02-26"), "open"], s.loc[pd.Timestamp("2024-02-26"), "close"]
    bars = t.bars.copy()
    day = (bars["time"] >= o) & (bars["time"] < c)
    march, june = day & (bars["month"] == 202403), day & (bars["month"] == 202406)
    bars.loc[march, "volume"] = int(june.sum())
    bars.loc[june, "volume"] = int(march.sum())
    held = _held(roll_schedule(replace(t, bars=bars), ROOT, VolumeCrossover()))
    assert held["2024-02-27"] == 202403
    bars.loc[june & (bars.index == bars[june].index[0]), "volume"] += 1
    held = _held(roll_schedule(replace(t, bars=bars), ROOT, VolumeCrossover()))
    assert held["2024-02-27"] == 202406


def test_volume_rule_does_not_start_on_a_contract_in_its_last_session(
    data: SyntheticFutures,
) -> None:
    t = data.tables
    late = replace(
        t, sessions=t.sessions[t.sessions["date"] >= "2024-03-15"].reset_index(drop=True)
    )
    assert _held(roll_schedule(late, ROOT, VolumeCrossover()))["2024-03-15"] == 202406


def test_a_contract_is_never_held_before_it_lists(data: SyntheticFutures) -> None:
    # Pretend June lists on 8 March: on 5 March, March has too few sessions left and
    # June is not yet trading, so September is the nearest contract that can be held.
    t = data.tables
    contracts = t.contracts.copy()
    contracts.loc[contracts["month"] == 202406, "first_trade"] = pd.Timestamp("2024-03-08")
    held = _held(roll_schedule(replace(t, contracts=contracts), ROOT, SessionsBeforeLastTrade(8)))
    assert held["2024-03-05"] == 202409


def _with_serial_april(tables: FuturesTables) -> FuturesTables:
    """``tables`` with a thin April contract listed, as CME lists serial months on its FX
    futures (decision 0074): it expires on 19 April and never trades here."""
    april = pd.DataFrame({"root": pd.Series([ROOT], dtype="str"), "month": [202404],
                          "first_trade": [pd.Timestamp("2024-01-22")],
                          "last_trade": [pd.Timestamp("2024-04-19")]})  # fmt: skip
    contracts = pd.concat([tables.contracts, april], ignore_index=True).sort_values("month")
    return replace(tables, contracts=contracts.reset_index(drop=True))


def test_held_months_keep_a_strategy_off_serial_contracts(data: SyntheticFutures) -> None:
    serial = _with_serial_april(data.tables)
    quarterly = (3, 6, 9, 12)
    # Every listed month counts by default: the calendar rule rolls into thin April, and
    # the volume rule is forced into it at March's expiry, April being "next".
    assert set(roll_schedule(serial, ROOT, SessionsBeforeLastTrade(8))["month"]) == {202403, 202404}
    assert 202404 in set(roll_schedule(serial, ROOT, VolumeCrossover())["month"])
    # Held months make April as if unlisted: the schedules are the quarterly ones.
    for rule, plain in ((SessionsBeforeLastTrade(8, quarterly), SessionsBeforeLastTrade(8)),
                        (VolumeCrossover(quarterly), VolumeCrossover())):  # fmt: skip
        got = roll_schedule(serial, ROOT, rule)
        pd.testing.assert_frame_equal(got, roll_schedule(data.tables, ROOT, plain))
        assert set(got["month"]) == {202403, 202406}


def test_held_months_must_be_calendar_months_and_name_a_listed_contract(
    data: SyntheticFutures,
) -> None:
    for bad in ((), (0, 3), (3, 13), (6, 3), (3, 3)):
        with pytest.raises(ValueError, match="calendar months"):
            SessionsBeforeLastTrade(8, bad)
        with pytest.raises(ValueError, match="calendar months"):
            VolumeCrossover(bad)
    with pytest.raises(RollError, match="no SYN_NQ contract in months"):
        roll_schedule(data.tables, ROOT, SessionsBeforeLastTrade(8, (1, 2)))
