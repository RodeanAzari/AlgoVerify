"""Publish a thresholds version into a local ledger (decision 0044).

    make publish-thresholds VERSION=3                      # the owner's ledger
    uv run python -m pipeline.publish_thresholds --database <name> --version 3

The version's file must already be marked published, in a commit. Publishing writes
``threshold_change`` to the ``local`` workspace's ledger in that database: permanent,
once per version. Nothing else changes.
"""

import argparse
from collections.abc import Sequence
from datetime import UTC, datetime

from pipeline.futures_trial import WORKSPACE, local_engines
from pipeline.gates.publishing import publish_thresholds
from pipeline.gates.thresholds import load_thresholds


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--database", required=True, help="local ledger database")
    parser.add_argument("--version", type=int, required=True, help="thresholds version")
    args = parser.parse_args(argv)
    thresholds = load_thresholds(args.version)
    _, app = local_engines(args.database)
    record = publish_thresholds(app, WORKSPACE, thresholds, lambda: datetime.now(UTC))
    print(f"thresholds version {thresholds.version} published in {args.database}"
          f" (ledger seq {record.seq})")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
