# 0069 — Home page: the system as a map, with live facts

Date: 2026-12-19. Status: accepted (owner, 18 Dec: step 5 of the UI plan; "go for it", 19 Dec). The page has no design file; per `05-web-app.md` it is built from the existing components and tokens and shown to the owner before it ships.

**Why.** The owner understood the system once it was drawn as a diagram (the static artifact "AlgoVerify system map", 18 Dec). The app opened on the strategies list.

**What.** `/app` (and `/`, which redirects there) shows the pipeline in three rows, each box with its role in one line, the live facts and a link to its page:
- **Data and the record:** the snapshots on this machine and the holdout windows; the ledger (chain verified or broken, records, thresholds version).
- **Testing:** strategies and trials, with every run the ledger has not closed linked to its live page (0068); each strategy's latest gated verdict; how many holdout reads the ledger holds.
- **Paper trading, then hand-over:** deployments by state and broker, the kill switch, reconciliations and their unexplained differences, trials monitored. All of it comes from the paper-trading server, and when that server is off the page says nothing was read, never zeros. The exit check and hand-over are terminal commands whose results are not shown yet, and the page says so.

The page re-reads itself every 10 seconds. "Overview" is the first sidebar item, and the brand links to it.

**Facts only.** The static map's "built", "not built" and "waits on you" labels would go stale in code, so they are left out. Every fact on the page is read live, and none says what to trade.

**API.** `GET /api/status`: runs with no closing event in the ledger, with their progress; the holdout windows; the number of holdout reads; snapshot folder names, never the holdout store's; the thresholds version. Paper trading stays behind its own server (rule 16).

**"Open" means the ledger has no closing event.** The first version used `run_closes`, and on the sample ledger it showed eight finished runs as open. Runs closed before 3 Dec 2026 (research runs among them) have their `run_finished` in the ledger but no `run_closes` row. The same fix applies to 0068: `RunProgress.closed` now comes from the ledger. A run closed with no ending kept shows "ending not kept", and the ledger page offers "live view" only for a trial with no closing record. An integration test removes a run's `run_closes` row, as the table stood before 3 Dec, and checks that the run reads as closed. Putting the old checks back makes it fail.

**Tested.** `tests/integration/test_viewer_progress.py`: a run listed while gate 05 measures and gone once closed; another workspace sees nothing; holdout-store snapshots never named; the regression above. `web/lib/overview.test.ts`: an untracked open run is never called running; paper trading unread when its server is off; deployments and differences counted as recorded. `web/lib/run-progress.test.ts`: a run closed with no ending. Browser tests include `/app`. Seen at 1440px and 390px on the sample stack.
