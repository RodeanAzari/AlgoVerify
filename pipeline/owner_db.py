"""The owner's ledger database and results bucket (Track A, phase A2; owner, 4 Dec).

``make owner-db`` creates and migrates ``algoverify_owner`` in the local Postgres and the
``algoverify-owner-outputs`` bucket in local MinIO, if they do not exist, then checks the
ledger chain. It is safe to run again: it never deletes or rewrites anything. Synthetic
samples and the exit harness use their own databases, so this ledger holds only the
owner's real trials. ``make api-owner`` points the viewer at it.
"""

from collections.abc import Sequence

from pipeline.futures_trial import WORKSPACE, local_engines, local_outputs
from pipeline.ledger.chain import verify_chain
from pipeline.ledger.store import load_chain, set_workspace

OWNER_DATABASE = "algoverify_owner"
OWNER_OUTPUTS_BUCKET = "algoverify-owner-outputs"


def main(argv: Sequence[str] | None = None) -> int:
    _, app = local_engines(OWNER_DATABASE)
    local_outputs(OWNER_OUTPUTS_BUCKET)
    with app.begin() as conn:
        set_workspace(conn, WORKSPACE)
        records = load_chain(conn, WORKSPACE)
    ok = verify_chain(records).ok
    print(f"database {OWNER_DATABASE} migrated; bucket {OWNER_OUTPUTS_BUCKET} ready")
    print(f"workspace {WORKSPACE}: {len(records)} ledger records")
    print(f"{'ok  ' if ok else 'FAIL'} ledger chain verifies")
    print("the Docker volume `pgdata` holds this ledger: `docker compose down -v` deletes it")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
