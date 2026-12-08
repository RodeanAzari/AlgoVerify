import { describe, expect, it } from "vitest";

import { extent, linear, linePath, tickDigits, ticks } from "./scale";

describe("linear", () => {
  it("maps the domain ends onto the range ends, reversed ranges included", () => {
    const y = linear(0, 10, 200, 0);
    expect([y(0), y(10), y(5)]).toEqual([200, 0, 100]);
  });
  it("puts a flat domain in the middle instead of dividing by zero", () => {
    expect(linear(3, 3, 0, 100)(3)).toBe(50);
  });
});

describe("ticks", () => {
  it("uses round steps", () => {
    expect(ticks(0, 1, 5)).toEqual([0, 0.2, 0.4, 0.6, 0.8, 1]);
    expect(ticks(0, 1, 4)).toEqual([0, 0.5, 1]);
    expect(ticks(-0.35, 1.38, 4)).toEqual([0, 0.5, 1]);
    expect(ticks(999905, 1000731, 4)).toEqual([1000000, 1000500]);
  });
  it("covers negative ranges without float noise", () => {
    expect(ticks(-0.3, -0.1, 2)).toEqual([-0.3, -0.2, -0.1]);
  });
  it("handles flat and empty input", () => {
    expect(ticks(2, 2)).toEqual([2]);
    expect(ticks(Number.NaN, 1)).toEqual([]);
  });
});

describe("extent and linePath", () => {
  it("finds the ends, or nothing for no values", () => {
    expect(extent([3, -1, 2])).toEqual([-1, 3]);
    expect(extent([])).toBeUndefined();
  });
  it("starts with a move and continues with lines", () => {
    expect(linePath([[0, 1], [2.25, 3]])).toBe("M0.0,1.0L2.3,3.0"); // prettier-ignore
  });
});

describe("tickDigits", () => {
  it("prints neighbouring ticks differently, with at least two decimals", () => {
    expect(tickDigits([1, 1.5, 2])).toBe(2);
    expect(tickDigits([0.998, 1, 1.002])).toBe(3);
    expect(tickDigits([0.9995, 1, 1.0005])).toBe(4);
    expect(tickDigits([1])).toBe(2);
    expect(tickDigits([])).toBe(2);
  });
});
