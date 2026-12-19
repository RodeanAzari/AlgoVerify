// Why it matters: the owner reads where a strategy made and lost money off these marks.
// A trade drawn on the wrong bar, or a session bar labelled with the day before, or a
// "worst trades" list that is not the worst, would point them at the wrong place.
import { describe, expect, it } from "vitest";

import {
  around,
  barOf,
  type ChartTrade,
  nyText,
  ordered,
  SESSION,
  sessionOf,
  summary,
} from "./trades";

const at = (iso: string) => Date.parse(iso) / 1000;

function trade(
  n: number,
  entry: string,
  net: number | null,
  points: number | null = net,
): ChartTrade {
  return {
    n,
    side: "long",
    quantity: 1,
    entry: at(entry),
    entryPrice: 100,
    exit: at(entry) + 600,
    exitPrice: 101,
    points,
    net,
  };
}

describe("sessionOf", () => {
  it("dates a session by the day it closes: 18:00 New York starts the next date", () => {
    // 4 March 2024, winter time (UTC-5).
    expect(sessionOf(at("2024-03-04T14:30:00Z"))).toBe(at("2024-03-04T00:00:00Z")); // 09:30 NY
    expect(sessionOf(at("2024-03-04T22:59:00Z"))).toBe(at("2024-03-04T00:00:00Z")); // 17:59 NY
    expect(sessionOf(at("2024-03-04T23:00:00Z"))).toBe(at("2024-03-05T00:00:00Z")); // 18:00 NY
    // Summer time (UTC-4): 18:00 NY is 22:00 UTC.
    expect(sessionOf(at("2024-07-08T22:00:00Z"))).toBe(at("2024-07-09T00:00:00Z"));
    expect(sessionOf(at("2024-07-08T21:59:00Z"))).toBe(at("2024-07-08T00:00:00Z"));
  });
});

describe("barOf", () => {
  const five = [at("2024-03-04T14:30:00Z"), at("2024-03-04T14:35:00Z"), at("2024-03-04T14:45:00Z")];
  it("finds the five-minute bar holding a time, including across a gap", () => {
    expect(barOf(at("2024-03-04T14:30:00Z"), five, 5)).toBe(five[0]);
    expect(barOf(at("2024-03-04T14:34:59Z"), five, 5)).toBe(five[0]);
    expect(barOf(at("2024-03-04T14:41:00Z"), five, 5)).toBe(five[1]);
    expect(barOf(at("2024-03-04T14:49:59Z"), five, 5)).toBe(five[2]);
  });
  it("returns null outside the bars", () => {
    expect(barOf(at("2024-03-04T14:29:59Z"), five, 5)).toBeNull();
    expect(barOf(at("2024-03-04T14:50:00Z"), five, 5)).toBeNull();
    expect(barOf(0, [], 5)).toBeNull();
  });
  it("puts a trade on its session's bar, never the calendar day's", () => {
    const days = [at("2024-03-04T00:00:00Z"), at("2024-03-05T00:00:00Z")];
    expect(barOf(at("2024-03-04T15:00:00Z"), days, SESSION)).toBe(days[0]);
    expect(barOf(at("2024-03-04T23:30:00Z"), days, SESSION)).toBe(days[1]); // evening session
    expect(barOf(at("2024-03-05T23:30:00Z"), days, SESSION)).toBeNull();
  });
});

describe("ordered and summary", () => {
  const trades = [
    trade(1, "2024-03-01T15:00:00Z", 120),
    trade(2, "2024-03-02T15:00:00Z", -300),
    trade(3, "2024-03-03T15:00:00Z", 0),
    trade(4, "2024-03-04T15:00:00Z", 450),
    trade(5, "2024-03-05T15:00:00Z", null, null), // still open
  ];
  it("lists the best and worst first, open trades last", () => {
    expect(ordered(trades, "best").map((t) => t.n)).toEqual([4, 1, 3, 2, 5]);
    expect(ordered(trades, "worst").map((t) => t.n)).toEqual([2, 3, 1, 4, 5]);
    expect(ordered([...trades].reverse(), "time").map((t) => t.n)).toEqual([1, 2, 3, 4, 5]);
  });
  it("counts winners and losers, leaving a flat trade as neither", () => {
    const s = summary(trades);
    expect([s.closed, s.winners, s.losers]).toEqual([4, 2, 1]);
    expect([s.best?.n, s.worst?.n, s.averageWin, s.averageLoss]).toEqual([4, 2, 285, -300]);
    expect(s.inDollars).toBe(true);
  });
  it("falls back to points when the run has no dollar figures", () => {
    const s = summary([
      trade(1, "2024-03-01T15:00:00Z", null, 2.5),
      trade(2, "2024-03-02T15:00:00Z", null, -1),
    ]);
    expect([s.inDollars, s.winners, s.losers, s.averageWin]).toEqual([false, 1, 1, 2.5]);
  });
});

describe("labels and zoom", () => {
  it("shows New York time, summer and winter", () => {
    expect(nyText(at("2024-03-04T14:47:00Z"))).toBe("04 Mar 2024, 09:47");
    expect(nyText(at("2024-07-08T13:30:00Z"))).toBe("08 Jul 2024, 09:30");
  });
  it("zooms from an hour before entry to an hour after exit", () => {
    const t = trade(1, "2024-03-04T15:00:00Z", 10);
    expect(around(t)).toEqual({ from: t.entry - 3600, to: t.entry + 600 + 3600 });
  });
});
