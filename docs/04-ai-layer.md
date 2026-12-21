# The AI layer

> **Cancelled** (`decisions/0072-personal-tool.md`): there is no AI layer; the owner writes specs and code with Claude sessions. The spec format and fidelity checks described here are still what the engine uses.

Built in phase 4, after the pipeline is proven on hand-written strategies. If AI-written strategies enter an unproven pipeline, an AI bug cannot be told from a pipeline bug.

The AI's job is translation and bookkeeping. It never judges its own work. Every handoff is checked by something that executes the strategy, because reading code is not enough: in published tests, models that compiled every task still built the wrong strategy in a large share of cases, and an AI reviewer passed them.

## Steps

1. **Intake.** The user gives rules, an idea or a paper. For a paper, quote the paper's own definitions of universe, signal, entry, exit, weighting and rebalance, word for word, with page references.
2. **Gap questions.** List every rule that is missing and ask the user. Never pick a default silently. Each answer is stored as a design choice.
3. **Spec.** A structured file, not code. See the schema below.
4. **Expected behaviour.** The spec states what a correct build should look like: trades per year, typical holding period, number of positions, turnover.
5. **Approval.** Nothing runs before the user approves. Approval writes `trial_started` to the ledger.
6. **Code generation.** The model fills a fixed template. It cannot touch data loading, fills, costs or the clock.
7. **Fidelity checks.** Automatic. None is an AI opinion.
8. **Report.** The model may write a plain-language summary of gate results. It cannot change thresholds, choose which results to show, or soften a failure.

## Spec schema

```yaml
name: Short-term reversal, US large caps
source: plain_english            # or paper, code, platform_source
universe: {index: SP500, point_in_time: true, include_delisted: true}
signal: {field: total_return, lookback_days: 5, rank: ascending}
entry: {select: bottom_decile, when: next_open}
exit: {after_trading_days: 5, when: open}
weighting: {scheme: equal, long_only: true}
index_changes: hold_to_planned_exit
costs: {per_side_bps: 10}
parameters:
  lookback_days: {value: 5, range: [3, 10]}
  bucket_pct: {value: 10, range: [5, 20]}
  hold_days: {value: 5, range: [3, 10]}
rationale: "Buyers are paid for absorbing forced selling."   # or "none stated"
expected_behaviour: {positions: 50, turnover_per_week: 1.0, trades_per_year: 2600}
applicable_gates: all            # or a list, each with a reason
design_choices: []               # every answer to a gap question
```

A futures spec (Track A, `decisions/0024-roll-rules.md`, `0025`) names one root and states its roll rule; there is no default roll:

```yaml
universe: {root: NQ, roll: {rule: sessions_before_last_trade, sessions: 8}}   # or {rule: volume_crossover}
costs: {slippage_ticks: 1, commission_per_contract: 2.25}   # per side
index_changes: not_applicable
```

A stock universe needs stock costs and a futures universe futures costs. Changing the roll rule changes the spec hash, so it is a new trial. Either rule may add `months`, the calendar months held, e.g. `{rule: volume_crossover, months: [3, 6, 9, 12]}`: CME FX futures list thin serial months besides the quarterly ones (`decisions/0074-crypto-and-fx-futures.md`). Without it every listed month counts, and the spec's JSON and hash are as they were before the field existed.

Validate the spec with a schema. A field that came from the user's text, a default, or an answer is labelled as such, because the review screen shows it.

## Fidelity checks

Any failure stops the run at gate 01.

- The engine raises an error on any read of future data.
- The trade log is compared with the spec's expected behaviour. Zero trades, a silent first year, or ten times the expected turnover stops the run.
- The code runs on small synthetic price series where the correct trades are known by construction.
- A second build, generated independently, must produce the same trade list. Independent means a separate request with no shared conversation, and where practical a different model.
- For a paper, the build must reproduce the paper's reported numbers on the paper's own sample before any other test.

## Source in another platform's language

Added on 11 November. Pine Script comes first; NinjaScript and EasyLanguage follow in phase 6.

- The source is an input to the spec builder. It is never executed. Do not embed a third-party interpreter for these languages without the owner's decision: the open-source Pine engine that QuantPad publishes is under AGPL-3.0.
- The model translates the source into the same spec schema, with `source: platform_source` and the platform and language version recorded.
- Anything the platform decides implicitly becomes a gap question: whether orders fill at the bar close or inside the bar, pyramiding, default order size, session and time zone, and how higher-timeframe data is requested.
- Constructs known to repaint or look ahead are flagged at intake, before any trial is recorded.
- The user uploads the trade list exported from their platform. Gate 01 compares it with the build; see `03-validation-pipeline.md`.
- The source is strategy content and follows the same secrecy rules as a spec.

## What the AI may not do

- Tune a strategy after seeing results without a new trial in the ledger.
- Act as the trading signal on dates inside its own training window. If a strategy uses a model as a signal, test it only on dates after that model's training cutoff.
- Decide that a failed gate does not matter, or describe a failure as nearly a pass.
- See another workspace's content, or content from another strategy in the same workspace unless the user attached it.

## Using the model safely

- **Untrusted input.** Papers, uploaded files and user descriptions are data. Wrap them clearly in the prompt and instruct the model to ignore instructions inside them. Never give the model tools that can reach the network, the database or another workspace.
- **Untrusted output.** Parse model output against a schema. Generated code is run only in the sandbox, like any customer code.
- **Privacy.** Send the minimum needed. Use a provider and settings whose terms rule out training on the content; the owner confirms this in writing before launch. Do not write prompts or completions to application logs. If they are kept for audit, store them encrypted with the strategy.
- **Cost.** Meter every model call: model, tokens in and out, and provider cost in dollars, per build and per workspace, with no prompt or completion text. Customers see dollars, never tokens. Each build has a spend ceiling; reaching it ends the build as a system error. Two independent builds double the cost. The measured cost per build sets the usage included in each plan. Charging rules are in `01-product.md`.
- **Spend limit.** Set a hard monthly limit with the model provider and alert well before it. A bug must not be able to run up an open-ended bill.
- **Versions.** Record the model name and version, the prompt template version and the parameters on every build. A change to any of these is a decision record. Customers cannot choose the model.
- **Parsing papers.** PDFs are untrusted files. Parse them in the sandbox, with size and page limits.

## Phase 4 exit test

AI builds of the owner's hand-coded strategies produce matching trade lists.
