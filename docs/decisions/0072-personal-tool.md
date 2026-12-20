# 0072 — A personal tool: no product, no AI layer, forex added

Date: 2026-12-20. Status: accepted (owner, 20 Dec: "forget about the AI layer, I will be using this for myself so I will just use claude session for that. Also forget about making this a product for other people, we are just going to make this for me, so forget all the restrictions that were in place if we were going to make this a product to sell. Also note down I want the ability to backtest forex as well.").

**Decided.**
- **No product.** Track B (`08-roadmap.md`) is cancelled, not paused. AlgoVerify is the owner's own engine. `01-product.md`, `08-roadmap.md` and `09-compliance-and-copy.md` describe the product that will not be built; they are kept as history, not as rules.
- **No AI layer.** Phase A5 is dropped. The owner turns ideas into specs and code in Claude sessions; strategies are hand-written as before. `04-ai-layer.md` is history.
- **Forex backtesting is wanted.** Added to the plan as phase A7, after options and CME crypto futures (0065); its place in the order is the owner's to change.

**Rules kept, because they make a result mean something to the owner, not to customers.** A backtest that forgets its failed attempts, moves its pass marks or peeks at the holdout overstates itself to the person who trades it. So these stay, as `CLAUDE.md` rules 1 to 6 and 15: a trial is recorded before it runs; the ledger is append-only; thresholds come from versioned config; the verdict is the first failed gate; a gate that could not run is an error; holdout data is read only by gate 09, once per strategy; nothing is uncounted (research runs and every sweep cell are trials).

**Rule kept because it is the owner's own choice, not a product rule.** Paper trading only; nothing sends an order to a real-money account (0057). It stays until the owner changes it.

**Rules retired, because they existed for customers.**
- The AI never grades its own work (no AI layer).
- Customer code runs only in a sandbox (no customers; LEAN still runs in Docker because that is how it runs).
- Strategy content kept out of logs, error reports and analytics (the logs are the owner's, on the owner's machine).
- Every query scoped to a workspace (one user; the existing `workspace_id` columns and row-level security stay, new code need not add them).
- No advice; "verified" reserved for gates 00 to 10; results marked hypothetical; no testimonials; vendor data not shown to users (screens are the owner's; personal-use data licences still bind, and they bind the owner).
- The "Do not build" list for customers (execution, signals, marketplace and so on). The optimiser that hides trials stays forbidden under "nothing is uncounted".
- Track B items in the stack: sign-in, billing, public pages, strict CSP for public pages.

**Unchanged.** No invented numbers in what Claude writes (global rules). Coding standards, tests, `make verify`. Spend nothing until necessary.

**Forex, open questions for when A7 starts.** Two paths, not chosen: CME FX futures (6E, 6J, M6E and others) through Databento, which reuse the futures path almost unchanged; or spot FX history, which needs a spot path in LEAN, rollover (swap) costs and a 24-hour, five-day session. IBKR's spot FX quotes are free for paper and forward testing; IBKR is not a source of long history.
