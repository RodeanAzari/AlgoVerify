// Why it matters: a run that errored or was never kept must not read as a pass (CLAUDE.md
// rule 5), and the gate bar must put each result at its own gate.
import { describe, expect, it } from "vitest";

import { endingStatus, gateMarks, noChartText, strategyStatus, verdictText } from "./status";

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

describe("verdictText", () => {
  it("never calls an errored run's empty gate list 'no gate failed' (rule 5)", () => {
    const text = verdictText(ending({ status: "error", error: "EngineError: x" }), "diagnostic");
    expect(text).toMatch(/error/);
    expect(text).not.toMatch(/No gate failed/);
  });
  it("names the first failed gate even when the run also errored", () => {
    expect(verdictText(ending({ status: "error", first_failed: "03" }), "standard")).toMatch(
      /gate 03, the first that failed\. Gates after it did not run/,
    );
  });
  it("says diagnostic runs ran on after the verdict", () => {
    expect(verdictText(ending({ first_failed: "06" }), "diagnostic")).toMatch(/after rejection/);
  });
  it("only a completed gated run with no failure reads 'no gate failed'", () => {
    expect(verdictText(ending({}), "standard")).toMatch(/^No gate failed.*not a verification/);
    expect(verdictText(ending({ status: "cancelled" }), "standard")).not.toMatch(/No gate failed/);
    expect(verdictText(ending({}), "research")).toMatch(/research run/);
    expect(verdictText(null, "standard")).toMatch(/not kept/);
  });
});

describe("noChartText", () => {
  it("is null when the run has results and a contract to draw", () => {
    expect(noChartText(ending({}), true, true)).toBeNull();
  });
  it("gives the engine error, cut short, when an error left no results", () => {
    const long = `EngineError: orders not filled: [${Array.from({ length: 500 }, (_, i) => i).join(", ")}]`;
    const text = noChartText(ending({ status: "error", error: long }), false, true) ?? "";
    expect(text).toMatch(/engine error/);
    expect(text).toContain("EngineError: orders not filled: [0, 1, 2");
    expect(text).toContain("…");
    expect(text.length).toBeLessThan(260);
  });
  it("shows a short error whole, without an ellipsis", () => {
    const text = noChartText(ending({ status: "error", error: "EngineError: x" }), false, true);
    expect(text).toContain("(EngineError: x)");
    expect(text).not.toContain("…");
  });
  it("says why for a run with no contract, no ending, or a cancel", () => {
    expect(noChartText(ending({}), true, false)).toMatch(/no futures contract/);
    expect(noChartText(null, false, true)).toMatch(/not kept/);
    expect(noChartText(ending({ status: "cancelled" }), false, true)).toMatch(/cancelled/);
    expect(noChartText(ending({ status: "error" }), false, true)).toMatch(/no message recorded/);
  });
});
