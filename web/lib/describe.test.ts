import { describe, expect, it } from "vitest";

import { changeText, modeText, rowChangeText, trialHref } from "./describe";

describe("changeText", () => {
  it("says what moved, from and to", () => {
    expect(changeText([{ name: "range_minutes", before: "48", after: "60" }])).toBe(
      "range_minutes 48 to 60",
    );
  });
  it("tells a first run from a trial that changed only its code", () => {
    expect(changeText([{ name: "a", before: null, after: "1" }])).toBe("first run");
    expect(changeText([])).toBe("parameters unchanged");
  });
  it("names added and removed parameters", () => {
    expect(
      changeText([
        { name: "a", before: "1", after: "2" },
        { name: "b", before: null, after: "3" },
        { name: "c", before: "4", after: null },
      ]),
    ).toBe("a 1 to 2; b set to 3; c removed (was 4)");
  });
});

describe("modeText and trialHref", () => {
  it("marks sweep cells and reruns", () => {
    expect(modeText({ mode: "research", sweep_id: "s", rerun_of: null })).toBe(
      "research, sweep cell",
    );
    expect(modeText({ mode: null, sweep_id: null, rerun_of: "r" })).toBe(
      "mode not recorded, rerun, same trial",
    );
  });
  it("sends gated trials to the report and research runs to research", () => {
    expect(trialHref("nq", { mode: "standard", run_id: "r1", trial_number: 7 })).toBe(
      "/app/strategies/nq/trials/7",
    );
    expect(trialHref("nq", { mode: "diagnostic", run_id: "r1", trial_number: 7 })).toBe(
      "/app/strategies/nq/trials/7",
    );
    expect(trialHref("a b", { mode: "research", run_id: "r/1", trial_number: 2 })).toBe(
      "/app/research/a%20b?run=r%2F1",
    );
  });
});

describe("rowChangeText", () => {
  const row = (
    trial_number: number,
    changes: { name: string; before: string | null; after: string | null }[],
    rerun_of: string | null = null,
  ) => ({ trial_number, changes, rerun_of });
  it("names the first trial, reruns and code-only changes", () => {
    expect(rowChangeText(row(1, []), 1)).toBe("first run");
    expect(rowChangeText(row(1, [], "r0"), 1)).toBe("rerun, nothing changed");
    expect(rowChangeText(row(2, []), 1)).toBe("parameters unchanged");
    expect(rowChangeText(row(2, [{ name: "a", before: "1", after: "2" }]), 1)).toBe("a 1 to 2");
  });
});
