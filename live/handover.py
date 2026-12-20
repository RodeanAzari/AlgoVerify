"""The hand-over program: a folder the owner runs on their own IB Gateway (A4 step 5;
decisions 0057, 0063).

    uv run python -m live.handover --database algoverify_owner --workspace <id> \\
        --trial <run id> --config <live config version> [--exit-config 1]

Refused unless the rule sheet is ready (decision 0062: every condition met), the live
config is one the owner set, the paper deployments ran under it, and the trading files
are byte for byte those the paper deployments recorded. Then it writes
``runs/live/handover/<trial>/program-<date>/``:

- ``handover/``: the trading files, copied with only their imports changed from
  ``live.`` (and the ledger's canonical JSON module) to ``handover.``, so nothing in it
  imports AlgoVerify; ``run.py`` starts ``handover/program.py``;
- ``plan.json``: the trial's parameters, a year's schedule from the exchange calendar,
  and the owner's limits from the live config;
- ``RULES.md`` (the rule sheet), ``requirements.txt`` (the tested versions) and
  ``MANIFEST.json`` (each file's SHA-256 and its source's).

AlgoVerify never runs the folder against a real-money account (rule 16). It holds
strategy content: it stays on this machine (rule 9). Nothing goes to the ledger.
"""

import argparse
import json
import re
import shutil
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import Engine

from live.config import LiveConfig, load_live_config
from live.exit_check import ExitConfig, load_exit_config, trial_spec
from live.exit_check import trial_run as load_trial
from live.program import PLAN, ProgramPlan, plan_json
from live.reconcile import RefusedError
from live.rule_sheet import Paper, rule_sheet
from live.run import LIVE, ROOT, live_code_hash, opening_range
from pipeline.ledger.canonical import sha256_hex
from pipeline.spec.schema import Spec

NY = ZoneInfo("America/New_York")
PACKAGE = "handover"
SCHEDULE_DAYS = 365
CANONICAL = LIVE.parent / "pipeline" / "ledger" / "canonical.py"
# The files the program runs, from live/ (canonical.py comes from the ledger).
COPIED = ("bars.py", "broker.py", "config.py", "guard.py", "ibkr.py", "nq_opening_range.py",
          "program.py", "record.py", "runner.py", "stop.py")  # fmt: skip
REQUIREMENTS = ("ib_async", "pydantic")
_IMPORT = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_][\w.]*)", re.MULTILINE)
_OURS = {"live", "pipeline", "engine", "ai", "api", "tests"}
RUN_PY = f'''"""Start the hand-over program. See RULES.md and {PACKAGE}/program.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # this folder, wherever it is run from

from {PACKAGE}.program import main  # noqa: E402

raise SystemExit(main())
'''


def rewrite(source: str) -> str:
    """The file with ``live.`` and the canonical JSON module imported from the package.
    Raises RefusedError if anything else of AlgoVerify's is still imported."""
    out = source.replace("from live.", f"from {PACKAGE}.")
    out = out.replace("from pipeline.ledger.canonical import", f"from {PACKAGE}.canonical import")
    left = {m.split(".")[0] for m in _IMPORT.findall(out)} & _OURS
    if left:
        raise RefusedError(f"a copied file still imports {', '.join(sorted(left))}")
    return out


def checks(paper: Paper, config: LiveConfig, current_code: str) -> list[str]:
    """Why the program cannot be built from this paper record and live config."""
    missing: list[str] = []
    if not config.risk_set_by_owner:
        missing.append(f"live config {config.version}'s limits were not set by the owner")
    if config.version not in paper.limits:
        missing.append(f"no paper deployment of the trial ran under live config {config.version}")
    if paper.live_code != [current_code]:
        missing.append("the trading files differ from those the paper deployments ran")
    return missing


def write_program(folder: Path, plan: ProgramPlan, rules: str) -> Path:
    """Write the folder (it must not exist). Returns the manifest's path."""
    package = folder / PACKAGE
    package.mkdir(parents=True)
    sources = {f"{PACKAGE}/{name}": LIVE / name for name in COPIED}
    sources[f"{PACKAGE}/canonical.py"] = CANONICAL
    manifest: dict[str, dict[str, str]] = {}
    for served, source in sorted(sources.items()):
        text = rewrite(source.read_text())
        (folder / served).write_text(text)
        manifest[served] = {"sha256": sha256_hex(text.encode()),
                            "source": str(source.relative_to(LIVE.parent)),
                            "source_sha256": sha256_hex(source.read_bytes())}  # fmt: skip
    written = {
        f"{PACKAGE}/__init__.py": "",
        "run.py": RUN_PY,
        PLAN: json.dumps(plan_json(plan), indent=1) + "\n",
        "RULES.md": rules,
        "requirements.txt": "".join(f"{p}=={version(p)}\n" for p in REQUIREMENTS),
    }
    for served, text in written.items():
        (folder / served).write_text(text)
        manifest[served] = {"sha256": sha256_hex(text.encode())}
    path = folder / "MANIFEST.json"
    path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return path


def handover(
    db: Engine, workspace_id: str, trial_id: str, *, spec: Spec, exit_config: ExitConfig,
    config: LiveConfig, root: Path = ROOT, clock: Callable[[], datetime],
) -> Path:  # fmt: skip
    """Check everything, then write the program's folder. Returns the folder."""
    sheet = rule_sheet(db, workspace_id, trial_id, spec=spec, exit_config=exit_config,
                       draft=False, root=root, clock=clock)  # fmt: skip
    missing = checks(sheet.paper, config, live_code_hash())
    if missing:
        raise RefusedError("cannot build the program: " + "; ".join(missing))
    run = load_trial(db, workspace_id, trial_id)
    now = clock()
    today = now.astimezone(NY).date()
    strategy, market = opening_range(spec, today, SCHEDULE_DAYS)
    minutes = int(run.parameters["range_minutes"])
    if minutes != int(spec.parameters["range_minutes"].value):
        raise RefusedError("the trial's range_minutes differs from the strategy's")
    plan = ProgramPlan(
        strategy_id=run.strategy_id, trial=trial_id, root=market.root, tick=market.tick,
        multiplier=market.multiplier, range_minutes=minutes, risk=config.risk,
        held=strategy.held, skip=strategy.skip,
        start=min(strategy.held), end=max(strategy.held),
    )  # fmt: skip
    folder = root / "handover" / trial_id / f"program-{now.astimezone(UTC):%Y%m%dT%H%M%SZ}"
    try:
        write_program(folder, plan, sheet.path.read_text())
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # never leave half a program
        raise
    return folder


def main(argv: Sequence[str] | None = None) -> int:
    from pipeline.futures_trial import local_engines

    parser = argparse.ArgumentParser(prog="live.handover", description=__doc__.split("\n")[0])
    parser.add_argument("--database", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--trial", required=True)
    parser.add_argument("--config", type=int, required=True, help="the live config version")
    parser.add_argument("--exit-config", type=int, default=1)
    args = parser.parse_args(argv)
    _, app = local_engines(args.database)
    try:
        spec = trial_spec(app, args.workspace, args.trial)
        folder = handover(app, args.workspace, args.trial, spec=spec,
                          exit_config=load_exit_config(args.exit_config),
                          config=load_live_config(args.config),
                          clock=lambda: datetime.now(UTC))  # fmt: skip
    except (RefusedError, LookupError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(f"program: {folder}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
