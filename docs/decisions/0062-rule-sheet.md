# 0062 — The hand-over rule sheet

Date: 2026-12-18. Status: accepted. A4 step 5, the first half of the hand-over (`0057-paper-only.md`: a rule sheet and a standalone Python program).

**The command.** `make rule-sheet TRIAL=<run id>` (`python -m live.rule_sheet`); `DRAFT=1` writes it even when not ready. It runs no backtest and writes nothing to the ledger. The sheet holds strategy content, so it is written to `runs/live/handover/<trial>/` on this machine and never printed, logged or sent (rule 9); the command prints only the outcome and the path.

**Conditions for a hand-over.** All must hold, or the command refuses and names each one missing:

1. The trial ran in standard mode.
2. Gates 00 to 09 each have a result that is pass, reported (gate 08) or not applicable, and gate 09 passed.
3. The paper exit check (0061), run fresh, passes, on marks the owner set.
4. At least one paper deployment ran the trial's code and parameters, and every such deployment ran under risk limits the owner set.
5. Monitoring (0056) has a report for the trial, and its latest one has no alert.

A draft carries "DRAFT: NOT A HAND-OVER" and the list of what is missing as its first lines, and is named `rule-sheet-DRAFT.md`.

**Contents.** The rules in words, the contract and roll, each parameter with its tested range, the costs and cash the tests assumed, the risk limits of each live config the deployments used, every gate result with its statistic and mark, the exit check and monitoring results, and what was tested: code hash, data snapshot, engine, pipeline, seed and the live version's code hash.

**Rules in words.** The words are built from the spec's rule tokens and the trial's parameter values (the range end is worked out from `range_minutes`), not written by hand per trial. A token the sheet has no exact wording for is refused rather than paraphrased. Each sentence was checked against the LEAN algorithm and its live version: range from the bars ending 09:31, first close outside it up to the bar ending 15:30, one contract, one entry a session, close-out at 15:45, early closes not traded, roll 8 sessions before the last trading day.

**Not decided here.** Whether a hand-over should itself be a ledger event. It is not one now: the sheet is derived entirely from records already in the ledger and can be remade from them.

**Tested** by unit tests on the wording (range ends for 10, 30 and 60 minutes, an unworded rule, a missing parameter), on each condition alone, on mixed risk configs, and on the draft and final layouts; and through the ledger with a fake-broker deployment and a stand-in trial: refused without `--draft`, a draft listing what is missing, nothing written to the ledger. Fourteen planted bugs were each caught, one after adding the mixed-configs test. Not run on a real trial: none has reached gate 09.
