"""Record a change to how the engine simulates in a local ledger (decision 0054).

    make engine-change CHANGE=futures-fills-2              # the owner's ledger
    uv run python -m pipeline.record_engine_change --database <name> --change futures-fills-2

Writes ``engine_change`` to the ``local`` workspace's ledger in that database:
permanent, once per change. Nothing else changes.
"""

import argparse
from collections.abc import Sequence
from datetime import UTC, datetime

from pipeline.engine_changes import CHANGES, record_engine_change
from pipeline.futures_trial import WORKSPACE, local_engines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--database", required=True, help="local ledger database")
    parser.add_argument("--change", required=True, choices=sorted(CHANGES))
    args = parser.parse_args(argv)
    _, app = local_engines(args.database)
    record = record_engine_change(app, WORKSPACE, args.change, lambda: datetime.now(UTC))
    print(f"engine change {args.change} recorded in {args.database} (ledger seq {record.seq})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
