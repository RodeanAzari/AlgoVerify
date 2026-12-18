# 0063 — The hand-over program

Date: 2026-12-18. Status: accepted (owner, 18 Dec: limits baked in at hand-over; keep the guard, the event record and the kill file, no Windows alert; paper or live, a live account confirmed by typing its id; a folder). A4 step 5, the second half of the hand-over (`0057-paper-only.md`).

**What it is.** A folder the owner runs on their own IB Gateway, on their paper or live account. AlgoVerify builds it and never runs it against a real-money account (rule 16): `live/run.py` still refuses any non-paper account.

**Building it.** `make handover TRIAL=<run id> CONFIG=<live config version>` (`python -m live.handover`). Refused unless:

1. the rule sheet is ready (every condition of 0062; the sheet is written and copied in as `RULES.md`);
2. the live config's limits were set by the owner (`risk_set_by_owner`), and at least one counted paper deployment ran under that version, so the program's limits are ones paper trading ran;
3. `live_code_hash()` of the trading files today equals the one every counted paper deployment recorded: the program is the code that paper traded.

It writes `runs/live/handover/<trial>/program-<UTC time>/`, never over an existing folder, and removes a half-written one. Nothing goes to the ledger.

**The folder.**

- `handover/`: `bars.py`, `broker.py`, `config.py`, `guard.py`, `ibkr.py`, `nq_opening_range.py`, `program.py`, `record.py`, `runner.py`, `stop.py` from `live/`, and `canonical.py` from the ledger, each with only its import lines changed (`from live.` and the canonical module to `from handover.`). Any other AlgoVerify import left is refused.
- `plan.json`: strategy id, trial, root, tick, multiplier, `range_minutes` (the trial's, checked against the strategy's), the owner's limits, and the schedule (contract per session and early closes to skip) for 365 days from the build, from the exchange calendar as the paper runner builds it. Baking the schedule in keeps pandas, exchange_calendars and the pipeline out of the folder.
- `run.py`, `requirements.txt` (`ib_async` and `pydantic` at the versions tested), `MANIFEST.json` (each file's SHA-256, and for copies the source path and its SHA-256).

**Running it** (`handover/program.py`). `python run.py [--port 4001] [--check]`. Refuses: a plan it cannot read or whose schedule does not fit its dates; a date before the schedule or within 14 days of its end (build again); a `KILL` file present. A paper login (all accounts DU...) starts at once. A live login must be a single account and starts only after the owner types its id; a mixed or multi-account login is refused. Then the same runner, guard and strategy as paper trading run, recording to `runs/<start>-<paper|live>/events.jsonl`; a `KILL` file (empty or a UTC time) stops it, cancels orders and flattens. Alerts go to stderr.

**Not covered.** `config.py` (the limits' type) and `program.py` are not in the paper deployments' hash, since paper runs do not run `program.py`; their copies are tested here and named in the manifest. The program does not reconcile itself; its record has the paper record's format, so `live/reconcile.py` could read it if the owner asks.

**Tested.** The program against the fake broker on two synthetic weeks across a roll: the same fills and the same record as the paper runner, but for order references; risk limits from the plan; the kill file mid-run; refusals for each date, account and plan case. The folder: built, every file matching its manifest and its source rewritten; imported in a fresh isolated interpreter with only the folder on its path, loading nothing of AlgoVerify's (nor sqlalchemy or pandas); `run.py --check` from another directory; a stale schedule refused. The build refusals each alone, and an unready trial refused through the ledger. Eighteen planted bugs were each caught. A year's real NQ schedule from 18 Dec 2026 builds (258 sessions, five contract months). Not run: against IB Gateway, on any account.
