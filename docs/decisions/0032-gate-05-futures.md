# 0032 — Gate 05: grid integer rule, purged blocks, walk-forward

Date: 2026-12-02. Status: accepted (owner, 2 Dec). Code: `pipeline/gates/grid.py`. Mark: decision 0010 (PBO <= 0.3), unchanged.

**Grid integer rule (owner: fix it).** Decision 0017 made a parameter integer when both range ends are integers. The spec stores 2.0 as 2, so a decimal parameter declared as [1, 2.0] with value 1.5 was gridded as {1, 2}. A parameter is now integer only when its value and both range ends are integers, the rule gate 04 uses (0031). This changes gate 05's grid, and so its verdicts, only for specs in that case.

**Verification.** `tests/pipeline/gates/test_grid.py`: a value of 1.5 over [1, 2.0] gives the decimal grid 1, 1.5, 2; the test fails under the old rule.
