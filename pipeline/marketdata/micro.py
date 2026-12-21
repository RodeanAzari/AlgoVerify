"""A micro contract's snapshot made from its full-size contract's (decision 0070).

    uv run python -m pipeline.marketdata.micro <nq snapshot> <new folder> --micro MNQ

The owner trades MNQ but holds NQ history only. MNQ follows the same index, has the
same tick, sessions and expiry months, and is a tenth of the size: $2 a point against
$20. So the MNQ snapshot is the NQ snapshot with the root renamed and the multiplier
set to MNQ's; every bar, session and contract date is kept as it is. The prices are
NQ's, used as a stand-in: MNQ began trading in May 2019, so earlier MNQ "history" is
NQ's, and MNQ's own volume and fills differ from NQ's. The manifest says so and names
the snapshot it came from. MBT and MET are made from BTC and ETH the same way
(decision 0074): MBT began in May 2021 and MET in December 2021.

The new snapshot ends where the source does. Its holdout window must start on the
same day as the source root's, or the stand-in would expose the full-size holdout.
"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import pandas as pd

from pipeline.holdout import HoldoutWindows, load_holdout_windows
from pipeline.marketdata.futures import (
    FuturesTables,
    read_futures_snapshot,
    write_futures_snapshot,
)
from pipeline.marketdata.snapshot import SnapshotError


@dataclass(frozen=True)
class Micro:
    full: str  # the full-size root whose prices stand in
    multiplier: str  # dollars per point, as the exchange states it
    decision: str  # the decision record that set it up, named in the manifest


# MBT and MET have BTC's and ETH's ticks and expiries at a tenth of a coin (CME's
# contract specifications; decision 0074). M6E's tick is coarser than 6E's, so 6E's
# prices cannot stand in for it.
MICROS = {
    "MNQ": Micro(full="NQ", multiplier="2", decision="0070"),
    "MBT": Micro(full="BTC", multiplier="0.1", decision="0074"),
    "MET": Micro(full="ETH", multiplier="0.1", decision="0074"),
}


def micro_tables(tables: FuturesTables, micro: str) -> FuturesTables:
    """``tables`` with the full-size root renamed ``micro`` and its multiplier replaced.

    Only that root is kept: a snapshot holding both would hold the same prices twice."""
    if micro not in MICROS:
        raise SnapshotError(f"no micro contract {micro} is defined")
    m = MICROS[micro]

    def only(df: pd.DataFrame) -> pd.DataFrame:
        kept = df[df["root"] == m.full].copy()
        kept["root"] = pd.Series([micro] * len(kept), index=kept.index, dtype="str")
        return kept.reset_index(drop=True)

    roots = only(tables.roots)
    if roots.empty:
        raise SnapshotError(f"the snapshot has no {m.full} to stand in for {micro}")
    roots["multiplier"] = pd.Series([m.multiplier] * len(roots), dtype="str")
    calendars = set(roots["calendar"])
    sessions = tables.sessions[tables.sessions["calendar"].isin(calendars)]
    return replace(
        tables,
        roots=roots,
        sessions=sessions.reset_index(drop=True),
        contracts=only(tables.contracts),
        bars=only(tables.bars),
    )


def build(source: Path, out: Path, micro: str, holdout: HoldoutWindows) -> str:
    """Write ``micro``'s snapshot from the full-size snapshot at ``source``."""
    if micro not in MICROS:
        raise SnapshotError(f"no micro contract {micro} is defined")
    full = MICROS[micro].full
    if holdout.starts.get(micro) is None or holdout.starts.get(micro) != holdout.starts.get(full):
        raise SnapshotError(
            f"{micro}'s holdout window must start on the same day as {full}'s, "
            "or the stand-in prices would expose the full-size holdout"
        )
    snap = read_futures_snapshot(source)
    as_of = date.fromisoformat(str(snap.manifest["as_of"]))
    return write_futures_snapshot(
        out,
        micro_tables(snap.tables, micro),
        as_of=as_of,
        source={
            "derived_from": snap.snapshot_id,
            "rule": f"{full} prices stand in for {micro}; root renamed, multiplier "
            f"{MICROS[micro].multiplier}; decision {MICROS[micro].decision}",
        },
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("source", type=Path, help="the full-size contract's snapshot")
    parser.add_argument("out", type=Path, help="new, empty folder for the snapshot")
    parser.add_argument("--micro", default="MNQ", choices=sorted(MICROS))
    args = parser.parse_args(argv)
    sid = build(args.source, args.out, args.micro, load_holdout_windows())
    print(f"snapshot {sid} written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
