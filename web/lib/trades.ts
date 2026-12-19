// The trial chart's trade logic (decision 0066): which bar a trade happened in, the
// order the owner asks for, and the summary above the list. Pure functions, tested in
// trades.test.ts. Times are UTC seconds; labels are New York time, as the strategy's
// rules are stated.

/** Minutes per bar; 0 means one bar per session, labelled 00:00 UTC of its date. */
export const SESSION = 0;
const DAY = 86_400;
// A CME session runs from 18:00 New York to 17:00 the next day, so a time belongs to the
// session dated six hours later in New York (18:00 becomes midnight of the next date).
const SESSION_SHIFT = 6 * 3600;

export type ChartTrade = {
  n: number;
  side: "long" | "short";
  quantity: number;
  entry: number; // UTC seconds
  entryPrice: number;
  exit: number | null; // null: still open when the run ended
  exitPrice: number | null;
  points: number | null; // per contract, before costs
  net: number | null; // dollars after commission; null without contract facts
};

const nyDate = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/New_York",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

/** The session a moment belongs to, as 00:00 UTC of the session's date. */
export function sessionOf(seconds: number): number {
  const ymd = nyDate.format(new Date((seconds + SESSION_SHIFT) * 1000)); // YYYY-MM-DD
  return Date.parse(`${ymd}T00:00:00Z`) / 1000;
}

/** The start of the bar that holds ``seconds``: the last bar starting at or before it,
 * or for session bars its session. null if it is outside the bars given. */
export function barOf(seconds: number, times: number[], resolution: number): number | null {
  const first = times[0];
  const last = times.at(-1);
  if (first === undefined || last === undefined) return null;
  const at = resolution === SESSION ? sessionOf(seconds) : seconds;
  if (at < first || at >= last + (resolution === SESSION ? DAY : resolution * 60)) return null;
  let lo = 0;
  let hi = times.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if ((times[mid] ?? Infinity) <= at) lo = mid;
    else hi = mid - 1;
  }
  return times[lo] ?? null;
}

export type Order = "time" | "best" | "worst";

/** Closed trades first by the order asked for; a trade with no figure goes last. */
export function ordered(trades: ChartTrade[], order: Order): ChartTrade[] {
  const value = (t: ChartTrade) => t.net ?? t.points;
  const copy = [...trades];
  if (order === "time") return copy.sort((a, b) => a.entry - b.entry);
  const sign = order === "best" ? -1 : 1;
  return copy.sort((a, b) => {
    const va = value(a);
    const vb = value(b);
    if (va === null) return vb === null ? a.entry - b.entry : 1;
    if (vb === null) return -1;
    return sign * (va - vb) || a.entry - b.entry;
  });
}

export type Summary = {
  closed: number;
  winners: number;
  losers: number;
  best: ChartTrade | null;
  worst: ChartTrade | null;
  averageWin: number | null;
  averageLoss: number | null;
  inDollars: boolean;
};

/** Winners and losers by net dollars, or by points when the run has no contract facts.
 * A trade at exactly zero is neither. */
export function summary(trades: ChartTrade[]): Summary {
  const inDollars = trades.some((t) => t.net !== null);
  const closed = trades.filter((t) => (inDollars ? t.net : t.points) !== null);
  const v = (t: ChartTrade) => (inDollars ? t.net : t.points) as number;
  const wins = closed.filter((t) => v(t) > 0);
  const losses = closed.filter((t) => v(t) < 0);
  const mean = (xs: ChartTrade[]) =>
    xs.length ? xs.reduce((s, t) => s + v(t), 0) / xs.length : null;
  const byValue = [...closed].sort((a, b) => v(b) - v(a) || a.entry - b.entry);
  return {
    closed: closed.length,
    winners: wins.length,
    losers: losses.length,
    best: byValue[0] ?? null,
    worst: byValue.at(-1) ?? null,
    averageWin: mean(wins),
    averageLoss: mean(losses),
    inDollars,
  };
}

const nyTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "America/New_York",
  year: "numeric",
  month: "short",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** "04 Mar 2024, 09:47" in New York time. */
export function nyText(seconds: number): string {
  return nyTime.format(new Date(seconds * 1000));
}

/** A window around a trade to zoom to: from an hour before entry to an hour after exit. */
export function around(t: ChartTrade): { from: number; to: number } {
  return { from: t.entry - 3600, to: (t.exit ?? t.entry) + 3600 };
}
