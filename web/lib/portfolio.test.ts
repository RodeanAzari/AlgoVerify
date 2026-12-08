import { describe, expect, it } from "vitest";

import { chosenAddition, dateSpan, memberStatus, portfolioQuery } from "./portfolio";

describe("portfolioQuery", () => {
  it("keeps members and weights in order and encodes them", () => {
    expect(portfolioQuery({ member: ["a", "b c"], weight: ["3", "1"] })).toBe(
      "?member=a&member=b+c&weight=3&weight=1",
    );
  });
  it("is empty with no members, so the API picks its default", () => {
    expect(portfolioQuery({})).toBe("");
  });
  it("takes a single member given once", () => {
    expect(portfolioQuery({ member: "r1" })).toBe("?member=r1");
  });
});

describe("memberStatus", () => {
  it("shows research as reported, gates passed in blue and failures filled", () => {
    expect(memberStatus("research").shape).toBe("reported");
    expect(memberStatus("passed 09")).toEqual({ shape: "pass", label: "passed 09" });
    expect(memberStatus("cleared 00-08").shape).toBe("pass");
    expect(memberStatus("failed 06")).toEqual({ shape: "fail", label: "failed 06" });
    expect(memberStatus("error 09").shape).toBe("fail");
    expect(memberStatus("something new").shape).toBe("plain");
  });
});

describe("chosenAddition", () => {
  const additions = [{ strategy_id: "a" }, { strategy_id: "b" }];
  it("shows the named member, else the last", () => {
    expect(chosenAddition(additions, "a")).toBe(additions[0]);
    expect(chosenAddition(additions, undefined)).toBe(additions[1]);
    expect(chosenAddition(additions, "nope")).toBe(additions[1]);
    expect(chosenAddition([], "a")).toBeUndefined();
  });
});

describe("dateSpan", () => {
  it("names the first and last overlapping session", () => {
    expect(dateSpan(["2024-01-02", "2024-01-03", "2024-02-01"])).toBe("2024-01-02 to 2024-02-01");
    expect(dateSpan(["2024-01-02"])).toBe("2024-01-02");
    expect(dateSpan([])).toBe("-");
  });
});
