# 0014 — Probabilistic and Deflated Sharpe statistic

Date: 2026-11-30. Status: accepted (technical). Code: `pipeline/stats/deflated_sharpe.py`.

**Source.** Bailey and Lopez de Prado (2014), JPM 40(5), equations (1) and (2), read from the authors' PDF (davidhbailey.com) on 30 Nov 2026. The test reproduces the paper's numerical example to its four printed decimals: SR_0 = 0.1132 and DSR = 0.9004 for N = 100; 0.9505 for N = 46; 0.9505 for N = 88 with normal returns.

**Choices the paper leaves open.**
- Everything is per period. The paper's example de-annualises with 250 days; that figure appears only in the test, to reproduce the example. Our annualisation is decision 0013.
- Kurtosis is raw (normal = 3), as eq. (2) requires. Skewness and kurtosis of a return series use the moment estimators `m3 / m2^1.5` and `m4 / m2^2` with moments divided by T. These always satisfy kurtosis >= 1 + skewness², so the PSR denominator stays positive on real data.
- N = 1 gives SR_0 = 0, the exact expected maximum of one draw; eq. (1) is undefined there. DSR is then the PSR against zero.
- Every trial counts as independent. Appendix A.3 shows this overstates N for correlated trials, which raises SR_0, so the error is conservative.
- The normal distribution comes from the standard library (`statistics.NormalDist`), so no SciPy dependency.
- Input that makes the statistic undefined raises, so the gate reports `error`.
- The gate (`pipeline/gates/significance.py`) composes the pieces itself so its details can show every input; there is no single `deflated_sharpe()` function.

**Not decided here.** Where gate 06 gets N and V[{SR_n}] for a strategy, and what to assume when there are too few trials to estimate V (docs/03, "Statistics"). Decided in 0015 (owner, 30 Nov).
