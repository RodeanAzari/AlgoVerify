# 0011 — Free market data while building; Norgate before going public

Date: 2026-11-27. Status: accepted (owner). Amends decision 0004 and `08-roadmap.md` phase 1 ("real survivorship-free data is bought at the start of phase 2").

**Context.** Phase 2 has the owner using the pipeline on real data. Survivorship-free data with point-in-time index membership costs money; the cheapest suitable option found is Norgate Platinum, US$346.50 for 6 months or US$630 a year, personal use only, read on 2026-11-27. The owner spends nothing until a cost is unavoidable.

**Choice.** While building, use free sources (Yahoo Finance, Stooq) for runs on real data. Buy Norgate Platinum when the product is about to go public. Start with its free 3-week trial to build the Windows export, and check its licence on using exported snapshots after a subscription lapses.

**Consequences.**
- Free sources have no delisted names and no historical index membership. Every result on them has survivorship bias and overstates performance. Such results are for checking that the pipeline runs on real-shaped data, never for judging a strategy or for the audit library. Snapshots from these sources say so in their `source` field, and any report from them must say so too.
- Correctness of the gates is tested on synthetic data, where the truth is known (decision 0004). Free data does not replace that.
- The audit library (`08-roadmap.md` phase 2) is run on Norgate data. Results kept from free data are rerun.
- Licence: these sources are for the owner's own use only. Nothing derived from them is ever shown to a customer or published (`09-compliance-and-copy.md`, CLAUDE.md rule 14). Check each source's terms before the adapter is built.
- Free data usually comes split-adjusted. The snapshot format stores as-traded prices plus corporate actions (decision 0006), so the adapter must reverse the adjustment from the split history and test it on a known split.
