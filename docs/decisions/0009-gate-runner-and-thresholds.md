# 0009 — Gate runner and thresholds config format

Date: 2026-11-27. Status: accepted (technical). Code: `pipeline/gates/runner.py`, `pipeline/gates/thresholds.py`, `pipeline/gates/thresholds/1.json`.

**Context.** Phase 2 runs gates 00 to 08 driven by the thresholds config (`08-roadmap.md`). Rules 3, 4 and 5 of `CLAUDE.md` must hold in one place, not in each gate. `docs/03` showed the config as YAML with float marks, but floats cannot be hashed (decision 0001), and the spec is JSON only (decision 0002).

**Choices.**
- **Format.** One JSON file per version, `<version>.json`, parsed strictly: marks are decimal strings matching `-?digits[.digits]`, with no exponent, NaN or Infinity; a mark written as a JSON number is refused. Each gate is `{statistic, op, mark}`, with `op` one of `>=`, `>`, `<=`, `<`, or `report`, which takes no mark. No YAML dependency.
- **Draft versus published.** `published` with `published_at`, or neither. A run records `thresholds_version` as `"N"` or `"N-draft"`. Version 1 holds the illustrative marks from `docs/03` and is a draft until the owner sets real marks (`docs/10`). Publishing, and its `threshold_change` ledger event, are built when that happens.
- **Measure, then judge.** A gate is a callable returning `Measurement(statistic, value, details)`. The runner looks up the threshold and decides the outcome, so a gate cannot contain a pass mark. The measured statistic name must match the config's; a mismatch is an error.
- **Error, never pass.** An exception (recorded by type only, rule 9), a missing threshold, or a non-finite or missing value is `error`, and an error stops the run in both modes. The verdict is the first `fail` or `error`.
- **Modes.** Standard stops at the first failure; later gates are `not_run`. Diagnostic continues through 08 and marks gates that ran after the failure `after_rejection`; given any gate after 08 it raises, so it cannot open the holdout. A gate the spec declares not applicable is `not_applicable` and never runs.
- Values are `Decimal`. Gates that compute in float64 (`07-coding-standards.md`) convert at the boundary.

**Consequences.** Gates are plain functions over whatever inputs they close over; their inputs are defined as each gate is built. Writing `gate_result` records to the ledger, and the `gate_results` table, come next.
