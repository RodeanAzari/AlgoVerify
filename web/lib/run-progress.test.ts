// Why it matters: the owner watches a long trial from these. A gate must never show as
// running once the ledger has closed the run, an unjudged gate must not look judged, and
// the elapsed time must stop when the run did.
import { describe, expect, it } from "vitest";

import {
  clockText,
  elapsedSeconds,
  liveGates,
  logTime,
  nowText,
  type RunProgress,
} from "./run-progress";

const ENDING = {
  kind: "run_finished",
  status: "completed",
  error: null,
  first_failed: "05",
  result_hash: "h",
};

function progress(over: Partial<RunProgress>): RunProgress {
  return {
    run_id: "r",
    strategy_id: "nq",
    trial_number: 3,
    mode: "diagnostic",
    thresholds_version: "2",
    data_until: null,
    started_at: "2026-12-19T12:00:00Z",
    ending: null,
    tracked: true,
    updated_at: "2026-12-19T12:06:14Z",
    gate: null,
    extra: null,
    gates: [],
    log: [],
    ...over,
  };
}

const judged = (gate: string, result: string, value: string | null = "1") => ({
  gate,
  result,
  statistic: "s",
  value,
  op: ">=",
  mark: "0.7",
  after_rejection: false,
  at: "2026-12-19T12:01:00Z",
});

describe("liveGates", () => {
  it("shows judged gates as judged, the measuring one as running, the rest queued", () => {
    const gates = liveGates(
      progress({ gates: [judged("00", "pass"), judged("01", "not_applicable", null)], gate: "02" }),
    );
    expect(gates.map((g) => g.state)).toEqual([
      "pass", "not applicable", "running", "queued", "queued", "queued",
      "queued", "queued", "queued", "queued", "queued", "queued",
    ]); // prettier-ignore
    expect(gates[0]).toMatchObject({ value: "1", op: ">=", mark: "0.7" });
    expect(gates[3]).toMatchObject({ value: null, mark: null });
  });

  it("never shows a gate running or queued once the ledger has closed the run", () => {
    const gates = liveGates(
      progress({ ending: ENDING, gate: "06", gates: [judged("05", "fail")] }),
    );
    expect(gates.filter((g) => g.state === "running" || g.state === "queued")).toEqual([]);
    expect(gates[5]?.state).toBe("fail");
    expect(gates[6]?.state).toBe("not run");
  });
});

describe("nowText", () => {
  it("names the gate and its extra runs, or the backtest before any gate", () => {
    expect(nowText(progress({}))).toBe("the trial's own backtest");
    expect(nowText(progress({ gate: "05", extra: { kind: "grid", done: 11, total: 50 } }))).toBe(
      "gate 05, grid runs 11 of 50",
    );
    expect(nowText(progress({ gate: null, gates: [judged("00", "pass")] }))).toBe("between gates");
    expect(nowText(progress({ tracked: false }))).toBe("not tracked");
    expect(nowText(progress({ ending: ENDING, gate: "05" }))).toBeNull();
  });
});

describe("time", () => {
  it("counts from the start while running and stops at the last update once ended", () => {
    const now = Date.parse("2026-12-19T13:02:14Z");
    expect(elapsedSeconds(progress({}), now)).toBe(3734);
    expect(elapsedSeconds(progress({ ending: ENDING }), now)).toBe(374);
    expect(elapsedSeconds(progress({ ending: ENDING, updated_at: null }), now)).toBeNull();
    expect(elapsedSeconds(progress({ started_at: "nonsense" }), now)).toBeNull();
  });
  it("writes minutes and seconds, with hours when there are any", () => {
    expect([clockText(374), clockText(3734), clockText(59.9), clockText(-5)]).toEqual([
      "6:14",
      "1:02:14",
      "0:59",
      "0:00",
    ]);
    expect(logTime("2026-12-19T12:06:14.512+00:00")).toBe("12:06:14");
    expect(logTime("bad")).toBe("--:--:--");
  });
});
