# Update of 1 December 2026: read this first

This folder replaces the earlier handoff folder. The project changed direction: AlgoVerify is now built for the owner first, as a local single-user engine, and the customer product waits.

## What to replace

Replace these three wholesale with the copies in this folder. Do not merge by hand.

| Path | Status |
|---|---|
| `CLAUDE.md` | Replaced. New intro, new current phase (Track A, phase A0), rules 15 and 16, revised "Do not build". |
| `docs/` | Replaced. Every file may have changed. `docs/12-owner-first.md` is new and is the one to read first. |
| `design/` | Replaced. All pages are in the refined style (graphite, serif headings, IBM Plex). Four pages are new. `tokens.css` has new values. |

Your code is not in this folder and is not replaced.

## What changed, in order of importance

1. **Two tracks.** Track A (`docs/12-owner-first.md`) is the local build for the owner: futures first, then options, intraday data, no accounts, no billing, no public pages. Track B (`docs/08-roadmap.md`) is the customer product and is not started.
2. **New features in Track A:** research mode, a counted optimiser, a local results viewer, a portfolio view, and paper and live trading on the owner's IBKR account in a separate `live/` module.
3. **"Nothing uncounted" replaces "no sandbox, no optimiser".** Research runs and every sweep combination write the ledger and count as trials. Research mode never sees holdout data.
4. **First asset class is futures, intraday**, not daily US stocks. Data is cheap personal-use data; see the table in `docs/12-owner-first.md`.
5. **Design tokens changed.** Use `design/tokens.css` as it is now. Fonts are IBM Plex Sans, Source Serif 4 and IBM Plex Mono; radius is 2px.
6. **New design files:** `app-research.html`, `app-optimiser.html`, `app-portfolio.html`, `app-live-trading.html`. They carry the Track A sidebar; use it on every local page.
7. **Earlier additions, if your copy predates them:** AI usage metering in dollars, futures and prop-firm rules for trade logs, platform-source intake, the agent connection, parameter count at gate 00, live reconciliation, the report badge (`docs/01`, `03`, `04`, `06`).

## What to do with work already built

- Keep it. Report to the owner what exists, which phase it belongs to under the new Track A list, and what conflicts with the new docs.
- Anything built for accounts, billing, public pages or customer isolation: stop, leave it in place, and do not extend it. It belongs to Track B.
- Keep `workspace_id` on tables with a single local workspace, so Track B needs no rewrite.
- If the data adapter was written for daily US stocks, keep it and add the futures adapter beside it.
- Do not start `live/` before phase A4, and never before the owner has set risk limits.
