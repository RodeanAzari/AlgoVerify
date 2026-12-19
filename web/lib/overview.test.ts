// Why it matters: the home page is the owner's first look at the system. It must say a
// run nobody tracks is unknown, not running; that paper trading is unread when its
// server is off, not empty; and count deployments and differences exactly as recorded.
import { describe, expect, it } from "vitest";

import { type Overview, paperLines, runText, type RunningRun } from "./overview";

function run(over: Partial<RunningRun>): RunningRun {
  return {
    run_id: "r",
    strategy_id: "nq",
    trial_number: 2,
    mode: "diagnostic",
    started_at: "2026-12-19T12:00:00Z",
    tracked: true,
    gate: null,
    extra: null,
    updated_at: null,
    ...over,
  };
}

function deployment(
  over: Partial<Overview["deployments"][number]>,
): Overview["deployments"][number] {
  return {
    deployment_id: "d",
    strategy_id: "nq",
    broker: "ibkr-paper",
    started_at: "2026-12-10T14:00:00Z",
    stopped_at: null,
    stop_reason: null,
    fills: 0,
    config_version: 1,
    risk_set_by_owner: false,
    limits: { max_position: 1, max_daily_loss: 500, max_open_orders: 2 },
    reconciliation: null,
    ...over,
  };
}

const summary = {
  report: 9,
  sessions: 3,
  not_rerun: 0,
  matched: 10,
  missed: 0,
  extra: 0,
  unfilled: 0,
  unexplained: 2,
  mean_ticks: "0.5",
  partial_end: false,
};

describe("runText", () => {
  it("names the gate and its extra runs", () => {
    expect(
      runText(run({ gate: "06", extra: { kind: "permutations", done: 83, total: 100 } })),
    ).toBe("gate 06, permuted markets 83 of 100");
    expect(runText(run({ gate: "04" }))).toBe("gate 04");
    expect(runText(run({}))).toBe("backtest or between gates");
  });
  it("never calls an untracked open run running", () => {
    const text = runText(run({ tracked: false, gate: "05" }));
    expect(text).toBe("progress not tracked; the ledger has not closed it");
    expect(text).not.toMatch(/\brunning\b/);
  });
});

describe("paperLines", () => {
  it("says nothing is read when the server is off, rather than showing zeros", () => {
    const lines = paperLines(null);
    expect(lines).toEqual(["The paper-trading server is not running, so nothing here is read."]);
  });

  it("counts deployments by state and broker, and differences as recorded", () => {
    const lines = paperLines({
      deployments: [
        deployment({}),
        deployment({
          broker: "simulated",
          stopped_at: "2026-12-11T20:00:00Z",
          reconciliation: summary,
        }),
        deployment({
          stopped_at: "2026-12-12T20:00:00Z",
          reconciliation: { ...summary, unexplained: 1 },
        }),
      ],
      last_kill_switch: { requested_at: "2026-12-12T15:30:00Z", deployments: 1 },
      monitoring: [],
    });
    expect(lines).toEqual([
      "1 deployment running, 3 in all (2 on ibkr-paper, 1 on simulated).",
      "2 deployments reconciled, 3 unexplained differences.",
      "0 trials monitored.",
      "Kill switch last used 2026-12-12.",
    ]);
  });

  it("says when nothing is on record", () => {
    expect(paperLines({ deployments: [], last_kill_switch: null, monitoring: [] })).toEqual([
      "No deployment on record.",
      "0 deployments reconciled, 0 unexplained differences.",
      "0 trials monitored.",
      "Kill switch never used.",
    ]);
  });
});
