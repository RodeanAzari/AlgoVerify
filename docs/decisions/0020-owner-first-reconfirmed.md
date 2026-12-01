# 0020 — Earlier decisions under the owner-first build

Date: 2026-12-01. Status: accepted (owner). Context: the Track A handoff (`12-owner-first.md`) was written from a copy of `docs/` older than decisions 0001 to 0019, and reopened some of them.

**Choices (owner).**
- Decisions 0001 to 0019 stay in force and their records are kept.
- The 27 November decisions stand: pass marks for gates 00 to 08 (0010), 252 periods and zero risk-free rate (0013), and spending nothing until a cost is unavoidable.
- Gate 05's configuration grid (0017), and later gate 04's neighbours, stay exempt from the trial count as `robustness_run` records. "Nothing uncounted" applies to research runs and the owner's own sweeps, which choose parameters; the grid tests a trial that has already been chosen.

**Still to build (A2).** A rerun with the same code hash, parameters and data snapshot does not count again (`03-validation-pipeline.md`). `run_trial` still counts every run, as decision 0008 set; that changes when research mode is built.

**Data.** Track A starts with intraday futures (`12-owner-first.md`). Decision 0011 still governs daily US stocks, which are not needed at the start.
