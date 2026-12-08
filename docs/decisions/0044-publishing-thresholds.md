# 0044 — Publishing a thresholds version is a ledger event

Date: 2026-12-08. Status: accepted (owner, 8 Dec: A3 plan step 1, "go with your suggestions"). Code: `pipeline/gates/publishing.py`, migration `0009_threshold_change_once.py`, calls in `pipeline/runs.py` (`run_trial`, `run_exploration`, `run_sweep`).

**Why.** CLAUDE.md rule 3 says a threshold change is itself a ledger event, and docs/03 says published versions are immutable. Until now nothing wrote `threshold_change` and nothing stopped a published file being edited. Gate 09 (A3) is the first step that can give a real verdict, so the marks it is judged by must be on the record first.

**Decision.**
- A version is published in two steps. The owner marks its file `published: true` with `published_at`, in a commit. Then `publish_thresholds` writes `threshold_change` to a workspace's ledger, with `thresholds_version` set to the version and a payload hash over the version's whole parsed content (`{"version", "thresholds"}`, canonical JSON).
- A draft can't be published. A version is published at most once per workspace. The code refuses a second publish, and the database also refuses one through a unique index on `(workspace_id, thresholds_version)` for `threshold_change`, plus a check that the event names a version.
- Every run that records thresholds (gated trials, research runs, sweeps) calls `require_published` in the transaction that records it. A draft passes; its runs say `<n>-draft`. A published version passes only if this workspace's ledger has its `threshold_change` and the content still hashes the same. Otherwise the run is refused before anything is recorded. Another workspace's publication doesn't count.
- Versions 1 and 2 stay drafts. The version first published will be the one that adds gate 09's mark (A3 step 4), so marks aren't published and then immediately replaced. The command to publish comes with it.

**Verification** (`tests/integration/test_threshold_publishing.py`, plus one refusal test each in `test_runs.py`, `test_research.py` and `test_sweep.py`): the event commits to the content and the chain verifies; any changed mark changes the hash; a draft is refused; a second publish is refused by the code and, when written directly, by the database; another workspace may publish the same version; a published version unknown to this ledger, or changed since, refuses a trial, a research run and a sweep, with nothing recorded and no backtest run. Eight planted bugs were each caught: the draft check inverted, the hash comparison removed, a draft allowed to publish, the duplicate check removed, each of the three run-time calls removed, and the unique index made non-unique.

`tests/integration/test_ledger_store.py`'s every-event-kind test now gives `threshold_change` a version. The new check requires one, and the test was right before it.
