// Why it matters: the owner reads why a strategy stopped off these words and charts. An
// error that reads like a pass, a mark that is not the one the gate used, numbers that do
// not match what the gate recorded, or a recorded shape that is silently dropped, would
// each mislead them. And no gate's words may say what to trade (CLAUDE.md rule 11).
import { describe, expect, it } from "vitest";

import type { GateRow } from "./api";
import { type BarsSpec, evidence, flatFacts, fmt, num, type RangeSpec } from "./gate-evidence";

function row(gate: string, over: Partial<GateRow>): GateRow {
  return {
    gate,
    result: "fail",
    statistic: null,
    value: null,
    op: null,
    mark: null,
    after_rejection: false,
    details: {},
    ...over,
  };
}

// Shapes as the futures gates record them (pipeline/gates/*.py), with made-up numbers.
const G00 = row("00", {
  statistic: "independent_trades",
  value: "122",
  op: ">=",
  mark: "200",
  details: {
    checks: {
      full_calendar_years: { op: ">=", mark: "5", value: "0", result: "fail" },
      lookahead_trade_match: { op: ">=", mark: "1", value: "1", result: "pass" },
    },
    lookahead_reruns: [{ cut: "2024-03-01", fills_rerun: 82, fills_agreeing: 82 }],
  },
});
const G02 = row("02", {
  statistic: "p_value_vs_random_entries",
  value: "0.1778822117788221177882211779",
  op: "<=",
  mark: "0.05",
  details: { n_draws: 10000, n_trades: 122, n_draws_at_or_above: 1778, slippage_ticks: 1 },
});
const G03 = row("03", {
  statistic: "sharpe_at_2x_cost",
  value: "-2.3571",
  op: ">",
  mark: "0",
  details: {
    n_fills: 244,
    sharpe_at_3x_cost: "-4.037",
    sharpe_one_bar_late: "-0.586",
    break_even_cost_multiple: "0.6",
    fills_not_delayed: 0,
  },
});
const G04 = row("04", {
  value: "0",
  op: ">=",
  mark: "0.7",
  details: { n_neighbours: 2, n_profitable: 0, step_fraction_of_range: "0.1" },
});
const G05 = row("05", {
  value: "0.362",
  op: "<=",
  mark: "0.3",
  details: {
    n_configurations: 50,
    n_combinations: 12870,
    walk_forward: {
      folds: 15,
      in_sample_sharpe_annualised_mean: "3.52",
      out_of_sample_sharpe_annualised: "1.25",
    },
  },
});
const G06 = row("06", {
  value: "0.161",
  op: ">=",
  mark: "0.95",
  details: {
    sharpe: "-0.0425",
    expected_max_sharpe: "0.0465",
    n_trials: 2,
    permutation_test: { p_value: "0.2574", at_or_above: 25, n_permutations: 100 },
  },
});
const G07 = row("07", {
  value: "1",
  op: "<=",
  mark: "0.5",
  details: {
    years: [{ year: 2024, pnl: "-759.0" }],
    total_pnl: "-759.0",
    total_not_positive: true,
    crisis_periods: [
      { name: "covid_2020", coverage: "not_in_window" },
      { name: "bear_market_2022", coverage: "full", pnl: "-120" },
    ],
    volatility_regimes: {
      terciles: { low: { pnl: "707.5" }, mid: { pnl: "-433.0" }, high: { pnl: "-663.0" } },
    },
  },
});
const G08 = row("08", {
  result: "reported",
  op: "report",
  details: {
    n_paths: 10000,
    n_sessions: 126,
    ruin: { share_of_paths: "0.0", level_share_of_cash: "0.5" },
    sizing: { max_contracts: 53, drawdown_budget_share_of_cash: "0.2" },
    drawdown: {
      p05: { dollars: "892.975" },
      p50: { dollars: "1907.75" },
      p95: { dollars: "3744.77" },
    },
  },
});
const G09 = row("09", {
  value: "0.31",
  op: ">=",
  mark: "0.05",
  result: "pass",
  details: {
    holdout_sharpe: "0.021",
    window_sharpe_p05: "-0.05",
    window_sharpe_p50: "0.03",
    window_sharpe_p95: "0.11",
  },
});
const ALL = [G00, G02, G03, G04, G05, G06, G07, G08, G09];

const text = (r: GateRow, sharpe: number | null = null) => evidence(r, sharpe).words.join(" ");

describe("num", () => {
  it("reads JSON numbers and decimal strings, and nothing else", () => {
    expect(num(3)).toBe(3);
    expect(num("-0.5")).toBe(-0.5);
    for (const x of ["", " ", "abc", null, undefined, true, {}, [], Number.NaN, Infinity])
      expect(num(x)).toBeNull();
  });
});

describe("fmt", () => {
  it("writes shares whole when they are, a drawdown without a sign, money with one", () => {
    expect([fmt(0.7, "share"), fmt(0.362, "share"), fmt(0, "share"), fmt(1, "share")]).toEqual([
      "70%",
      "36.2%",
      "0%",
      "100%",
    ]);
    expect([fmt(1499.6, "loss"), fmt(-1499.6, "loss")]).toEqual(["$1,500", "$1,500"]);
    expect([fmt(-759, "dollars"), fmt(708, "dollars")]).toEqual(["-$759", "+$708"]);
  });
});

describe("evidence", () => {
  it("says an error could not run, with its reason, and never draws it", () => {
    const e = evidence(row("05", { result: "error", details: { error: "one run per case" } }));
    expect(e.words.join(" ")).toContain("could not run: one run per case");
    expect(e.words.join(" ")).toContain("never a pass");
    expect(e.chart).toBeNull();
    expect(text(row("05", { result: "error" }))).toContain("no reason was recorded");
  });

  it("takes the mark from the row the gate recorded, not from this file", () => {
    expect(text(G02)).toContain("mark of ≤ 0.050");
    expect(text({ ...G02, mark: "0.01" })).toContain("mark of ≤ 0.010");
    const chart = evidence({ ...G04, mark: "0.6" }).chart as BarsSpec;
    expect(chart.mark).toEqual({ value: 0.6, label: "mark ≥ 60%" });
  });

  it("gives gate 02's counts and p-value as recorded", () => {
    expect(text(G02)).toContain("Draws 10,000 strategies that enter at random");
    expect(text(G02)).toContain("1,778 of them did as well or better: p = 0.178");
  });

  it("says gate 03 lost money at stated costs only when break-even is below 1", () => {
    expect(text(G03)).toContain(
      "breaks even at 0.6 times its stated costs: at the stated costs it lost money",
    );
    const above = { ...G03, details: { ...G03.details, break_even_cost_multiple: "1.8" } };
    expect(text(above)).toContain("breaks even at 1.8 times");
    expect(text(above)).not.toContain("lost money");
    const even = { ...G03, details: { ...G03.details, break_even_cost_multiple: "1.00" } };
    expect(text(even)).toContain("breaks even at 1.0 times its stated costs.");
    expect(text(even)).not.toContain("lost money");
  });

  it("draws gate 03's Sharpe at each cost, starting from the run's own", () => {
    const chart = evidence(G03, 0.4).chart as BarsSpec;
    expect(chart.bars.map((b) => [b.label, b.value])).toEqual([
      ["stated costs", 0.4],
      ["2x costs", -2.3571],
      ["3x costs", -4.037],
      ["one bar late", -0.586],
    ]);
    expect(chart.mark?.value).toBe(0);
    expect((evidence(G03).chart as BarsSpec).bars[0]?.label).toBe("2x costs");
  });

  it("shows gate 05's walk-forward in sample as backtest and out of sample as out-of-sample", () => {
    const chart = evidence(G05).chart as BarsSpec;
    expect(chart.bars.map((b) => [b.value, b.series])).toEqual([
      [3.52, "backtest"],
      [1.25, "oos"],
    ]);
    const noWf = evidence({ ...G05, details: { n_configurations: 50 } }).chart as BarsSpec;
    expect(noWf.bars).toEqual([{ label: "overfit probability", value: 0.362, series: "backtest" }]);
  });

  it("sets gate 06's Sharpe beside the best expected by chance, drawn as chance", () => {
    const chart = evidence(G06).chart as BarsSpec;
    expect(chart.bars).toEqual([
      { label: "this run", value: -0.0425, series: "backtest" },
      { label: "best of 2 by chance", value: 0.0465, series: "null" },
    ]);
    expect(text(G06)).toContain("25 of 100 shuffled markets");
  });

  it("explains gate 07's 100% when the total was a loss, and lists years and crises", () => {
    const e = evidence(G07);
    expect(e.words.join(" ")).toContain("The total was -$759, not a profit");
    expect((e.chart as BarsSpec).bars.map((b) => b.label)).toEqual([
      "2024",
      "low volatility",
      "mid volatility",
      "high volatility",
    ]);
    expect(e.facts).toEqual([
      ["bear market 2022", "full, -$120"],
      ["Crisis periods not in the tested window", "covid 2020"],
    ]);
    const profit = { ...G07, details: { ...G07.details, total_not_positive: false } };
    expect(text(profit)).not.toContain("not a profit");
  });

  it("gives gate 08's drawdown range as recorded and says it never fails", () => {
    const e = evidence(G08);
    const chart = e.chart as RangeSpec;
    expect([chart.low, chart.mid, chart.high]).toEqual([892.975, 1907.75, 3744.77]);
    expect(e.words.join(" ")).toContain("never fails");
    expect(e.words.join(" ")).toContain("from $893 to $3,745");
  });

  it("marks gate 09's holdout Sharpe on the development range", () => {
    const chart = evidence(G09).chart as RangeSpec;
    expect(chart.point).toEqual({ value: 0.021, label: "holdout" });
    expect([chart.low, chart.high]).toEqual([-0.05, 0.11]);
  });

  it("lists what was recorded when the shape is not one it knows", () => {
    const odd = row("04", {
      statistic: "profitable_neighbours_share",
      value: "0.5",
      op: ">=",
      mark: "0.7",
      details: { noise: "0.01", inner: { a: 1, deeper: { b: 2 } }, list: [1, 2] },
    });
    const e = evidence(odd);
    expect(e.chart).toBeNull();
    expect(e.words.join(" ")).toContain("profitable neighbours share: 0.5");
    expect(e.facts).toEqual([
      ["noise", "0.01"],
      ["inner: a", "1"],
    ]);
    expect(evidence(row("11", { details: { x: 1 } })).facts).toEqual([["x", "1"]]);
  });

  it("never says what to trade", () => {
    const advice = /\b(buy|sell|hold|good|bad|should|recommend|safe|risky)\b/i;
    for (const r of ALL) expect(text(r, 1)).not.toMatch(advice);
  });
});

describe("flatFacts", () => {
  it("stops at the limit", () => {
    const many = Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`k${i}`, i]));
    expect(flatFacts(many)).toHaveLength(24);
  });
});
