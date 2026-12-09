# Strategy Lab: build brief

Written by the owner; amended 9 Dec 2026 after review (`decisions/0053-strategy-lab-brief.md`). The amendments are marked "(0053)".

For the Claude session building AlgoVerify. Read this to understand a second project that will use AlgoVerify as its judge, and what AlgoVerify must provide for it.

**Strategy Lab is a separate project.** Do not build it inside the AlgoVerify repository. The only AlgoVerify work this brief asks for is the interface in section 2. Do not start that work until the owner says so.

The lab is owner-only and local. It is never part of the customer product.

---

## 1. What the lab is

An automated loop. Claude writes a trading hypothesis and a precise specification. AlgoVerify tests it. The lab records where it failed and tries the next idea. Strategies that pass everything join a paper-traded book on the owner's IBKR paper account. The owner decides what, if anything, trades real money.

**Purpose.** Every design choice serves this sentence:

> Build a small book of modest, low-correlation strategies that together hold up on data and markets the loop has never seen. Judge the book, not any single strategy. A week that finds nothing is a correct result.

**The core problem.** Try enough strategies and one will look excellent by luck. Learning from failures also teaches the loop to pass the tests instead of finding an edge. The rules below exist to stop both.

---

## 2. What the lab needs from AlgoVerify

All through a command line or local interface, returning structured data (JSON).

| # | Capability | Status in AlgoVerify |
|---|---|---|
| 1 | Run a research backtest on a specification and return its statistics | Planned (research mode) |
| 2 | Run a full audit and return each gate's result | Planned |
| 3 | Accept a declared trial count and use the larger of that and its own count at gate 06 | New |
| 4 | Exclude date ranges and whole markets from every run, so the lab's vaults stay outside | New |
| 5 | Run one specification, unchanged, across a list of markets and report the combined result | New |
| 6 | Accept a synthetic dataset in place of real data | New |
| 7 | Report what is left of a strategy's return after regressing it on a supplied set of return series | Close to the planned factor check |
| 8 | Apply the simulation rules in section 8 | Partly planned |

Requirements on the interface:

- Every call is deterministic given its inputs, and returns the run's seed, data snapshot id and code hash.
- A run that could not complete returns an error, never a pass.
- The lab cannot change thresholds, read the holdout, or read AlgoVerify's code through this interface.
- A call from the lab is a normal counted trial in AlgoVerify's own ledger.

Prerequisite: AlgoVerify phases A2 to A4 (pipeline, holdout lock, paper trading) work on the owner's hand-written strategies first.

---

## 3. Ten rules that are never broken

1. **One trial count for the whole lab.** Every strategy the lab has ever run counts against every candidate.
2. **Vaults the loop never touches.** A set of whole markets and the most recent stretch of time are kept out of the loop. They are read only when the owner promotes a candidate.
3. **Card before test.** Every idea is written down, with what would disprove it, before any data is touched, and never edited afterwards. A convincing reason earns no credit.
4. **The judge is separate and deterministic.** Claude never grades its own strategy and cannot change a pass mark.
5. **Feedback gets coarser as tests get later.** Early tests return full detail. The holdout returns pass or fail only. The vaults return nothing to the loop.
6. **The controller is plain code, not an AI.** A fixed program decides what runs next, enforces budgets and stops the loop.
7. **A person approves every promotion.** Nothing reaches the paper book without the owner's sign-off. Nothing reaches live trading through the lab.
8. **Calibrate against nothing.** The lab regularly runs on data with no edge. Its pass rate there is its false-alarm rate.
9. **Beat the baseline.** A candidate must add something to a small set of simple, well-known strategies.
10. **Judge the book.** Trust comes from the pooled out-of-sample record of everything promoted.

---

## 4. How the loop works

| # | Stage | Who does it | Data it may see | What the idea generator learns |
|---|---|---|---|---|
| 0 | Research agenda | Owner | None | The agenda |
| 1 | Hypothesis card | Generator (Claude) | None. The idea registry only | |
| 2 | Freeze the card with a hash | Controller (code) | None | |
| 3 | Novelty check | Controller | Idea registry | "Duplicate of idea 214" or "new" |
| 4 | Critique | Critic (Claude, fresh context) | None | The critique |
| 5 | Specification and build | Builder (Claude) | None | Build errors only |
| 6 | Quick screen | AlgoVerify | Development data and markets | Full statistics |
| 7 | Baseline test | AlgoVerify | Same | Whether it adds to the baseline book |
| 8 | Full audit, gates 00 to 08 (placebo runs at the full audit only for candidates headed to gate 09, 0053) | AlgoVerify | Same | Failed gate, value against pass mark |
| 9 | Holdout, gate 09 | AlgoVerify | Holdout period, read once | Pass or fail only |
| 10 | Review | Owner | Everything | The decision and one line of reasoning |
| 11 | Vault tests | Owner triggers; AlgoVerify runs | Vault markets, then vault time | Nothing |
| 12 | Paper book | AlgoVerify's trading module | Live market | Nothing |
| 13 | Live decision | Owner, outside the lab | | Nothing |

### The card

A candidate without a complete, frozen card does not run.

```yaml
id: 0412
family: end-of-day-momentum            # controller assigns
agenda_item: "flows with a forced counterparty, futures"
hypothesis: >
  Option market makers who are short gamma must trade with the day's move
  near the close, so the last half hour continues the day's direction.
what_would_disprove_it:
  - "no better than random entries with the same holding period"
  - "edge gone at double costs"
  - "absent on markets with no listed options"
generality_claim:                      # markets it must also work on, untuned
  - "any liquid futures market with an active options market"
markets_for_development: [ES, NQ, CL, GC, ZN]
horizon: "30 minutes, once a day"
order_type: market                     # limit triggers stricter fill rules
data_used: [intraday_bars, option_chains]
parameters:                            # ranges declared now, never widened
  entry_minutes_before_close: [20, 40]
  minimum_day_move_in_atr: [0.3, 1.0]
max_trials_for_this_idea: 40
expected_sharpe_before_costs: "0.3 to 0.8"
model: "[MODEL NAME AND VERSION]"
model_training_cutoff: "[DATE]"
prompt_version: "[HASH]"
```

### Novelty, checked three ways

1. **Wording:** is the card close to one already written?
2. **Structure:** are the rules the same once written as a tree of operations?
3. **Returns:** after the quick screen, are daily returns highly correlated with a graveyard idea or a baseline strategy?

A duplicate is logged and stopped. Its trials still count.

### The baseline book

Three plain, published strategies built by hand before the loop runs: trend following across futures, carry, and end-of-day momentum. The baseline test regresses a candidate's returns on theirs. What is left must be positive and significant after costs.

---

## 5. The data tiers

| Tier | What it is | Who can read it | How often |
|---|---|---|---|
| Development | Development markets, history up to the holdout start | The loop, every run counted | Unlimited |
| Holdout | Development markets, a fixed window after development; for NQ 1 Dec 2023 to 30 Nov 2025 (0053) | Gate 09 only | Once per strategy and at most once per family; every read counts towards gate 09's significance (0053) |
| Market vault | About a third of the futures universe, held back entirely | Nobody, until a promotion | Once per promoted candidate |
| Time vault | Everything after the holdout: for NQ from 1 Dec 2025, plus all forward data as it arrives. Must also cover everything after the model's training cutoff; check per model (0053) | Nobody, until a promotion | Once per promoted candidate |

- The market vault is chosen once, by a seeded random draw within each asset class, before the loop first runs. The draw is a ledger entry.
- Vault data is never loaded during development. No process in the loop has a path to it.
- A candidate whose card makes a generality claim is tested on vault markets with parameters frozen.
- Once a year the oldest part of the time vault becomes the new holdout. The market vault is never rotated.
- Every data value carries the time it became known. A strategy sees only what was knowable then.

---

## 6. Keeping the loop on purpose

**The controller is code.**

- A fixed state machine moves each candidate through the stages.
- Claude is called for four bounded jobs only: write a card, critique a card, build a specification, summarise a graveyard entry.
- Each call gets a fresh context holding the charter, the agenda and that job's inputs.
- The model version and every prompt are pinned and hashed. A change is a logged event and reruns the canaries.

**What the agent cannot do.** Enforced by sandbox permissions, not by the prompt.

- Write to the test harness, controller, ledger, thresholds or budgets. It writes a specification in a fixed format and nothing else.
- Start, stop or schedule a process, or install software.
- Read market data. It gets test results, never price files.
- Edit a frozen card.
- Reach a broker, credential or order function.
- Browse the web, unless the owner turns a research step on.

**Limits.**

| Limit | Default |
|---|---|
| Trials per family, then retired for six months | 40 |
| Share of a night's batch from one family | 30% |
| Free parameters and rules per strategy | 4 and 6, with no per-market tuning |
| Development Sharpe ratio flagged as a probable bug | Above 3 |
| Share of trials on single-market intraday patterns | 20% |
| Rescue of a failed idea by adding a filter | Blocked |

**Stop conditions.** The controller halts and notifies the owner when:

- A budget is reached.
- A canary gives the wrong answer.
- The null lab's false-pass rate exceeds its limit.
- The judge errors on more than a set share of runs.
- The duplicate rate passes 50%.
- A stage's pass rate jumps well above its history.
- A file named `STOP` exists in the lab's folder.

---

## 7. Counting trials and the null lab

**The lab ledger.**

- Append-only and hash-chained, separate from AlgoVerify's ledger.
- Every research run, sweep combination and full audit is one trial. Nothing is deleted.
- The entry is written before the run starts.
- Significance uses the larger of AlgoVerify's count and the lab's total.
- No separate three-standard-error floor (0053): gate 06's deflated Sharpe with the lab-wide count is stricter once the lab has run a few hundred trials. Before L1, compute from gate 06's own function the smallest Sharpe the lab can pass at its planned trial count and history; if that is above the edges sought, lengthen the history (daily, many markets) before building more.

**The null lab.**

- **Placebo runs, per candidate.** At the quick screen (stage 6) the same specification also runs on 20 synthetic price series with realistic volatility and no edge, one research backtest each. It must fail on at least 19. The full audit runs on placebos only for candidates headed to gate 09 (0053).
- **Null replay, per quarter.** The last quarter's cards are rerun through the whole pipeline on synthetic data. The share that would reach review is the false-pass rate.
- **Limit.** False-pass rate times cards per year must be under one.
- **Synthetic data.** Resample real returns in blocks, remove the drift, scramble the order across days, and within the day for intraday ideas. The generator is fixed and seeded.

---

## 8. Simulation rules

The lab rejects any result produced without these.

- **Market orders** fill at the next bar's open plus slippage in ticks.
- **Limit orders** fill only when price trades through the limit by at least one tick. A touch is not a fill.
- **Costs** are commission, exchange fees and slippage per contract. Every result is also shown at double and triple cost.
- **Delay:** every strategy is rerun with entries and exits one bar late.
- **Capacity:** position size against traded volume, with a stated impact model.
- **Ranking** is on profit after modelled impact, not Sharpe ratio alone.
- **Rolls:** individual contracts with explicit roll rules.
- **Sessions:** no fills in thin overnight sessions unless the data has quotes for them.

---

## 9. Components and layout

| Component | What it is |
|---|---|
| Controller | A Python state machine and scheduler. The only thing that starts work |
| Agent runner | Calls Claude unattended with a fixed prompt and tool list |
| Sandbox | Isolates the agent with the permissions in section 6 |
| Judge client | A thin client for AlgoVerify. No test logic lives in the lab |
| Lab ledger | Append-only table in SQLite or PostgreSQL |
| Registry and graveyard | Cards, families, failure reasons, rule structures, return series |
| Null lab | Synthetic data generator, placebo runs, quarterly replay |
| Reporter | Nightly summary and alerts |
| Review queue | Candidates waiting for the owner |

```
strategy-lab/
  CHARTER.md            purpose, rules, never-do list (read-only to the agent)
  AGENDA.md             what to explore this month (owner edits)
  config/               budgets, limits, simulation rules, vaults
  controller/           state machine, scheduler, stop conditions
  agents/               one prompt file per job, versioned and hashed
  judge/                client for AlgoVerify
  ledger/               append-only store and chain check
  registry/             cards, families, graveyard, baseline book
  nulllab/              synthetic data, placebo runs, replay
  canaries/             known-answer strategies
  reports/              nightly and monthly output
  review/               candidates awaiting a decision
  STOP                  create this file to halt everything
```

**A night's run.**

1. Check for `STOP`, check budgets, run canaries if due.
2. Read the agenda and ask the generator for a batch of cards. Default 10.
3. Freeze each card, then run the novelty check and the critic.
4. Build and screen survivors.
5. Baseline test, then the full audit (placebo audits only for candidates headed to gate 09).
6. Queue audit survivors for the holdout, within its budget.
7. Place holdout survivors in `review/`. The loop does nothing more with them.
8. Write and send the report.

**Budgets.**

| Budget | Default |
|---|---|
| Model spend a day | `$[AMOUNT]`, set after phase L1 |
| Compute hours a night | `[N]`, set after phase L2 |
| Trials a night | 200 |
| Holdout reads | One per family; each read counted (0053) |
| Candidates awaiting review before the loop pauses | 5 |

---

## 10. Canaries

Known answers planted in the lab's own queue, run weekly.

| Canary | Correct outcome |
|---|---|
| Random entry | Rejected, every seed |
| Best of several hundred random parameter sets | Rejected at significance |
| Hidden look-ahead | Caught at the data audit or flagged by the ceiling |
| Profitable only at zero cost | Rejected at cost stress |
| Profitable only if limit orders fill at the touch | Rejected under the fill rules |
| Trend following under another name | Rejected at the baseline test |
| A graveyard idea with one added filter | Blocked by the novelty check |
| Synthetic data with a known, modest edge | Passes |
| The same with a Sharpe ratio near 0.5 | Recorded: shows the smallest edge the lab can detect |

A wrong answer on any known-bad canary makes every pass since the last clean run suspect.

---

## 11. Memory

**Shown to the generator:** every card and its family; for each failed idea, the stage it failed at and a one-line structural reason; lessons about mechanics, not parameters.

**Never shown to the generator:** any number from the holdout or a vault; which parameter values came closest to passing; equity curves, trade lists, and the dates of losing periods.

---

## 12. Promotion and the paper book

**To reach the owner's review, a candidate must have:**

- Passed gates 00 to 09 with the lab-wide trial count.
- Passed the baseline test.
- Failed on at least 19 of 20 placebo series.
- A complete, unedited card.
- Clean canaries and a null lab within its limit in the last seven days.

**Vault tests.** Market vault first, if the card makes a generality claim. Then the time vault. Results go to the owner only and are never written where the loop can read them.

**The paper book.**

- Promoted strategies trade together on the IBKR paper account, through AlgoVerify's paper trading, at equal risk.
- A candidate joins only if its correlation with every member is under 0.3 and the book's average stays under 0.2.
- The first 30 trading days or 30 trades are an execution check: paper fills must reconcile with a backtest rerun over the same dates.
- Expected results are set at half the backtest.
- Kill rules are written before a strategy joins: a drawdown limit, a result outside its predicted range, a reconciliation failure.

**Live trading** is outside the lab. The lab holds no broker credentials and has no path to an order.

---

## 13. Build phases

Rough effort for one developer. A phase starts only when the previous one meets its exit test.

| Phase | What is built | Rough effort | Exit test |
|---|---|---|---|
| L0 | Nothing. AlgoVerify phases A2 to A4 work | | One hand-written strategy audited and paper traded |
| L1 | By hand: buy multi-market data, rebuild the three baseline strategies, draw and seal the vaults, write and test 20 cards manually | 4 to 6 weeks | Baselines match the published direction and rough size; cost per card known; the owner decides on the 20 cards' results whether to build L2 (0053) |
| L2 | Controller, ledger, budgets, stop conditions, sandbox, canaries, null lab | 5 to 7 weeks | All canaries correct three runs in a row; first false-pass rate measured |
| L3 | Generator, critic, builder, novelty check, baseline test. Batches of 5, owner approves each stage | 3 to 4 weeks | 100 cards processed with no rule broken |
| L4 | Unattended nightly batches, reports, alerts | 2 to 3 weeks | Two weeks unattended; budgets held; false-pass rate within the limit |
| L5 | Vault tests, review queue, correlation entry rule, hand-off to paper trading | 3 to 4 weeks | One candidate taken from card to paper with a complete record, or a documented month with none |
| L6 | Running: monthly review, quarterly null replay, annual holdout rotation | Ongoing | |

---

## 14. Data the lab uses

In order of priority. All are personal-use licences; results are for the owner only.

Every purchase is quoted first (Databento's free `metadata.get_cost`). No option chains until a card needs them (0053). IBKR (the owner's subscriptions) supplies live and forward data and the last two years of each contract, useful as a cross-check; its API returns expired futures for only two years after expiry, so it cannot supply long history.

1. Daily bars for 40 to 60 futures markets, individual contracts, long history.
2. Intraday bars for a core set of 6 to 10 liquid markets.
3. CFTC Commitments of Traders (free; usable only after its Friday release time).
4. Economic releases with original values and timestamps.
5. Option chains for index and ETF options.
6. Volume and open interest.

Not used: news, social media and other text data.
