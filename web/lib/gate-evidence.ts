// Each gate's evidence in plain words, from what the gate recorded (decision 0067). Pure
// functions, tested in gate-evidence.test.ts. Details differ by gate and market and are
// read only by the keys known here; anything else falls back to a plain list of what was
// recorded, so a shape this file does not know is shown, never hidden or guessed at.
// Words describe the test and its result; they never say what to trade (CLAUDE.md rule 11).
import type { GateRow } from "./api";
import { count, dollars, percent, stat } from "./format";

/** How a chart's numbers read. */
// "loss" is an amount lost, such as a drawdown: shown without a sign.
export type Unit = "sharpe" | "sharpe-session" | "dollars" | "loss" | "share" | "count" | "p";
/** Series colour by kind of test (docs/05): backtest blue, out-of-sample aqua,
 * Monte Carlo violet, chance and benchmarks muted grey. */
export type Series = "backtest" | "oos" | "mc" | "null";

export interface Bar {
  label: string;
  value: number;
  series: Series;
}

export interface BarsSpec {
  kind: "bars";
  title: string;
  unit: Unit;
  bars: Bar[];
  mark?: { value: number; label: string };
}

export interface RangeSpec {
  kind: "range";
  title: string;
  unit: Unit;
  low: number;
  mid: number;
  high: number;
  ends: [string, string]; // what low and high are, e.g. "5th" and "95th percentile"
  point?: { value: number; label: string };
}

export interface Evidence {
  words: string[];
  facts: [string, string][];
  chart: BarsSpec | RangeSpec | null;
}

type Obj = Record<string, unknown>;

function obj(x: unknown): Obj | null {
  return typeof x === "object" && x !== null && !Array.isArray(x) ? (x as Obj) : null;
}

/** A number from a JSON number or a decimal string; null for anything else. */
export function num(x: unknown): number | null {
  if (typeof x === "number") return Number.isFinite(x) ? x : null;
  if (typeof x === "string" && x.trim() !== "") {
    const n = Number(x);
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

const OP: Record<string, string> = { ">=": "≥", ">": ">", "<=": "≤", "<": "<" };

/** A value in its unit, for words and axes. */
export function fmt(value: number, unit: Unit): string {
  switch (unit) {
    case "sharpe":
      return stat(value);
    case "sharpe-session":
      return stat(value, 3);
    case "dollars":
      return dollars(String(Math.round(value)));
    case "loss":
      return `$${count(Math.abs(Math.round(value)))}`;
    case "share": {
      const whole = Math.abs(value * 100 - Math.round(value * 100)) < 1e-9;
      return percent(value, whole ? 0 : 1);
    }
    case "count":
      return count(value);
    case "p":
      return stat(value, 3);
  }
}

/** "≥ 200" from the row's own op and mark, formatted in the unit. */
function markText(row: GateRow, unit: Unit): string {
  const m = num(row.mark);
  const op = row.op ? (OP[row.op] ?? row.op) : "";
  return m === null ? (row.mark ?? "-") : `${op} ${fmt(m, unit)}`;
}

function resultWord(row: GateRow): string {
  return row.result === "pass" ? "passed" : row.result === "fail" ? "failed" : row.result;
}

/** The row's value against its mark, as a one-bar chart: where the result sits. */
function againstMark(row: GateRow, label: string, unit: Unit): BarsSpec | null {
  const v = num(row.value);
  const m = num(row.mark);
  if (v === null) return null;
  return {
    kind: "bars",
    title: `${label} against the pass mark`,
    unit,
    bars: [{ label, value: v, series: "backtest" }],
    ...(m === null ? {} : { mark: { value: m, label: `mark ${markText(row, unit)}` } }),
  };
}

function words(name: string): string {
  return name.replaceAll("_", " ");
}

/** Every scalar the gate recorded, one level of nesting spelled out, for the fallback. */
export function flatFacts(details: Obj, limit = 24): [string, string][] {
  const out: [string, string][] = [];
  const show = (x: unknown) =>
    typeof x === "string" ? x : typeof x === "number" || typeof x === "boolean" ? String(x) : null;
  for (const [k, v] of Object.entries(details)) {
    const s = show(v);
    if (s !== null) out.push([words(k), s]);
    const inner = obj(v);
    if (inner) {
      for (const [k2, v2] of Object.entries(inner)) {
        const s2 = show(v2);
        if (s2 !== null) out.push([`${words(k)}: ${words(k2)}`, s2]);
      }
    }
  }
  return out.slice(0, limit);
}

function fallback(row: GateRow): Evidence {
  const value = row.value === null ? "no value" : row.value;
  return {
    words: [
      row.statistic
        ? `${words(row.statistic)}: ${value}, mark ${markText(row, "p")}; the gate ${resultWord(row)}.`
        : `The gate ${resultWord(row)}.`,
    ],
    facts: flatFacts(row.details),
    chart: null,
  };
}

const CHECK_NAMES: Record<string, string> = {
  full_calendar_years: "Full calendar years of data",
  lookahead_trade_match: "Share of trades unchanged when later data is cut away",
};

function gate00(row: GateRow, d: Obj): Evidence | null {
  const v = num(row.value);
  if (v === null) return null;
  const out: string[] = [
    `Counts the trades that do not overlap, per parameter tuned: ${fmt(v, "count")}, against a mark of ${markText(row, "count")}.`,
  ];
  const checks = obj(d.checks);
  for (const [key, c] of Object.entries(checks ?? {})) {
    const check = obj(c);
    if (!check) continue;
    const op = typeof check.op === "string" ? (OP[check.op] ?? check.op) : "";
    out.push(
      `${CHECK_NAMES[key] ?? words(key)}: ${String(check.value)} (mark ${op} ${String(check.mark)}), ${String(check.result)}.`,
    );
  }
  const facts: [string, string][] = [];
  if (Array.isArray(d.lookahead_reruns)) {
    for (const r of d.lookahead_reruns) {
      const rerun = obj(r);
      if (!rerun) continue;
      facts.push([
        `Rerun with data cut at ${String(rerun.cut)}`,
        `${String(rerun.fills_agreeing)} of ${String(rerun.fills_rerun)} fills agree`,
      ]);
    }
  }
  return { words: out, facts, chart: againstMark(row, "independent trades", "count") };
}

function gate01(row: GateRow, d: Obj): Evidence | null {
  if (!Array.isArray(d.cases)) return null;
  const facts: [string, string][] = d.cases.map((c, i) => {
    const k = obj(c) ?? {};
    return [
      `Case ${i + 1}`,
      `${String(k.matched)} of ${String(k.expected)} expected fills matched, ${String(k.produced)} made`,
    ];
  });
  const v = num(row.value);
  return {
    words: [
      `Runs the strategy on hand-made markets whose right fills are known, and compares: ${v === null ? "-" : fmt(v, "share")} of fills match, against a mark of ${markText(row, "share")}.`,
    ],
    facts,
    chart: againstMark(row, "fills matched", "share"),
  };
}

function gate02(row: GateRow, d: Obj): Evidence | null {
  const draws = num(d.n_draws);
  const above = num(d.n_draws_at_or_above);
  const trades = num(d.n_trades);
  const v = num(row.value);
  if (draws === null || above === null || v === null) return null;
  const out = [
    `Draws ${fmt(draws, "count")} strategies that enter at random${trades === null ? "" : `, with the same ${fmt(trades, "count")} trades' holding times`} and the same costs.`,
    `${fmt(above, "count")} of them did as well or better: p = ${fmt(v, "p")}, against a mark of ${markText(row, "p")}.`,
  ];
  const facts: [string, string][] = [];
  if (d.commission_per_contract !== undefined)
    facts.push(["Commission per contract per side", `$${String(d.commission_per_contract)}`]);
  if (d.slippage_ticks !== undefined) facts.push(["Slippage", `${String(d.slippage_ticks)} tick`]);
  return { words: out, facts, chart: againstMark(row, "p-value", "p") };
}

function gate03(row: GateRow, d: Obj, sharpe: number | null): Evidence | null {
  const x2 = num(row.value);
  const x3 = num(d.sharpe_at_3x_cost);
  const late = num(d.sharpe_one_bar_late);
  if (x2 === null) return null;
  const out = [
    `Reprices the run's${num(d.n_fills) === null ? "" : ` ${fmt(num(d.n_fills) ?? 0, "count")}`} fills at higher costs, and one bar late.`,
    `Sharpe at twice the costs: ${fmt(x2, "sharpe")}, against a mark of ${markText(row, "sharpe")}.`,
  ];
  const be = num(d.break_even_cost_multiple);
  if (be !== null)
    out.push(
      be < 1
        ? `It breaks even at ${stat(be, 1)} times its stated costs: at the stated costs it lost money.`
        : `It breaks even at ${stat(be, 1)} times its stated costs.`,
    );
  const notDelayed = num(d.fills_not_delayed);
  if (notDelayed !== null && notDelayed > 0)
    out.push(`${fmt(notDelayed, "count")} fills could not be moved a bar later and were kept.`);
  const bars: Bar[] = [];
  if (sharpe !== null) bars.push({ label: "stated costs", value: sharpe, series: "backtest" });
  bars.push({ label: "2x costs", value: x2, series: "backtest" });
  if (x3 !== null) bars.push({ label: "3x costs", value: x3, series: "backtest" });
  if (late !== null) bars.push({ label: "one bar late", value: late, series: "backtest" });
  const m = num(row.mark);
  return {
    words: out,
    facts: [],
    chart: {
      kind: "bars",
      title: "Sharpe, annualised, as costs rise",
      unit: "sharpe",
      bars,
      ...(m === null ? {} : { mark: { value: m, label: `mark ${markText(row, "sharpe")}` } }),
    },
  };
}

function gate04(row: GateRow, d: Obj): Evidence | null {
  const n = num(d.n_neighbours);
  const p = num(d.n_profitable);
  if (n === null || p === null) return null;
  const step = num(d.step_fraction_of_range);
  return {
    words: [
      `Reruns with each tuned parameter moved ${step === null ? "one step" : `${fmt(step, "share")} of its range`} either way, the others held.`,
      `${fmt(p, "count")} of ${fmt(n, "count")} neighbouring settings made money after costs, against a mark of ${markText(row, "share")}.`,
    ],
    facts: [],
    chart: againstMark(row, "profitable neighbours", "share"),
  };
}

function gate05(row: GateRow, d: Obj): Evidence | null {
  const v = num(row.value);
  if (v === null) return null;
  const out = [
    `Probability of backtest overfitting: ${fmt(v, "p")}, against a mark of ${markText(row, "p")}. It is the share of ways of splitting the history in which the setting that looked best in one half ranked below the middle in the other.`,
  ];
  const facts: [string, string][] = [];
  const configs = num(d.n_configurations);
  const splits = num(d.n_combinations);
  if (configs !== null) facts.push(["Settings compared", fmt(configs, "count")]);
  if (splits !== null) facts.push(["Ways of splitting", fmt(splits, "count")]);
  const wf = obj(d.walk_forward);
  const is = num(wf?.in_sample_sharpe_annualised_mean);
  const oos = num(wf?.out_of_sample_sharpe_annualised);
  if (wf && is !== null && oos !== null) {
    const folds = num(wf.folds);
    out.push(
      `Walk-forward${folds === null ? "" : ` over ${fmt(folds, "count")} folds`}: Sharpe ${fmt(is, "sharpe")} on average where each setting was chosen, ${fmt(oos, "sharpe")} on the data that came next.`,
    );
    return {
      words: out,
      facts,
      chart: {
        kind: "bars",
        title: "Walk-forward Sharpe, annualised",
        unit: "sharpe",
        bars: [
          { label: "in sample", value: is, series: "backtest" },
          { label: "out of sample", value: oos, series: "oos" },
        ],
      },
    };
  }
  return { words: out, facts, chart: againstMark(row, "overfit probability", "p") };
}

function gate06(row: GateRow, d: Obj): Evidence | null {
  const v = num(row.value);
  const sharpe = num(d.sharpe);
  const chance = num(d.expected_max_sharpe);
  const trials = num(d.n_trials);
  if (v === null || sharpe === null || chance === null || trials === null) return null;
  const out = [
    `Deflated Sharpe: ${fmt(v, "p")}, against a mark of ${markText(row, "p")}. It is the probability that the Sharpe beats the best that chance alone would give across ${fmt(trials, "count")} trials.`,
    `Sharpe per session ${fmt(sharpe, "sharpe-session")}; best expected by chance ${fmt(chance, "sharpe-session")}.`,
  ];
  const perm = obj(d.permutation_test);
  const pp = num(perm?.p_value);
  if (perm && pp !== null)
    out.push(
      `Permutation test: ${String(perm.at_or_above)} of ${String(perm.n_permutations)} shuffled markets did as well or better (p = ${fmt(pp, "p")}).`,
    );
  return {
    words: out,
    facts: [],
    chart: {
      kind: "bars",
      title: "Sharpe per session against chance",
      unit: "sharpe-session",
      bars: [
        { label: "this run", value: sharpe, series: "backtest" },
        { label: `best of ${fmt(trials, "count")} by chance`, value: chance, series: "null" },
      ],
    },
  };
}

function gate07(row: GateRow, d: Obj): Evidence | null {
  if (!Array.isArray(d.years)) return null;
  const v = num(row.value);
  const out = [
    `Largest one-year share of the profit: ${v === null ? "-" : fmt(v, "share")}, against a mark of ${markText(row, "share")}.`,
  ];
  const total = num(d.total_pnl);
  if (d.total_not_positive === true && total !== null)
    out.push(
      `The total was ${fmt(total, "dollars")}, not a profit, so no year carries one and the share counts as 100%.`,
    );
  const bars: Bar[] = [];
  for (const y of d.years) {
    const year = obj(y);
    const pnl = num(year?.pnl);
    if (year && pnl !== null)
      bars.push({ label: String(year.year), value: pnl, series: "backtest" });
  }
  const terciles = obj(obj(d.volatility_regimes)?.terciles);
  for (const name of ["low", "mid", "high"]) {
    const pnl = num(obj(terciles?.[name])?.pnl);
    if (pnl !== null) bars.push({ label: `${name} volatility`, value: pnl, series: "backtest" });
  }
  const facts: [string, string][] = [];
  const outside: string[] = [];
  if (Array.isArray(d.crisis_periods)) {
    for (const c of d.crisis_periods) {
      const crisis = obj(c);
      if (!crisis) continue;
      if (crisis.coverage === "not_in_window") {
        outside.push(words(String(crisis.name)));
        continue;
      }
      const pnl = num(crisis.pnl);
      facts.push([
        words(String(crisis.name)),
        `${words(String(crisis.coverage))}${pnl === null ? "" : `, ${fmt(pnl, "dollars")}`}`,
      ]);
    }
  }
  if (outside.length) facts.push(["Crisis periods not in the tested window", outside.join(", ")]);
  return {
    words: out,
    facts,
    chart: bars.length
      ? { kind: "bars", title: "Net P&L by year and by volatility", unit: "dollars", bars }
      : null,
  };
}

function gate08(d: Obj): Evidence | null {
  const dd = obj(d.drawdown);
  const p05 = num(obj(dd?.p05)?.dollars);
  const p50 = num(obj(dd?.p50)?.dollars);
  const p95 = num(obj(dd?.p95)?.dollars);
  if (p05 === null || p50 === null || p95 === null) return null;
  const paths = num(d.n_paths);
  const sessions = num(d.n_sessions);
  const out = [
    `This gate reports and never fails. It resamples the run's${sessions === null ? "" : ` ${fmt(sessions, "count")}`} sessions into${paths === null ? "" : ` ${fmt(paths, "count")}`} paths: the largest drawdown runs from ${fmt(p05, "loss")} to ${fmt(p95, "loss")} (5th to 95th percentile), ${fmt(p50, "loss")} at the median.`,
  ];
  const ruin = obj(d.ruin);
  const share = num(ruin?.share_of_paths);
  const level = num(ruin?.level_share_of_cash);
  if (share !== null && level !== null)
    out.push(
      `${fmt(share, "share")} of paths fell to ${fmt(level, "share")} of the starting cash or below.`,
    );
  const facts: [string, string][] = [];
  const sizing = obj(d.sizing);
  const max = num(sizing?.max_contracts);
  const budget = num(sizing?.drawdown_budget_share_of_cash);
  if (max !== null && budget !== null)
    facts.push([
      `Contracts at which the 95th-percentile drawdown stays within ${fmt(budget, "share")} of cash`,
      `${fmt(max, "count")}, market impact not included`,
    ]);
  return {
    words: out,
    facts,
    chart: {
      kind: "range",
      title: "Largest drawdown across resampled paths, 5th to 95th percentile",
      unit: "loss",
      low: p05,
      mid: p50,
      high: p95,
      ends: ["5th", "95th"],
    },
  };
}

function gate09(row: GateRow, d: Obj): Evidence | null {
  const h = num(d.holdout_sharpe);
  const p05 = num(d.window_sharpe_p05);
  const p50 = num(d.window_sharpe_p50);
  const p95 = num(d.window_sharpe_p95);
  if (h === null || p05 === null || p50 === null || p95 === null) return null;
  const v = num(row.value);
  return {
    words: [
      `One read of data nothing else touched. Sharpe on it: ${fmt(h, "sharpe-session")} per session, against ${fmt(p05, "sharpe-session")} to ${fmt(p95, "sharpe-session")} from resampled development windows (5th to 95th percentile).`,
      `${v === null ? "-" : fmt(v, "share")} of those windows had a lower Sharpe; the mark is ${markText(row, "share")}.`,
    ],
    facts: [],
    chart: {
      kind: "range",
      title: "Holdout Sharpe against the development range, 5th to 95th percentile",
      unit: "sharpe-session",
      low: p05,
      mid: p50,
      high: p95,
      ends: ["5th", "95th"],
      point: { value: h, label: "holdout" },
    },
  };
}

/** A gate's evidence. ``sharpe`` is the run's own annualised Sharpe, for gate 03. */
export function evidence(row: GateRow, sharpe: number | null = null): Evidence {
  const d = row.details;
  if (row.result === "error") {
    const reason = typeof d.error === "string" ? d.error : "no reason was recorded";
    return {
      words: [`The gate could not run: ${reason}. An error is never a pass.`],
      facts: [],
      chart: null,
    };
  }
  const known: Record<string, () => Evidence | null> = {
    "00": () => gate00(row, d),
    "01": () => gate01(row, d),
    "02": () => gate02(row, d),
    "03": () => gate03(row, d, sharpe),
    "04": () => gate04(row, d),
    "05": () => gate05(row, d),
    "06": () => gate06(row, d),
    "07": () => gate07(row, d),
    "08": () => gate08(d),
    "09": () => gate09(row, d),
  };
  return known[row.gate]?.() ?? fallback(row);
}
