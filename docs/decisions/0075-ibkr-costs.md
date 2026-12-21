# 0075 — Trial costs from IBKR's published fees

Date: 2026-12-21. Status: accepted (owner, 21 Dec: asked for IBKR's commission per contract for the 0074 roots, then "go for it" to all-in figures for them and to correcting MNQ).

**Why.** 0074's roots had no cost, so a trial on them would have paid the $2.25 default: far too little for BTC and ETH, too much for MET. MNQ paid $0.25 a side, recorded in 0070 as the owner's rate "all in, exchange fees paid by IBKR". IBKR's commission page says otherwise: in both the Fixed and Tiered columns, fees to offset exchange and regulatory fees are charged on top of the commission. This decision follows the page, so the owner's 0070 statement is superseded. If the owner's IBKR statements show MNQ at $0.25 all in, this should be reversed.

**Source.** IBKR's US pages as printed on 21 Dec 2026 (read in a browser): `interactivebrokers.com/en/pricing/commissions-futures.php` and `/en/accounts/fees/CME.php`. The figures are for IBKR Pro, the first 1,000 contracts a month. Fixed and Tiered pricing are the same at that volume. The exchange fee is the non-member Globex fee, and the regulatory fee is $0.011 on every product. 6E and 6J have no commission row of their own, so they use the general "Futures and Futures Options (by Denomination)" USD row. Their exchange fee is the "Forex Futures" row, which lists EUR and JPY.

| Root | Commission | Exchange | Regulatory | All in, a side |
|---|---|---|---|---|
| MNQ | 0.25 | 0.353 | 0.011 | 0.614 |
| BTC | 5.00 | 8.25 | 0.011 | 13.261 |
| MBT | 0.85 | 1.15 | 0.011 | 2.011 |
| ETH | 3.00 | 6.05 | 0.011 | 9.061 |
| MET | 0.20 | 0.10 | 0.011 | 0.311 |
| 6E, 6J | 0.85 | 1.60 | 0.011 | 2.461 |

NQ stays at $2.25, which is within a cent of its all-in figure ($0.85 + $1.386 + $0.011 = $2.247). The following are left out:
- The NFA fee, which IBKR charges US residents on foreign exchanges. CME is not foreign, and the owner is in Canada.
- The give-up surcharge, which does not apply.
- Tiered discounts above 1,000 contracts a month.
- Any IBKR Canada difference: both pages offered the Canadian site, and these are the US figures.

**What.** `COMMISSION` in `pipeline/futures_trial.py` holds the table above. A spec's `commission_per_contract` is part of its hash, so the next MNQ trial is a new trial, recorded as such. Trial 419ff6a5 keeps the $0.25 it ran with. Paper deployments are counted for a trial by code hash, parameters, broker and market, not by costs (`live/monitor.py` `counted`), and reconciliation compares fills only. So the MNQ paper deployment still counts for 419ff6a5.

**Tested.** In `tests/pipeline/test_nq_trial.py`, each root's spec cost must equal the sum of its three published fees, listed separately in the test, and NQ must keep $2.25. `tests/live/test_reconcile.py` checks that the recorded market's spec carries MNQ's new cost. Three planted bugs were each caught: MET without the regulatory fee, 6J at MBT's rate, and BTC missing (it fell to the default).
