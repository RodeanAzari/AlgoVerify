# Options

In the owner-first build this is phase A6 of `12-owner-first.md`, on personal-use data.


By the end of phase 6 the engine tests options strategies with the same rigour as stock strategies: put selling, covered calls and the wheel, credit spreads and iron condors, earnings straddles, calendars, and same-day index options.

Options do not get a separate pipeline. They get the same twelve gates with options-specific data, simulator settings and statistics. Read `03-validation-pipeline.md` first; this file lists only what differs.

## Why the stock pipeline cannot be reused unchanged

- **A Sharpe ratio can be manufactured by selling tail risk.** Option-like strategies can raise a Sharpe ratio without any skill, producing regular modest profits and an occasional crash (Goetzmann, Ingersoll, Spiegel and Welch).
- **Put-selling returns carry extreme sampling uncertainty.** Large historical returns to writing index puts are not statistically inconsistent with standard pricing models (Broadie, Chernov and Johannes, 2009). The same Sharpe is weaker evidence here than on a stock strategy.
- **The fill price is an assumption.** Spreads are wide, and what a trader really pays depends on how they execute (Muravyev and Pearson, 2020). Results are reported across a range of fill assumptions.

## Build order

| Step | Scope | Exit test |
|---|---|---|
| Phase 3 | The trade-log audit accepts options trades | Options logs from two common platforms import cleanly and produce a report |
| 6a | Index and ETF options: SPX, SPY, QQQ, IWM | The engine reproduces Cboe's published PutWrite (PUT) and BuyWrite (BXM) indices from raw data, within a stated tolerance |
| 6b | Single-stock options, including earnings trades | Hand-worked covered-call and earnings-straddle cases match; a published earnings-straddle study is replicated on its own sample |
| 6c | Same-day index options and delta-hedged trades | Hand-worked 0DTE condor and hedged-straddle cases match on synthetic intraday data |

Start 6a with index options. They are European-style and cash-settled, so there is no early assignment to model. Options on futures come after futures are supported.

6a started 22 December 2026 on personal-use data (0072 dropped the phase 5 and commercial licence prerequisites): SPX option data from Databento OPRA, `decisions/0077-spx-options-data.md`.

## Strategy families

| Family | Examples | Step |
|---|---|---|
| Short premium, defined risk | Credit spreads, iron condors, butterflies | 6a |
| Short premium, undefined risk | Cash-secured puts, strangles, the wheel | 6a index, 6b stocks |
| Income overlays | Covered calls, collars | 6a, 6b |
| Event trades | Earnings straddles and strangles, calendars across earnings | 6b |
| Directional | Long calls and puts, debit spreads, long-dated options | 6a, 6b |
| Volatility and time spreads | Calendars, diagonals, delta-hedged straddles | 6c |
| Same-day index options | 0DTE spreads and condors | 6c |

## Data

Required:

- Full chains with bid, ask and sizes for every strike and expiry, including expired contracts and delisted underlyings.
- Underlying as-traded prices, dividends and corporate actions; adjusted contracts after splits and special dividends.
- Exercise style, settlement type and expiry time for every contract.
- A point-in-time earnings calendar for 6b: the date as known beforehand, and before-open or after-close.
- Minute-level quotes for 6c.
- Interest rates for pricing and for collateral returns.

Rules:

- The data snapshot records the quote time used for end-of-day decisions. Closing quotes are often stale or wide; prefer a snapshot shortly before the close.
- Implied volatility and Greeks are computed in-house from quotes available at decision time. Never use a vendor field stamped later than the decision.
- Record how far back the history reaches. If it does not include 2008, every short-premium report says so.
- The holdout rule is unchanged: the most recent slice, separate storage, one read.

## Spec additions

```yaml
asset_class: option
underlying: {symbols: [SPX], or_universe: null}
structure:
  - {right: put, side: sell, select: {delta: 0.16, dte: 45}}
  - {right: put, side: buy,  select: {delta: 0.05, dte: 45}}
entry: {when: first_trading_day_after_monthly_expiry, time: "15:45"}
sizing: {by: max_loss, pct_of_equity: 2}        # or margin, notional, vega
management: {profit_target_pct: 50, stop_multiple_of_credit: 2, exit_dte: 21, roll: none}
assignment: {on_assignment: close_stock_next_open}
hedging: none                                    # or {delta_band: 0.1, check: daily}
margin_regime: reg_t                             # or cash_secured, portfolio_margin
order_type: per_leg                              # or package
fills: {share_of_half_spread: 0.5}
costs: {commission_per_contract: 0.65}
```

Every field is either from the user, an answer to a gap question, or a labelled default. Contract selection must be expressible as a rule over quotes known at the time.

## Simulator settings

LEAN simulates equity, index and futures options. Its defaults are not enough.

- **Fills.** Never at the mid. Buy at mid plus a share of the half-spread, sell at mid minus it, per leg. The share comes from the spec; gate 03 raises it to the full spread.
- **Multi-leg orders.** Per leg by default. A package fill is allowed only if the spec asks for it, and is then stressed harder.
- **Liquidity.** Cap each order at a share of the contract's daily volume and open interest. Reject contracts with a zero bid, a crossed or locked market, or a quote older than a set age.
- **Assignment.** LEAN's default checks hourly and exercises short options at least 5% in the money, within four days of expiry for American-style contracts. Test it against known cases and replace it with a model that handles early exercise before dividends and deep in-the-money shorts.
- **Expiry.** Handle settlement by type: cash for index options, shares for equity options, morning or afternoon settlement as the contract says. Positions near the strike at expiry are an explicit case with tests.
- **Margin.** Track buying power daily under the spec's regime. When it runs out, liquidate by a fixed rule and record the event. A margin liquidation is never skipped.
- **Corporate actions.** Adjusted contracts are followed through splits, mergers and special dividends.

## Gate changes

| Gate | What changes for options |
|---|---|
| 00 | Quote checks: crossed markets, zero bids, stale quotes, missing strikes. The statistic becomes independent bets: positions that overlap in one expiry cycle, or fall in one earnings week, count once. |
| 01 | Known-answer tests for payoff at expiry, assignment, settlement and contract selection. Both builds must select the same contracts. |
| 02 | Random entries keep the same structure and holding period. Two extra benchmarks: the underlying at the same delta, and a plain systematic version of the strategy. The factor check adds a short-volatility factor. |
| 03 | Fill share at several levels up to the full spread; commissions per contract; delayed entry; a rerun excluding the least liquid contracts. |
| 04 | Neighbours of delta, days to expiry, profit target and stop. Entry day shifted within the expiry cycle. |
| 05 | Purge and embargo at least as long as the longest option life. Each test fold must span more than one volatility regime. |
| 06 | Deflated Sharpe in the form that adjusts for skew and kurtosis, plus a manipulation-proof performance measure. Report worst loss against average premium collected and expected loss in the worst 5% of periods. |
| 07 | Replay October 2008, May 2010, August 2011, August 2015, February 2018, March 2020 and August 2024 where data exists. Synthetic shocks: overnight gaps of 10% and 20% with implied volatility doubling; spreads five times wider. Single stocks add earnings gaps, takeovers and halts. |
| 08 | Peak margin, margin calls, forced liquidations, risk of ruin, largest single-position loss against the account. Resample in blocks by expiry cycle, never trade by trade. Capacity from volume and open interest. |
| 09 | Unchanged. The report states whether the holdout contains a stress episode. |
| 10 | Independent repricing and assignment code. Implied volatilities cross-checked. |
| 11 | Track the fill share achieved against the share assumed, and every assignment. Event strategies need a minimum number of events before a conclusion. |

Options thresholds are their own entries in the thresholds config, versioned like the rest. The owner sets them.

## Three rules that apply only to options

Add tests for each. They have the same standing as the rules in `CLAUDE.md`.

1. **A short-premium strategy cannot pass on its Sharpe ratio.** It must survive gate 07 and stay solvent in gate 08. If the sample holds no real crash, the first line of the report says the strategy was tested on synthetic shocks only.
2. **Evidence is counted in independent bets, not trades.**
3. **Every options report shows results across fill assumptions.** The verdict uses the conservative one.

## The trade-log audit for options (phase 3)

- Group legs into positions by underlying, expiry and open time.
- Accept cost per contract or as a share of the spread, as well as basis points. The designs in `design/` only show basis points and need an options variant.
- Count bets by expiry cycle for gate 06.
- Report tail measures and flag a short-premium profile: a high win rate with a largest loss many times the average win.
- State on the report that a trade log cannot show crash risk that was not in the backtest.

## Tests that must always pass

- A strategy that sells far out-of-the-money puts on a calm synthetic series, with one crash planted in the stress set, is rejected.
- A backtest filled at the mid fails gate 03 when the same strategy loses at half the spread.
- Two hundred trades in twenty expiry cycles are counted as twenty bets.
- Selecting a contract with a quote stamped after the decision time raises an error.
- A short call held through an ex-dividend date is assigned when early exercise is rational.
- A margin shortfall forces liquidation and appears in the report.

## Wording

The rules in `09-compliance-and-copy.md` apply. Never describe a short-premium strategy as income, safe or consistent. Show maximum loss and margin needs beside every return figure.

## References

- Goetzmann, Ingersoll, Spiegel and Welch, "Sharpening Sharpe Ratios" (NBER working paper 9116), and "Portfolio Performance Manipulation and Manipulation-proof Performance Measures" (2007).
- Broadie, Chernov and Johannes, "Understanding Index Option Returns" (Review of Financial Studies, 2009).
- Muravyev and Pearson, "Options Trading Costs Are Lower than You Think" (2020).
- Gao, Xing and Zhang, "Anticipating Uncertainty: Straddles around Earnings Announcements" (JFQA, 2018).
- Cboe S&P 500 PutWrite Indices Methodology, and the BuyWrite index rules.
