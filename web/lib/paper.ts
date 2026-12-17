// Words and shapes for the paper-trading page (decision 0058). Pure, so it is tested
// without a server. Nothing here says to trade, stop or resize (rule 11).
import type { components } from "./live-schema";
import type { Status } from "./status";

type Schemas = components["schemas"];
type DeploymentRow = Schemas["DeploymentRow"];
type MonitorView = Schemas["MonitorView"];
type FillPair = Schemas["FillPair"];

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** A contract month as the record keeps it, 202403, as "Mar 2024". */
export function contractMonth(month: number): string {
  const year = Math.floor(month / 100);
  const m = month % 100;
  const name = MONTHS[m - 1];
  if (!name || year < 1900) throw new Error(`not a contract month: ${month}`);
  return `${name} ${year}`;
}

/** "buy 1" or "sell 2" from a signed quantity. */
export function side(quantity: number): string {
  if (quantity === 0) return "none";
  return `${quantity > 0 ? "buy" : "sell"} ${Math.abs(quantity)}`;
}

/** A tick difference, live minus backtest, worse positive: "+1 tick", "-2 ticks", "0". */
export function tickText(ticks: string | null): string {
  if (ticks === null) return "-";
  const n = Number(ticks);
  if (!Number.isFinite(n)) throw new Error(`not a tick count: ${ticks}`);
  if (n === 0) return "0";
  const unit = Math.abs(n) === 1 ? "tick" : "ticks";
  return `${n > 0 ? "+" : ""}${ticks} ${unit}`;
}

/** Whether a deployment runs, and why it stopped. */
export function deploymentStatus(d: DeploymentRow): Status {
  if (d.stopped_at === null) return { shape: "pass", label: "running" };
  if (d.stop_reason === "error") return { shape: "fail", label: "stopped, error" };
  if (d.stop_reason === "kill_switch") return { shape: "plain", label: "stopped, kill switch" };
  return { shape: "reported", label: `stopped, ${(d.stop_reason ?? "unknown").replace("_", " ")}` };
}

/** Where the latest session sits against the expected range. */
export function rangeStatus(m: MonitorView): Status {
  const last = m.sessions[m.sessions.length - 1];
  if (!last) return { shape: "none", label: "no session yet" };
  if (m.alert) return { shape: "fail", label: `outside range, ${m.outside_run} sessions` };
  if (last.outside) return { shape: "plain", label: `${last.outside} range` };
  return { shape: "pass", label: "inside range" };
}

/** A share of paths as an ordinal percentile: 0.39 -> "39th", 0.01 -> "1st". */
export function ordinal(share: number): string {
  const n = Math.round(share * 100);
  const teen = n % 100 >= 11 && n % 100 <= 13;
  const suffix = teen ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10];
  return `${n}${suffix ?? "th"}`;
}

/** The fill pairs worth a sentence under the table: how many had no partner, and why. */
export function unpairedNote(pairs: FillPair[]): string | null {
  const odd = pairs.filter((p) => p.kind !== "matched");
  if (odd.length === 0) return null;
  const unexplained = odd.filter((p) => p.why === null).length;
  const n = odd.length;
  const head = `${n} ${n === 1 ? "trade has" : "trades have"} no partner`;
  return unexplained
    ? `${head}; ${unexplained} with no reason on record.`
    : `${head}; the record explains each.`;
}
