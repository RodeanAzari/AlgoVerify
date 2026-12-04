// Hand-worked cases for the one formatting module (docs/05). A wrong sign or a dropped
// digit here misstates every number on every page.
import { describe, expect, it } from "vitest";

import { count, decimal, dollars, percent, shortHash, stat, utc } from "./format";

describe("stat", () => {
  it("rounds to two decimals and keeps the sign", () => {
    expect(stat(1.3846669)).toBe("1.38");
    expect(stat(-0.0912)).toBe("-0.09");
    expect(stat(0.005)).toBe("0.01");
  });
  it("never shows a negative zero", () => {
    expect(stat(-0.001)).toBe("0.00");
  });
  it("shows a dash for missing values", () => {
    expect(stat(null)).toBe("-");
    expect(stat(Number.NaN)).toBe("-");
    expect(stat(Number.POSITIVE_INFINITY)).toBe("-");
  });
});

describe("count and decimal", () => {
  it("groups thousands", () => {
    expect(count(1204)).toBe("1,204");
    expect(count(999)).toBe("999");
    expect(count(1000000)).toBe("1,000,000");
  });
  it("keeps the digits of a decimal string exactly", () => {
    expect(decimal("5221.75")).toBe("5,221.75");
    expect(decimal("12345678.000001")).toBe("12,345,678.000001");
    expect(decimal("-6.00", { signed: true })).toBe("-6.00");
    expect(decimal("10.25", { signed: true })).toBe("+10.25");
    expect(decimal("0.00", { signed: true })).toBe("0.00");
    expect(decimal("-0", { signed: true })).toBe("0");
  });
  it("rejects what is not a decimal", () => {
    expect(() => decimal("1e5")).toThrow();
    expect(() => decimal("")).toThrow();
  });
});

describe("dollars", () => {
  it("rounds half away from zero to whole dollars, signed", () => {
    expect(dollars("483.00")).toBe("+$483");
    expect(dollars("-306.4")).toBe("-$306");
    expect(dollars("-306.5")).toBe("-$307");
    expect(dollars("999.5")).toBe("+$1,000");
    expect(dollars("0.4")).toBe("$0");
    expect(dollars("-0.4")).toBe("$0");
  });
});

describe("percent, hashes and times", () => {
  it("turns a fraction into a percentage", () => {
    expect(percent("-0.098")).toBe("-9.8%");
    expect(percent(0.114)).toBe("11.4%");
    expect(percent("0")).toBe("0.0%");
  });
  it("shortens a hash to its ends", () => {
    expect(shortHash("a41c77e0" + "0".repeat(52) + "9b3d")).toBe("a41c77e0..9b3d");
    expect(shortHash(null)).toBe("-");
  });
  it("shows times in UTC whatever the machine's zone", () => {
    expect(utc("2026-12-04T19:36:34.966989Z")).toBe("2026-12-04 19:36 UTC");
    expect(utc("2026-12-04T23:30:00-05:00")).toBe("2026-12-05 04:30 UTC");
    expect(() => utc("yesterday")).toThrow();
  });
});
