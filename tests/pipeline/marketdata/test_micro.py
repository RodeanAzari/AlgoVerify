"""MNQ's snapshot made from NQ's (decision 0070).

Why it matters: an MNQ trial's every dollar figure comes from this snapshot's multiplier,
and its prices are NQ's. The derived snapshot must keep every NQ bar, session and
contract date exactly, value a point at MNQ's $2 rather than NQ's $20, name what it came
from, and never exist with a holdout that starts anywhere but NQ's: an earlier MNQ
holdout would only waste data, a later one would let MNQ runs see NQ's holdout prices.
"""

from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from pipeline.holdout import HoldoutWindows
from pipeline.marketdata.futures import (
    FuturesTables,
    read_futures_snapshot,
    write_futures_snapshot,
)
from pipeline.marketdata.micro import build, micro_tables
from pipeline.marketdata.snapshot import SnapshotError
from pipeline.marketdata.synthetic_futures import build_futures_snapshot, generate

START = date(2023, 12, 1)
SAME = HoldoutWindows(version=9, note="t", starts={"NQ": START, "MNQ": START})


def _as_nq(tables: FuturesTables) -> FuturesTables:
    def rename(df: pd.DataFrame) -> pd.DataFrame:
        return df.assign(root=df["root"].replace({"SYN_NQ": "NQ"}))

    return replace(tables, roots=rename(tables.roots), contracts=rename(tables.contracts),
                   bars=rename(tables.bars))  # fmt: skip


@pytest.fixture(scope="module")
def nq() -> FuturesTables:
    tables = generate(np.random.default_rng(3), date(2023, 2, 13), date(2023, 3, 24)).tables
    return _as_nq(tables)


def _key(df: pd.DataFrame) -> pd.DataFrame:
    return df.drop(columns="root").reset_index(drop=True)


def test_every_bar_session_and_contract_is_kept_and_a_point_is_two_dollars(
    nq: FuturesTables,
) -> None:
    mnq = micro_tables(nq, "MNQ")
    assert list(mnq.roots["root"]) == ["MNQ"]
    assert mnq.roots.loc[0, "multiplier"] == "2"
    nq_root = nq.roots.iloc[0]
    for column in ("calendar", "tick_size", "currency"):
        assert mnq.roots.loc[0, column] == nq_root[column]
    assert set(mnq.bars["root"]) == {"MNQ"} and set(mnq.contracts["root"]) == {"MNQ"}
    pd.testing.assert_frame_equal(_key(mnq.bars), _key(nq.bars))
    pd.testing.assert_frame_equal(_key(mnq.contracts), _key(nq.contracts))
    pd.testing.assert_frame_equal(mnq.sessions, nq.sessions.reset_index(drop=True))
    # The source is unchanged.
    assert set(nq.bars["root"]) == {"NQ"} and nq.roots.iloc[0]["multiplier"] == "20"


def test_only_the_full_size_root_is_carried_over(nq: FuturesTables) -> None:
    es = nq.roots.assign(root="ES", calendar="OTHER")
    extra = replace(
        nq,
        roots=pd.concat([nq.roots, es], ignore_index=True),
        bars=pd.concat([nq.bars, nq.bars.head(5).assign(root="ES")], ignore_index=True),
        contracts=pd.concat(
            [nq.contracts, nq.contracts.head(1).assign(root="ES")], ignore_index=True
        ),
        sessions=pd.concat(
            [nq.sessions, nq.sessions.head(2).assign(calendar="OTHER")], ignore_index=True
        ),
    )
    mnq = micro_tables(extra, "MNQ")
    assert list(mnq.roots["root"]) == ["MNQ"]
    assert len(mnq.bars) == len(nq.bars) and len(mnq.contracts) == len(nq.contracts)
    assert set(mnq.sessions["calendar"]) == set(nq.sessions["calendar"])


def test_an_unknown_micro_or_a_snapshot_without_nq_is_refused(nq: FuturesTables) -> None:
    with pytest.raises(SnapshotError, match="no micro contract MES"):
        micro_tables(nq, "MES")
    no_nq = replace(nq, roots=nq.roots.assign(root="ES"))
    with pytest.raises(SnapshotError, match="no NQ to stand in for MNQ"):
        micro_tables(no_nq, "MNQ")


def test_build_writes_a_readable_snapshot_that_names_its_source(tmp_path: Path) -> None:
    source = tmp_path / "nq"
    build_futures_snapshot(source, seed=4, start=date(2023, 2, 13), end=date(2023, 3, 3))
    # Rewrite the synthetic snapshot under NQ's name, as the owner's real one has it.
    synth = read_futures_snapshot(source)
    real = tmp_path / "nq-real"
    sid = write_futures_snapshot(real, _as_nq(synth.tables), as_of=date(2023, 3, 3),
                                 source={"kind": "test"})  # fmt: skip
    out = tmp_path / "mnq"
    mnq_id = build(real, out, "MNQ", SAME)
    snap = read_futures_snapshot(out)
    assert snap.snapshot_id == mnq_id != sid
    assert snap.manifest["as_of"] == "2023-03-03"
    source_note = snap.manifest["source"]
    assert isinstance(source_note, dict)
    assert source_note["derived_from"] == sid
    assert "NQ prices stand in for MNQ" in str(source_note["rule"])
    assert snap.tables.roots.loc[0, "multiplier"] == "2"
    with pytest.raises(SnapshotError, match="never overwritten"):
        build(real, out, "MNQ", SAME)


@pytest.mark.parametrize(
    "starts",
    [{"NQ": START}, {"NQ": START, "MNQ": date(2024, 1, 2)},
     {"NQ": START, "MNQ": date(2023, 11, 1)}, {"MNQ": START}],
)  # fmt: skip
def test_build_refuses_unless_mnq_s_holdout_starts_on_nq_s_day(
    tmp_path: Path, starts: dict[str, date]
) -> None:
    holdout = HoldoutWindows(version=9, note="t", starts=starts)
    with pytest.raises(SnapshotError, match="same day"):
        build(tmp_path / "missing", tmp_path / "out", "MNQ", holdout)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("micro", "full", "tick", "multiplier"),
                         [("MBT", "BTC", "5", "0.1"), ("MET", "ETH", "0.5", "0.1")])  # fmt: skip
def test_crypto_micros_are_a_tenth_of_a_coin_on_the_full_size_prices(
    nq: FuturesTables, micro: str, full: str, tick: str, multiplier: str
) -> None:
    # Decision 0074: CME's micro bitcoin and ether are 0.1 coin, with the full-size
    # contracts' ticks and expiries (BTC 5 coins, ETH 50). Only the multiplier changes.
    def rename(df: pd.DataFrame) -> pd.DataFrame:
        return df.assign(root=df["root"].replace({"NQ": full}))

    roots = rename(nq.roots).assign(tick_size=tick, multiplier="5" if full == "BTC" else "50")
    source = replace(nq, roots=roots, contracts=rename(nq.contracts), bars=rename(nq.bars))
    out = micro_tables(source, micro)
    assert out.roots.iloc[0][["root", "tick_size", "multiplier"]].tolist() == [
        micro, tick, multiplier]  # fmt: skip
    pd.testing.assert_frame_equal(_key(out.bars), _key(source.bars))
    pd.testing.assert_frame_equal(_key(out.contracts), _key(source.contracts))
    with pytest.raises(SnapshotError, match=f"no {full} to stand in for {micro}"):
        micro_tables(nq, micro)


def test_a_crypto_micro_is_refused_unless_its_holdout_starts_with_the_full_size(
    tmp_path: Path,
) -> None:
    day = date(2024, 12, 1)
    late = HoldoutWindows(version=9, note="t", starts={"BTC": day, "MBT": date(2025, 1, 2)})
    with pytest.raises(SnapshotError, match="same day as BTC"):
        build(tmp_path / "missing", tmp_path / "out", "MBT", late)
