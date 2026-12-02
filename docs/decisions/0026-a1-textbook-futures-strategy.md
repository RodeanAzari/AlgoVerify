# 0026 — A1 exit strategy: NQ opening-range breakout, checked against a reference

Date: 2026-12-01. Status: accepted (technical). Code: `engine/algorithms/nq_opening_range/`, `engine/futures_reference.py`, `engine/lean_futures.py` (`contracts_parameter`).

**Context.** A1's exit test is "a hand-coded textbook futures strategy behaves as expected, every run logged" (`12-owner-first.md`). The stock pipeline proved LEAN with an independent simulator (`engine/reference.py`, 0007); futures get the same treatment.

**Choices.**
- **Strategy:** the 30-minute opening-range breakout, one NQ contract, flat by 15:45 New York. The range is the bars ending 09:31 to 10:00; the first close outside it from the bar ending 10:01 to the bar ending 15:30 enters; one entry a session. Chosen because it is a textbook intraday futures rule with exact, hand-checkable fills. It is a test of the engine, not a strategy recommendation.
- **Rolls:** the strategy is flat overnight, so a roll only changes which contract is traded. It trades the contract the roll schedule (0024) names for each session, passed to LEAN as `first-session:expiry` pairs.
- **Costs** (0025): a market order fills at the close of the bar that triggered it, moved by the stated slippage in ticks against the order, and pays a commission per contract. Both are LEAN models set by the algorithm, outside the trading rule.
- **Early closes** (sessions ending before 17:00 New York) are not traded; they are found from the snapshot's sessions.
- LEAN's fill-forward bars are ignored: a minute in which the contract did not trade is not a signal.

**Verification.** Hand-built days, with fills worked out from the rules: long and short breakouts, slippage direction, the 10:00 and 15:30 boundaries, one entry a session, commission per contract, the rolled contract, the skipped early close. LEAN agrees with the reference fill for fill (time, contract, quantity, price) over 13 February to 21 March 2024 on synthetic NQ data, across the March roll and Presidents' Day, with 1 tick slippage and $2.25 commission, and its final equity equals cash plus the fills' P&L less commission. Twelve injected bugs: ten caught; charging commission per order instead of per contract, and acting on fill-forward bars, give identical results for this one-contract strategy.

**Every run logged.** `run_trial` takes `market=futures`: it reads a futures snapshot, writes it for LEAN, mounts it at the CME futures path (grid runs too) and reduces equity with `futures_session_closes` (0018). A futures trial names its root, LEAN ticker and margins in its parameters, so the run record rebuilds the same LEAN data; missing or unknown values are refused before anything is recorded. `make sample-nq-trial` (`pipeline/futures_trial.py`) runs the strategy from its spec through `run_trial` on synthetic data from January to June 2024 (the March and June rolls) and checks LEAN against the reference, final equity against the fills, and the ledger chain. It writes to its own local database, `algoverify_sample`, so synthetic trials never enter the owner's ledger. No gates run yet (A2); the run is recorded as completed with no gate results, which is not a pass. First run, 1 December 2026: 244 fills, all three checks passed.

