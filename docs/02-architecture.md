# Architecture

## The path a strategy takes

```
intake -> spec -> owner approval -> ledger: trial_started -> build -> fidelity checks
       -> gates 00..08 -> gate 09 (holdout lock opens once) -> gate 10 -> gate 11
       -> report                          every step writes to the ledger
```

A revision never loops back quietly. It goes through the ledger and re-enters at the spec as a new, counted trial.

Reused: the LEAN engine and vendor data. Built here: intake and spec, fidelity checks, gates, ledger, holdout lock, the web app.

## Services

| Service | Job | Notes |
|---|---|---|
| `web` | Next.js app: public pages and the signed-in app | Talks only to `api`. Holds no secrets beyond its session. |
| `api` | FastAPI: auth, workspaces, billing, uploads, enqueueing, reads, the agent connection (MCP) | Never executes customer code. Never reads market data files. |
| `worker` | Pulls jobs, prepares inputs, launches sandboxes, ingests outputs | The only service that can start a sandbox. |
| `sandbox` | One container per run: LEAN plus the strategy | No network. Read-only data. Destroyed after the run. |
| `holdout-runner` | A separate worker that alone can mount holdout data | Runs gate 09 only. Separate credentials. |
| `postgres` | All relational data, the job queue, the ledger | Row-level security on tenant tables. |
| object storage | Uploads, specs, code, run outputs, report snapshots | Encrypted. Keys are per workspace prefix. |

The trade-log path uses `web`, `api`, `worker` and `postgres` only. It needs no sandbox, because it executes no customer code, and no vendor data.

## Data model

Every tenant table carries `workspace_id` and has a row-level security policy.

| Table | Holds | Notes |
|---|---|---|
| `users`, `workspaces`, `memberships` | Accounts and teams | A user may belong to several workspaces. |
| `plans`, `entitlements`, `usage` | What a workspace may do and has used | Derived from Stripe state; enforced server-side. |
| `ai_usage` | One row per model call: build, model, token counts, provider cost in dollars | No prompt or completion text. Feeds the allowance and any extra-usage bill. |
| `prop_rulesets` | Versioned prop-firm rule sets, each with its source page and the date read | Immutable once published, like thresholds. |
| `strategies` | A named family of trials | The unit the trial count and holdout belong to. |
| `specs` | Structured strategy definitions, versioned | Content in object storage; the row holds a hash and a pointer. |
| `trials` | One attempt: spec version, parameters, source | Created only together with a `trial_started` ledger record. |
| `runs` | Execution of a trial: the eight reproducibility inputs | Reproducible from its recorded inputs. Status comes from the ledger. Holds parameters too while one trial is one run (`decisions/0008-run-logging.md`). |
| `gate_results` | One row per gate per run: value, mark, result, details | Result is `pass`, `fail`, `error`, `reported`, `not_run` or `not_applicable`. Written with the `gate_result` ledger records and `run_finished`, all or nothing (`decisions/0012-gate-results.md`). |
| `trial_sharpes` | Per-period Sharpe and return count of every completed run | Null Sharpe when undefined. Feeds gate 06's variance across trials, rejected trials included. Written with `run_finished`, all or nothing (`decisions/0015-trial-history-for-gate-06.md`). |
| `ledger` | Append-only, hash-chained event log | Insert and select only. See `03-validation-pipeline.md`. |
| `thresholds` | Published threshold versions | Immutable once published. |
| `data_snapshots` | Which data, as of when, with what adjustments | A run pins one snapshot. |
| `reports` | Public verified reports: frozen snapshot plus forward record | The publisher cannot edit the numbers. |
| `monitors`, `monitor_observations` | Live monitoring and its readings | Broker credentials live in a secrets store, not here. |
| `reconciliations` | A rerun of an unchanged build over live dates, with the trade-by-trade comparison against broker fills | Not a trial. Refused if the code hash differs from the monitored run. |
| `uploads` | Trade logs and papers | Scanned and parsed in the worker. |

## Jobs

- A Postgres-backed queue, so there is one datastore to run and back up.
- A run is a chain of gate jobs. Each gate is idempotent: re-running it with the same inputs gives the same result and writes nothing twice.
- A run can resume after a worker crash from the last finished gate.
- Run usage is metered when the `trial_started` record is written, not when the run finishes.
- AI usage is metered per model call. Calls in a build that ends in a system error are credited back. Billing never changes the trial count.
- Jobs carry IDs, never content. The worker loads content with the workspace's scope.

## Reproducibility

Every run records: spec hash, code hash, parameters, random seed, data snapshot ID, engine version, pipeline version and thresholds version. Re-running with the same eight values must reproduce every gate value within the documented tolerance. Add a test that does this for a fixed strategy. The record is a `runs` row inserted with the `trial_started` ledger record, whose payload hash covers it (`decisions/0008-run-logging.md`).

## Engines

- **Primary:** LEAN in Docker, driven by a generated project folder and a config file. Image pinned by digest, data format, sandbox flags and the known-answer test are in `decisions/0007-lean-engine-and-exit-gate.md`.
- **Second engine (gate 10):** independent of LEAN's fill and calendar logic. Which one is an open decision. It only needs to cover daily US equities at first.
- Headline statistics are never taken from an engine's own report. The pipeline recomputes them from the equity curve and trade list.

## Data

- Phase 1 and 2 use the owner's personal-use data for the owner's own research.
- No customer may see output derived from vendor data until a commercial licence covers it (phase 5). The trade-log path is exempt because it uses only the customer's data.
- Keep as-traded and adjusted prices separately. Signals computed on split-adjusted prices see the future.
- Snapshots store as-traded prices and corporate actions only; adjusted prices are derived on demand. The format, for synthetic and vendor data alike, is in `decisions/0006-data-snapshot-format.md`.
- The universe includes delisted names, with point-in-time index membership.
- The holdout slice is cut by date, stored in a separate bucket, and never downloaded to a developer machine.

## Environments

`local`, `staging`, `production`. Staging uses synthetic data and test Stripe keys. Production data is never copied down. Infrastructure is defined in code under `infra/`.

## Decision records

Put a short file in `docs/decisions/NNNN-title.md` for any choice that is costly to reverse: context, the options, the choice, the consequences. Ten lines is enough.
