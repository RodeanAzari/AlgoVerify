# 0013 — Annualisation and risk-free convention

Date: 2026-11-27. Status: accepted (owner). Replaces the default in `10-open-decisions.md`.

**Choice.** Daily returns are annualised with 252 periods a year, and the risk-free rate is zero. Every report states both.

**Why.** It is the most common convention for daily US equity strategies, so results compare with published work. A zero risk-free rate keeps Sharpe a property of the strategy's returns alone, with no rate series that needs a licence or a choice of source. With rates well above zero, excess-return Sharpe would be lower; the report says so.

**Consequences.** One statistics module defines these (`07-coding-standards.md`, "Annualisation"); nothing else hard-codes 252. Gates 03 and 06 use it. Changing it changes every Sharpe, so it would be a new decision and a new thresholds version.

**Implementation (30 Nov, technical).** `pipeline/stats/annualisation.py`. Returns are simple daily returns of the equity curve. Sharpe per period is mean over sample standard deviation (`ddof=1`); annualised Sharpe multiplies by √252, which assumes returns independent across periods (Lo, 2002). Input that makes Sharpe undefined raises, so the gate reports `error`: missing or non-finite values, equity at or below zero, fewer than two returns, or no variation (including variation that is only rounding noise). The synthetic data generator keeps its own 252: it converts its annual drift and volatility to daily, and tying that to the reporting convention would change generated snapshots if the convention changed.
