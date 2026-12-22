# 0053 — Strategy Lab brief: review and what it changes in AlgoVerify

Date: 2026-12-09. Status: accepted (owner, 9 Dec: "i agree with all your recommendations"). Brief: `docs/strategy-lab-brief.md`, the owner's, amended where marked "(0053)".

**Context.** The owner wrote a brief for Strategy Lab, a separate, owner-only project that generates strategies with Claude and uses AlgoVerify as its judge. The lab is not built in this repository. The AlgoVerify interface it asks for (brief, section 2) waits until the owner says so. Six points were raised in review; the owner accepted each recommendation.

**1. No separate three-standard-error floor.** Gate 06's deflated Sharpe with the lab-wide trial count already demands more once the count reaches a few hundred (the best of N noise trials sits near √(2 ln N) standard errors, about 3.7 at N = 1,000). Before L1, compute from gate 06's own function the smallest Sharpe the lab can pass at its planned trial count and history. A strategy's t-statistic is about its annual Sharpe times the square root of its years: on NQ's 13 development years, t = 3 alone needs a Sharpe near 0.83.

**2. Market orders fill at the next bar's open plus slippage, in AlgoVerify.** Today the NQ template and `engine/futures_reference.py` fill at the close of the bar that gave the signal, a price the strategy used to decide. A real order sent after that bar fills near the next bar's open, so paper fills would differ from the rerun on every trade (A4's reconciliation). Built before the live NQ version (A4 step 2, piece 4): template fill model, reference simulator, gate 01's cases, the A1 match on real NQ, and a ledger event marking the change so earlier trials are visibly on the old rule. Built 9 Dec: `0054-next-bar-open-fills.md`; gates 02 and 03 and the A2 fixtures changed with it.

**3. One data scheme for both projects, held by AlgoVerify, set before any real holdout read** (none has happened, so it costs nothing now). NQ: development to 30 Nov 2023 (unchanged); holdout for gate 09 from 1 Dec 2023 to 30 Nov 2025; time vault from 1 Dec 2025, in its own sealed store that gate 09 cannot read, plus all forward data (paper bars, later purchases) as it arrives. Holdout reads are limited to one per family and counted towards gate 09's significance. The time vault must also cover everything after the training cutoff of the model the lab uses; checked per model. Built as a new holdout-windows version and a vault store; not yet scheduled.

**4. Compute is measured before it is budgeted.** One full futures audit (gates 00 to 08) on synthetic data is timed. The 20 placebo series run at the quick screen, one research backtest each; placebo full audits only for candidates headed to gate 09. LEAN conversion is narrowed to the tested window (`docs/PROGRESS.md`, known limits).

**5. Multi-market runs and the factor regression (interface items 5 and 7) wait** until L1 shows the lab is worth automating; then they are built in AlgoVerify as proper features, not in the lab. L1 runs single-market specs.

**6. L1 is cheap and ends in a decision.** Every purchase is quoted first; no option chains until a card needs them; L1's exit adds the owner's decision, on the 20 hand-written cards, whether to build L2. IBKR data (the owner has broad subscriptions) serves live and forward data and the last two years of each contract as a cross-check; its API returns expired futures for only two years after expiry, so it cannot supply long history.

**Order of work in AlgoVerify.** A4 step 2 continues (piece 3, the broker connection); point 2 before piece 4; point 3 before any real gate 09 read; point 4's timing when Docker is next running. Points 1, 5 and 6 are the lab's, or later.
