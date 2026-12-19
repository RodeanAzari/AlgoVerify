"""Where the local viewer reads from (docs/12, "Results viewer"; decision 0039).

Track A has one user and one workspace, so the API takes its workspace from config, never
from a request. The defaults are the sample database and the sample results bucket;
``make api-owner`` points it at the owner's (``pipeline/owner_db.py``). Credentials come
from the environment; the defaults are the local-only ones in ``infra/docker-compose.yml``.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from pipeline.futures_trial import (
    S3_ENDPOINT,
    S3_KEY,
    S3_SECRET,
    SAMPLE_DATABASE,
    SAMPLE_OUTPUTS_BUCKET,
    THRESHOLDS_VERSION,
    WORKSPACE,
)
from pipeline.progress import progress_dir

DATA = Path.home() / "algoverify-data"
DEFAULT_SNAPSHOTS = os.pathsep.join(str(DATA / f) for f in ("snapshots", "samples"))
_SAMPLE_URL = f"postgresql+psycopg://algoverify_app@127.0.0.1:54329/{SAMPLE_DATABASE}"


@dataclass(frozen=True)
class Settings:
    database_url: str  # the app role: SELECT and INSERT only, row-level security
    workspace_id: str
    s3_endpoint: str
    s3_key: str
    s3_secret: str
    outputs_bucket: str
    thresholds_version: int  # gate 06's mark for the bar the next trial must reach
    # Folders holding snapshots, one level down, for runs' price charts (decision 0066).
    snapshot_roots: tuple[Path, ...] = ()
    # Where trial commands write each run's progress (decision 0068).
    progress_dir: Path | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        return cls(
            database_url=env("ALGOVERIFY_VIEWER_DATABASE_URL", _SAMPLE_URL),
            workspace_id=env("ALGOVERIFY_VIEWER_WORKSPACE", WORKSPACE),
            s3_endpoint=S3_ENDPOINT,
            s3_key=S3_KEY,
            s3_secret=S3_SECRET,
            outputs_bucket=env("ALGOVERIFY_VIEWER_OUTPUTS_BUCKET", SAMPLE_OUTPUTS_BUCKET),
            thresholds_version=int(env("ALGOVERIFY_VIEWER_THRESHOLDS", str(THRESHOLDS_VERSION))),
            snapshot_roots=tuple(
                Path(p).expanduser()
                for p in env("ALGOVERIFY_VIEWER_SNAPSHOTS", DEFAULT_SNAPSHOTS).split(os.pathsep)
                if p
            ),
            progress_dir=progress_dir(),
        )
