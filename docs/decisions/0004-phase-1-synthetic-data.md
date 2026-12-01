# 0004 — Phase 1 runs on synthetic data; vendor purchase deferred

Date: 2026-11-26. Status: accepted (owner). Replaces the phase 1 default in `10-open-decisions.md` ("Norgate daily US equities, personal use").

**Context.** Norgate's updater and Python package run only on Windows; the pipeline runs in WSL and Docker. The tier with delisted names and point-in-time index membership (Platinum) costs about US$630 a year. Phase 1's exit gate is that a hand-coded textbook strategy behaves as expected.

**Options.** (a) Buy Norgate now and export frozen snapshots from Windows. (b) A live link from WSL to a Windows data service. (c) Build phase 1 on synthetic data and choose a vendor later.

**Choice.** (c). The data adapters, snapshot format and LEAN integration are built and tested against generated price series that deliberately contain delistings, splits, dividends and index membership changes. A strategy's expected behaviour on that data is known in advance, which makes the exit gate a hand-checkable test.

**Consequences.**
- Real data is still needed before phase 2, where the owner uses the pipeline for real research. The vendor choice stays open in `10-open-decisions.md`.
- `docs/08-roadmap.md` now says phase 1 runs on synthetic data and real data is bought at the start of phase 2. The owner prefers the cheapest tier that covers delistings and index membership (Norgate Platinum, from 1990) and no spending before it is needed.
- The adapter must not assume Norgate's format. Real vendor data enters through the same snapshot format as the synthetic data.
- Synthetic data is generated from a seeded generator, so it may be committed as test fixtures without breaking the rule that no vendor data is in the repo.
