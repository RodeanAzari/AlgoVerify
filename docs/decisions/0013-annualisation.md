# 0013 — Annualisation and risk-free convention

Date: 2026-11-27. Status: accepted (owner). Replaces the default in `10-open-decisions.md`.

**Choice.** Daily returns are annualised with 252 periods a year, and the risk-free rate is zero. Every report states both.

**Why.** It is the most common convention for daily US equity strategies, so results compare with published work. A zero risk-free rate keeps Sharpe a property of the strategy's returns alone, with no rate series that needs a licence or a choice of source. With rates well above zero, excess-return Sharpe would be lower; the report says so.

**Consequences.** One statistics module defines these (`07-coding-standards.md`, "Annualisation"); nothing else hard-codes 252. Gates 03 and 06 use it. Changing it changes every Sharpe, so it would be a new decision and a new thresholds version.
