# Compliance and copy

> **Mostly history.** AlgoVerify is a personal tool (`decisions/0072-personal-tool.md`); the customer rules here are retired. The data-licence sections still bind the owner's own use.

Nothing here is legal advice. It records the constraints the product is designed around until a securities lawyer says otherwise. The owner is in Ontario and expects US customers, so both sets of rules matter. Legal review must be complete before the first customer.

## The line the product must not cross

A tool that reports test results is in a different position from one that gives investment advice. Features that drift toward "what to trade" can change the company's legal status. So:

- Output describes what a test found. It never recommends an action.
- Nothing is tailored to a person's finances, goals or risk tolerance.
- No execution, auto-trading, copy trading, signals or marketplace.
- Monitoring reports whether live results are inside the predicted range. It does not tell the user to stop, start or resize.

If a feature request needs any of the above, stop and ask the owner.

## Wording rules

| Write | Never write |
|---|---|
| "Rejected at gate 06" | "This strategy is bad" or "Do not trade this" |
| "Passed gates 00 to 10" | "This strategy works" or "Safe to trade" |
| "The Sharpe ratio is within what chance produces across 23 trials" | "You overfit" |
| "What would change this result" (more data, fewer trials, lower costs) | Suggested parameter changes to get a pass |
| "Live results are outside the predicted range" | "Stop trading" |
| "Hypothetical performance" | "Returns", "profits you will make" |
| "62% of resampled sequences passed under these rules" | "You have a 62% chance of passing" or "You will pass" |
| "More usage lets you test more separate ideas" | "More builds, more chances to pass" |

- Use "audit", "test", "result", "gate", "pass mark". Avoid "recommend", "should", "opportunity", "guaranteed", "proven", "safe".
- Position sizing in gate 08 is reported as a drawdown range at a size the user states. It is not a suggested size.
- A pass is evidence, not proof. Say so where a pass is shown. Customers will lose money on strategies that passed, and the wording must have prepared them.

## Prop-firm simulation

- A firm's name is used only to say whose published rules were modelled. No logos. State beside it that AlgoVerify is not affiliated with the firm.
- Every rule set shows its source page and the date it was read. Firms change their rules; warn when a rule set is older than the review period in config.
- The result is a simulation of the uploaded trades. Never call it the user's chance of passing, and never recommend a firm, an account size or a risk level.
- Never rank firms against each other.

## AI usage billing

- "No markup" is a public claim and must be true. Extra usage is billed at the provider's published price for the model used, with nothing added, and appears as its own invoice line.
- Before launch, confirm the model provider's terms allow usage cost to be passed through to customers this way.
- No bill for extra usage without the customer having switched it on and set a cap.

## Third-party code

- Check the licence of every dependency. Do not copy code from AGPL or GPL projects into the product without the owner's decision. The open-source Pine Script engine published by QuantPad is AGPL-3.0.

## Personal-use data in Track A

- Track A data subscriptions are personal licences. Nothing produced from them is shown, sent or sold to anyone but the owner.
- When Track B starts, every result meant for customers is rerun on commercially licensed data.
- The owner trading their own account with their own software is not a service to others. Offering execution to customers is a different matter and stays out of the product.

## The word "Verified"

- Used only for a strategy that passed gates 00 to 10 on the full pipeline.
- Never used for a trade-log audit, a diagnostic run, or a strategy still in progress.
- A verified report states what it certifies and what it does not, in two lists, on the page itself.

Certifies: the gates passed at the marks shown; the number of trials recorded on AlgoVerify; that the holdout was read once; that a second engine produced the same trades.

The badge for a verified report says only: "Passed gates 00 to 10", the trial count and the date, or "Withdrawn". It always links to the report. Never "approved", "certified" or "safe".

Does not certify: that the strategy will make money; that anyone traded it; that it suits the reader; anything about the publisher; that no testing happened elsewhere.

## Required disclaimers

Site footer, every page:

> AlgoVerify is a software tool for testing trading strategies. It does not provide investment advice. All results are hypothetical and do not predict future performance.

Public report footer:

> Hypothetical performance. These results come from simulations, not from real trading, and do not predict future performance. This page is not investment advice and not an offer or recommendation to buy or sell anything.

Sign-up: the user ticks a box agreeing to the terms and acknowledging that AlgoVerify tests strategies and does not give investment advice.

The final text of all three comes from the lawyer. Keep each in one place in the code so it can be changed once.

## Marketing rules

- No testimonials, customer counts, logos, ratings or performance claims unless real and documented.
- No sample result presented as a customer's. Samples are labelled as samples.
- Never present any user's result as typical.
- The audit library shows real results from real runs, including the failures.
- Research cited on the site is quoted accurately with its source.

## Trial counts

- "System-recorded" means every run happened on AlgoVerify. "Self-declared" means the user typed the number. The label appears beside the count wherever it is shown.
- Every report states that the count covers runs on AlgoVerify only.

## Data licences

- Personal-use data plans cover the owner's own research only. They cannot sit behind a product.
- Showing a customer anything computed from vendor data needs a commercial or display licence for that vendor.
- Before the audit library or any public report goes live, get the vendor's written answer on whether derived results (equity curves, statistics) may be shown publicly.
- Raw vendor data is never returned to a customer, never placed where customer code can copy it out, and never committed.
- The trade-log path uses only the customer's own data and needs no vendor licence.
- Check the licence of any factor dataset, index membership list or calendar before use.

## Customer content

- Customers own their strategies. The terms say so, and say that content is never shared or used for training.
- The security page states who can see a strategy, where data is held, and how deletion works. It must match what the code does.

## Questions for the lawyer

1. Does any current feature amount to advising in Ontario or under US rules? Does monitoring? Does a public verified report?
2. Can the general advice exemption be relied on, and what disclosure does it need?
3. If a customer who is a registered adviser shows a report to prospects, which rules on hypothetical performance apply to them, and should the report carry extra wording?
4. Is the deletion design (content erased, hashes and counts kept) acceptable under PIPEDA and GDPR?
5. What do the terms need to say about customer code, liability for a strategy that passed and then lost money, and withdrawn reports?
6. Does the name AlgoVerify clear trademark search in Canada and the US?
7. Which entity and jurisdiction should the company use?
8. May prop firms' names and published rules be used in the simulation, and what wording must sit beside a simulated pass share?
9. Does billing model usage at cost raise any reseller or tax question?
