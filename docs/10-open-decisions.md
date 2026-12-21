# Open decisions

These belong to the owner. When work depends on one, ask. Do not choose silently. When one is settled, move it to `docs/decisions/` with the date and the reason.

## Needed for Track A, the owner-first build

| Decision | Default until decided | Why it matters |
|---|---|---|
| LEAN CLI on a paid QuantConnect tier, or the open-source engine run directly | Run the engine directly. Decided 9 Dec 2026 for trading: IBKR is connected directly, not through LEAN's plugin (`decisions/0052-ibkr-direct.md`) | The CLI needs a paid organisation tier; the engine is open source, but the IBKR plugin needs a paid QuantConnect licence |
| Futures markets first | Decided 1 Dec 2026: NQ (E-mini Nasdaq-100) first, others later (`decisions/0023-nq-and-databento.md`). Added 20 Dec: BTC, ETH, 6E, 6J, and MBT and MET on their full sizes' prices (`decisions/0074-crypto-and-fx-futures.md`) | Sets the first data purchase and the roll rules |
| Futures history source | Decided 1 Dec 2026: Databento pay-as-you-go (`decisions/0023-nq-and-databento.md`). NQ bought 1 Dec 2026, June 2010 to November 2026, about $27 (`decisions/0027-databento-nq-adapter.md`). BTC, ETH, 6E and 6J bought 20 Dec 2026, $74.70 (0074). Each further purchase is quoted to the owner first. | Sets the next purchases |
| Options data tier | ThetaData Standard, $80 a month, when phase A6 starts | Ten years of history misses 2008 |
| Paper period before live | 30 trading days | Sets how soon real money is at risk |
| Risk limits for live trading | Not set. No live trading until they are. | Checked before every order |
| Build the second engine (gate 10) in Track A? | No | Large effort for one user |
| Offer research mode and the optimiser to customers later? | Undecided | Helps retention; must stay counted |

## Needed before or during phase 1

| Decision | Default until decided | Why it matters |
|---|---|---|
| Pass marks for gates 09 and 10 | Gates 00 to 08 decided (`decisions/0010-pass-marks.md`, reconfirmed in 0020) | They must be fixed before those gates run |
| Data vendor for the owner's research | Futures first: see "Needed for Track A" above. Daily US stocks: free sources while building, Norgate only if stock strategies are wanted (`decisions/0011-free-data-while-building.md`) | Sets the data adapter |
| Holdout window length | Decided 3 Dec 2026: the most recent three years; NQ from 1 December 2023 (`decisions/0036-research-mode.md`) | Longer is safer and leaves less history to test on |
| Annualisation and risk-free convention | Decided: 252 periods, zero risk-free rate (`decisions/0013-annualisation.md`, reconfirmed in 0020) | Every Sharpe depends on it |
| Hosting provider and region | Not chosen. Use local Docker only. | Data location is a privacy statement |

## Needed before phase 2 ends

| Decision | Default until decided | Why it matters |
|---|---|---|
| Second engine for gate 10 | Not chosen | Must be independent of LEAN's fill and calendar logic; check its licence |
| Factor dataset | Compute market, size, value and momentum from licensed prices | Third-party factor data may not allow commercial use |
| Market-impact model for capacity | Decided for futures: square-root impact, coefficient 1, assumptions printed (`decisions/0035-gate-08-futures.md`) | Capacity figures will be quoted to investors |
| Does a diagnostic run cost more allowance than a standard run? | Yes, about double | It uses more compute |

## Needed before phase 3

| Decision | Default until decided | Why it matters |
|---|---|---|
| Company name | AlgoVerify, pending trademark and domain checks | Not checked beyond a web search |
| Navigation name for the page that explains the testing method | Strategy | It reads close to Strategies, the list in the app. Testing or How it works would avoid the clash. |
| Which customer first | Independent traders with capital at risk, plus the people who ask for audits | Sets the landing page and the interviews |
| Fair-use limit on free trade-log audits | 5 a day | Abuse and cost control |
| Auth provider | A hosted provider with email and Google sign-in | Has a monthly cost |
| First broker for monitoring | Not chosen | Must offer read-only access |
| Monitoring price and limits | Part of Pro | First paid item |
| Terms, privacy policy, disclaimers | Placeholder text, clearly marked, not launchable | Comes from the lawyer |
| Analytics | None | Any tool must never receive strategy content |
| Which prop firms' rules to model first | Not chosen. Two or three whose rules are public. | Each rule set needs upkeep |
| Is the prop-firm simulation free? | Yes, inside the trade-log audit's fair-use limit | It brings users in; free open-source versions exist |

## Needed before phase 4

| Decision | Default until decided | Why it matters |
|---|---|---|
| Model provider and models for the two builds | Not chosen | Terms must rule out training on customer content |
| Are build prompts and completions kept? | Kept, encrypted with the strategy, deleted with it | Audit value against privacy cost |
| First language for platform-source intake | Pine Script | Assumed to be the most common among target users; check in the phase 0 interviews |
| Is a mismatch with the platform trade list a pass mark? | No. Reported only. | Data and fills differ between platforms |

## Needed before phase 5

| Decision | Default until decided | Why it matters |
|---|---|---|
| Commercial data vendor | Not chosen. Budget about $2,500 a month for US equities. | The largest fixed cost |
| Sandbox isolation technology | gVisor or Firecracker | Required before strangers' code runs |
| Run allowances per plan | Set from phase 2 and phase 4 measurements | Margin |
| AI usage included in Pro and in Desk | Not set. From the phase 4 cost per build. Shown on the pricing page as `$[AMOUNT]`. | Margin |
| Does unused AI usage roll over? | No | Simpler billing |
| Who pays when a build fails the fidelity check? | AlgoVerify pays for one automatic rebuild. Later attempts use the allowance. | Vague descriptions are the likeliest cause |
| Extra-usage default | Off. The customer switches it on and sets the cap. | No surprise bills |
| Which plans get the agent connection | Pro and Desk | Reach among traders who work with coding agents |
| Can an agent approve a spec? | No. Approval stays with the user in the web app. | Approval records a trial and spends allowance |
| An "ask about this report" question box | Not built | AI use that creates no trial; decide after launch |
| Let a customer bring their own model key? | Not at launch. Revisit for Desk. | Removes AI cost for those users; AlgoVerify would hold their keys, and builds must still use the fixed models |
| What counts as a matched trade in reconciliation | Same symbol and side, within one bar, inside a price tolerance held in config | Sets how often execution is reported as differing |
| Single full-run price | Not set | Shown on the pricing page as `$[PRICE]` |
| Can a publisher hide the trading rules on a public report? | Yes; gates, data and trial count are always shown | Sellers will not publish their rules |
| Can a publisher withdraw a report? | Yes; the withdrawal is a ledger event | Reports are public claims |
| Will the owner publish their own audited strategies? | No | Strong marketing, more legal questions |

## Needed before options work starts (phase 6a)

| Decision | Default until decided | Why it matters |
|---|---|---|
| Options data vendor and licence | Not chosen | A second commercial licence; must allow showing derived results |
| How far back options history must reach | As far as the vendor offers; flag reports if 2008 is missing | Short-premium verdicts rest on crash coverage |
| Default fill assumption | Half of the half-spread per leg | Sets every headline options result |
| Margin regimes supported first | Cash-secured and standard margin | Portfolio margin is harder to model |
| Can a short-premium strategy be verified without a real crash in its sample? | Yes, with the limitation on the first line of the report | A credibility question for public reports |
| Options pass marks | Not set | Separate threshold entries, published like the rest |
| Move 6a ahead of futures? | No | Depends on who the phase 3 audience turns out to be |

## Standing questions

- Solo build, or a contractor for part of it? Every estimate assumes one developer.
- How much can be spent before revenue? Commercial data alone is about $30,000 a year. Owner, 26 Nov 2026, reconfirmed 1 Dec: nothing until a cost is unavoidable; take the cheapest tier that works.
- Is a larger player likely to copy trial counting and gates? The defences are independence, the public report and being engine-agnostic.
