# 0046 — One holdout read per strategy, recorded first

Date: 2026-12-08. Status: accepted (owner, 8 Dec: A3 plan step 3; one read per strategy id and per code hash). Code: `pipeline/holdout_read.py` (`open_holdout`), migration `0010_holdout_read_once.py`.

**Why.** CLAUDE.md rule 6 and docs/03: holdout data is read only by gate 09, once per strategy, and each read is a ledger event written before the data is mounted. The holdout is worth something only while it is unseen, so only a strategy that cleared every earlier gate may spend it.

**Decision.**
- `open_holdout(db, workspace_id, run_id, holdout, clock)` writes `holdout_read` and commits it before returning a `HoldoutRead`. Gate 09's runner (step 4) will need that object to read the holdout store (0045).
- The record names the strategy, trial number, run, spec, code, data snapshot, thresholds version, engine and seed. Its payload is `{run_id, root, holdout_start, windows_version}`, all of which can be recomputed from the run and the config.
- A read is refused, with nothing written, unless every one of these holds:
  - The run is a standard gated trial. A diagnostic run never opens the holdout (rule 4), and research runs don't either.
  - The run completed.
  - It was judged by a published thresholds version. A draft verdict isn't real, and a run on a published version is recorded only if its ledger published that version (0044).
  - Each of gates 00 to 08 has a result, and every one is `pass` or `reported`. A missing result, `not_applicable` or `not_run` doesn't count as cleared, as docs/03 says.
  - The run's data ended before its root's holdout start, under the windows given.
  - Neither its strategy id nor its code hash has read the holdout in this workspace.
- The database enforces the last rule too. A `holdout_read` must name its strategy, run and code. Unique indexes on (workspace, strategy) and (workspace, code hash) refuse a second read, so two reads started at once can't both commit.

**Consequence for real strategies.** Futures trials have no gate 01 yet. Gate 01, a second independent build, is open for hand-written strategies and waits for the owner. So no real futures trial can read the holdout until gate 01 is built or the owner decides how it applies to hand-written strategies. That is what docs/03 says; it is raised with the owner, not worked around.

**Verification** (`tests/integration/test_holdout_read.py`, 13 tests):
- A cleared trial reads once. The record is committed before `open_holdout` returns, its fields and payload hash are as above, and the chain verifies.
- The same strategy with new code, and the same code under a new strategy id, are refused. A different strategy with different code reads.
- The database refuses a second read by strategy or by code, and a read that doesn't name its trial; another workspace is separate.
- A read is refused for each of these: gate 01 missing, gate 05 error (later gates `not_run`), gate 07 not applicable, a diagnostic run, draft marks, an engine crash, a research run, a root with no window, data reaching the start, and another workspace's run. Each refusal writes nothing and spends nothing; a cleared trial of the same strategy still reads afterwards.
- The boundary is exact.
- Ten planted bugs were each caught: the mode, status, draft, window and boundary checks removed or loosened; `not_applicable` counted as cleared; missing gates ignored; the code-hash check dropped; and each unique index made non-unique.

`tests/integration/test_ledger_store.py`'s every-event-kind test now gives `holdout_read` a run and code. The new check requires them, and the test was right before it.
