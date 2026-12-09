# 0051 — Deployment controls: the risk guard, the kill switch and deployment records

Date: 2026-12-08. Status: accepted (owner, 8 Dec: the A4 plan, "go for it"). Phase A4, step 1. Code: `live/` (`lean/algoverify_guard.py`, `deploy.py`, `config.py`, `ledger.py`, `simulated.py`, `kill.py`), migration `0011_deployments.py`. Tests: `tests/live/`, `tests/integration/test_live_ledger.py`, `tests/integration/test_live_simulated.py` (LEAN).

**Where it lives.** Everything is in `live/`, which nothing in `api/`, `pipeline/`, `engine/` or `ai/` imports: `tests/live/test_isolation.py` reads every import in those folders, including ones inside functions and `import_module("live...")`. `live/` imports from `pipeline/` and `engine/`, never the reverse. The ledger's new kinds sit in `pipeline/ledger/chain.py` and the migration, as names only.

**The guard runs inside LEAN, in front of the strategy.** `build_algorithm` copies the strategy unchanged (`main.py` becomes `algoverify_strategy.py`), adds the guard, and writes a fixed `main.py` whose `Strategy` subclasses the strategy's:
- Before the strategy's `initialize`, it sets a brokerage model whose `can_submit_order` asks the guard first. LEAN calls this before sending any order anywhere, so the strategy's code cannot go around it. It must come first: set afterwards, LEAN replaced the fee and fill models the strategy had put on its contracts (found by running it: fills lost their slippage and commission). A strategy that tries to set its own brokerage model is refused.
- Its `on_data` lets the guard check the session's loss and the kill switch before the strategy sees each slice.
- The ledger records the strategy's own code hash, as a trial does, and the guard's hash beside it.

**Rules, checked before every order** (docs/12):
- Refused if it would take the contract's position beyond `max_position`, counting orders still open, or if `max_open_orders` are already open.
- An order that only reduces the position, counting open orders, is always allowed, so the guard can flatten.
- Daily loss: total portfolio value at the session's first slice (CME, 18:00 New York) minus now. At `max_daily_loss` or more, the guard stops.
- Stopping, for a breach or the kill switch: cancel open orders, close every position at market, refuse anything that does not reduce, stop calling the strategy, and quit once flat. The reason is the runtime statistic `guard`.
- A refusal reaches the broker as nothing: LEAN marks the order invalid with the guard's reason, which names a limit and never strategy content.

**Config.** `live/config/<n>.json`, versioned like thresholds: the limits (whole contracts, dollars, orders), the paper period (30 trading days, docs/10) and `risk_set_by_owner`. Version 1 holds placeholders (1 contract, $1,000 a day, 2 open orders) with `risk_set_by_owner: false`. Those are for paper only; nothing goes live until the owner sets real limits in a new version. A strategy's parameters may not name the guard's limits.

**Records.** Migration 0011 adds four kinds: `deployment_started` (written and committed before the deployment runs, rule 1), `deployment_stopped` (finished, risk breach, kill switch, error or cancelled), `kill_switch`, and `live_override` (kind only; written when going live is built). The database refuses a deployment record without strategy, deployment id and code, and a second start or stop of one deployment. Each payload is kept readable in `live_events` (insert and select only, row-level security), keyed by the record's place in the chain. It has no foreign key to `ledger`, because one changed how the ledger's TRUNCATE guard fails (the ledger tests caught it). Deployments are not trials and do not change trial counts.

**Kill switch.** `uv run python -m live.kill --database <db> --workspace <id>`:
1. It writes the time now into `control/kill` of every deployment marked running under `runs/live/`, written to a temporary file and renamed into place. The control folder is mounted read-only at `/Control`, and the guard stops once its clock reaches that time. A kill file it cannot read stops it at once.
2. It records `kill_switch`, naming the deployments reached. The files come first: stopping matters more than the record, and a failed record is reported loudly.
3. It waits up to 3 minutes for each deployment to stop. Any still running has its container stopped, and the command says its positions may still be open at the broker.

On LEAN's simulated broker the kill time is a time in the data; live, the clock is now. docs/12 asks for the kill switch to be tested in paper before any live run; that is A4 step 2.

**Tested in LEAN** (the simulated broker, hand-shaped prices in gate 01's case format, each trade worked out by hand):
- With the guard in front and loose limits, the template makes exactly gate 01's case-1 trades.
- A $200 limit: a loss of $197.25 at 11:48 does nothing. $202.25 at 11:49 sells at 16992.00, the strategy's 15:45 exit never comes, and the stop is recorded as `risk_breach`.
- The kill command, sent for 11:00 New York, sells at 17001.75 and records `kill_switch` and then the stop.
- Orders beyond one contract or two open orders are refused with their reasons, and a reducing order is allowed.
- A strategy that fails is recorded as stopped with an error, and its running mark is cleared.

**Planted bugs, each caught:**
- In the guard (8): model set after the strategy's initialize; kill at `>` not `>=`; open orders ignored when deciding what reduces; no exemption for reducing orders; open-order count off by one; loss sign flipped; position limit off by one; stopping without closing positions.
- In the host code (7): kill reaching stopped deployments; kill time not in UTC; stop payload without its reason; payload hashed differently from what is stored; risk parameters passed through from the strategy; running mark left after an error; a zero limit allowed.

**Limits.**
- One session per test. Where the session boundary falls (18:00 New York) is not tested across days.
- A loss at exactly the limit cannot be made with these costs, so `>=` against `>` is untested.
- While stopping, the guard cancels and resubmits its closing orders on each slice until flat. Against a real broker, a closing order still pending gets resubmitted every minute. Step 2 must check this against IBKR paper.
- Partial fills are refused as an engine error for now.
- The guard runs in the algorithm's process. A crash of LEAN itself leaves positions as they are; the kill command's container stop says so.
