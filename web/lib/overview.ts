// The home page's summaries (decision 0069): live facts in plain words, from the viewer
// API and the paper-trading server. Pure functions, tested in overview.test.ts. They say
// what is on record, never whether anything is good or what to do (CLAUDE.md rule 11).
import type { components } from "./api-schema";
import type { components as live } from "./live-schema";
import { count } from "./format";

export type RunningRun = components["schemas"]["RunningRun"];
export type Overview = live["schemas"]["Overview"];

const EXTRA_NAMES: Record<string, string> = {
  grid: "grid runs",
  neighbours: "neighbour runs",
  lookahead: "look-ahead reruns",
  permutations: "permuted markets",
  known_answers: "known-answer cases",
};

/** Where an open run is: its gate and extra runs, or that nothing tracks it. */
export function runText(r: RunningRun): string {
  if (!r.tracked) return "progress not tracked; the ledger has not closed it";
  if (r.gate === null) return "backtest or between gates";
  const extra = r.extra
    ? `, ${EXTRA_NAMES[r.extra.kind] ?? r.extra.kind} ${r.extra.done} of ${r.extra.total}`
    : "";
  return `gate ${r.gate}${extra}`;
}

const plural = (n: number, one: string, many: string) => `${count(n)} ${n === 1 ? one : many}`;

/** Paper trading in a few lines, or null lines when its server is not running. */
export function paperLines(o: Overview | null): string[] {
  if (o === null) return ["The paper-trading server is not running, so nothing here is read."];
  const active = o.deployments.filter((d) => d.stopped_at === null);
  const brokers = new Map<string, number>();
  for (const d of o.deployments) brokers.set(d.broker, (brokers.get(d.broker) ?? 0) + 1);
  const byBroker = [...brokers].map(([b, n]) => `${count(n)} on ${b}`).join(", ");
  const reconciled = o.deployments.filter((d) => d.reconciliation !== null);
  const unexplained = reconciled.reduce((s, d) => s + (d.reconciliation?.unexplained ?? 0), 0);
  return [
    o.deployments.length
      ? `${plural(active.length, "deployment", "deployments")} running, ${count(o.deployments.length)} in all (${byBroker}).`
      : "No deployment on record.",
    `${plural(reconciled.length, "deployment", "deployments")} reconciled, ${plural(unexplained, "unexplained difference", "unexplained differences")}.`,
    `${plural(o.monitoring.length, "trial", "trials")} monitored.`,
    o.last_kill_switch
      ? `Kill switch last used ${o.last_kill_switch.requested_at.slice(0, 10)}.`
      : "Kill switch never used.",
  ];
}
