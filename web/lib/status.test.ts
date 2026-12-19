// Why it matters: a run that errored or was never kept must not read as a pass (CLAUDE.md
// rule 5), and the gate bar must put each result at its own gate.
import { describe, expect, it } from "vitest";

import { endingStatus, gateMarks, strategyStatus } from "./status";

const ending = (over: Partial<Parameters<typeof endingStatus>[0] & object>) => ({
  kind: "run_finished",
  status: "completed",
  error: null,
  first_failed: null,
  result_hash: null,
  ...over,
});

describe("endingStatus", () => {
  it("names the first failed gate", () => {
    expect(endingStatus(ending({ first_failed: "06" }))).toEqual({
      shape: "fail",
      label: "rejected 06",
    });
  });
  it("never shows an error as a pass", () => {
    expect(endingStatus(ending({ status: "error" })).shape).toBe("fail");
    expect(endingStatus(ending({ status: "error", first_failed: "03" })).label).toBe("rejected 03");
  });
  it("keeps cancelled and unknown endings apart from passes", () => {
    expect(endingStatus(ending({ kind: "run_cancelled", status: "cancelled" })).shape).toBe(
      "plain",
    );
    expect(endingStatus(null)).toEqual({ shape: "none", label: "ending not kept" });
  });
  it("only a completed gated run with no failure reads as no gate failed", () => {
    expect(endingStatus(ending({}), "standard")).toEqual({
      shape: "pass",
      label: "no gate failed",
    });
    expect(endingStatus(ending({}), "diagnostic").shape).toBe("pass");
  });
  it("a research run never ran the gates, so it never reads as a pass", () => {
    expect(endingStatus(ending({}), "research")).toEqual({
      shape: "reported",
      label: "completed, no gates",
    });
    expect(endingStatus(ending({})).shape).toBe("reported");
  });
  it("a strategy with no gated run is research only", () => {
    expect(strategyStatus(null).label).toBe("research only");
  });
});

describe("gateMarks", () => {
  const row = (gate: string, result: string) => ({
    gate,
    result,
    statistic: null,
    value: null,
    op: null,
    mark: null,
    after_rejection: false,
    details: {},
  });

  it("has twelve positions in gate order, whatever order the rows come in", () => {
    const marks = gateMarks([row("06", "fail"), row("00", "pass"), row("01", "not_applicable")]);
    expect(marks.map((m) => m.gate)).toEqual([
      "00", "01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11",
    ]); // prettier-ignore
    expect(marks[0]?.mark).toBe("pass");
    expect(marks[1]?.mark).toBe("blank");
    expect(marks[2]?.mark).toBe("none");
    expect(marks[6]?.mark).toBe("fail");
  });
  it("shows error, reported and not run distinctly", () => {
    const marks = gateMarks([row("03", "error"), row("05", "reported"), row("07", "not_run")]);
    expect([marks[3]?.mark, marks[5]?.mark, marks[7]?.mark]).toEqual(["error", "reported", "none"]);
  });
});
