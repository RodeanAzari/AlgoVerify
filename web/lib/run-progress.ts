// The live run page's logic (decision 0068): each gate's state while a trial runs, the
// elapsed time and the headline. Pure functions, tested in run-progress.test.ts. Whether the run
// has ended comes from the ledger (``ending``), never from the progress file.
import type { components } from "./api-schema";
import { GATES } from "./gates";

export type RunProgress = components["schemas"]["RunProgress"];

/** Where the live page asks for a run's progress: the page's own server, which passes
 * the request to the viewer API (app/data/runs/[run]/progress, served at /data/...). */
export function progressUrl(runId: string): string {
  return `/data/runs/${encodeURIComponent(runId)}/progress`;
}

export type GateState =
  "pass" | "fail" | "error" | "reported" | "not applicable" | "running" | "queued" | "not run";

export interface LiveGate {
  gate: string;
  name: string;
  state: GateState;
  statistic: string | null;
  value: string | null;
  op: string | null;
  mark: string | null;
  afterRejection: boolean;
}

const EXTRA_NAMES: Record<string, string> = {
  grid: "grid runs",
  neighbours: "neighbour runs",
  lookahead: "look-ahead reruns",
  permutations: "permuted markets",
  known_answers: "known-answer cases",
};

function judgedState(result: string): GateState {
  switch (result) {
    case "pass":
    case "fail":
    case "error":
    case "reported":
      return result;
    case "not_applicable":
      return "not applicable";
    default:
      return "not run";
  }
}

/** Every gate in order: judged ones as judged, the one measuring as running, the rest
 * queued while the run goes on, and not run once passed over or once the ledger has
 * closed the run. */
export function liveGates(p: RunProgress): LiveGate[] {
  const judged = new Map(p.gates.map((g) => [g.gate, g]));
  const ended = p.ending !== null;
  // Gates run in order, so one below the furthest reached that was never judged was not
  // in this run; a diagnostic run stops at gate 08 (CLAUDE.md rule 4).
  const reached = [...p.gates.map((g) => g.gate), ...(p.gate ? [p.gate] : [])].sort().at(-1);
  const passedOver = (gate: string) =>
    (reached !== undefined && gate < reached) || (p.mode === "diagnostic" && gate > "08");
  return GATES.map(([gate, name]) => {
    const g = judged.get(gate);
    const state: GateState = g
      ? judgedState(g.result)
      : !ended && p.gate === gate
        ? "running"
        : ended || passedOver(gate)
          ? "not run"
          : "queued";
    return {
      gate,
      name,
      state,
      statistic: g?.statistic ?? null,
      value: g?.value ?? null,
      op: g?.op ?? null,
      mark: g?.mark ?? null,
      afterRejection: g?.after_rejection ?? false,
    };
  });
}

/** What is happening now, in words; null once the run has ended. */
export function nowText(p: RunProgress): string | null {
  if (p.ending !== null) return null;
  if (!p.tracked) return "not tracked";
  if (p.gate === null) return p.gates.length ? "between gates" : "the trial's own backtest";
  const extra = p.extra
    ? `, ${EXTRA_NAMES[p.extra.kind] ?? p.extra.kind} ${p.extra.done} of ${p.extra.total}`
    : "";
  return `gate ${p.gate}${extra}`;
}

/** "6:14" or "1:02:14" from seconds; negative clock skew reads as 0:00. */
export function clockText(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const pad = (n: number) => String(n).padStart(2, "0");
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}

/** Seconds from the run's start to now, or to its last update once it has ended. None
 * for an untracked run the ledger has not closed: nothing shows it is still going. */
export function elapsedSeconds(p: RunProgress, nowMs: number): number | null {
  const start = Date.parse(p.started_at);
  if (Number.isNaN(start) || (!p.tracked && p.ending === null)) return null;
  if (p.ending === null) return (nowMs - start) / 1000;
  const last = p.updated_at ? Date.parse(p.updated_at) : Number.NaN;
  return Number.isNaN(last) ? null : (last - start) / 1000;
}

/** "HH:MM:SS" in UTC, for the run log. */
export function logTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "--:--:--";
  return d.toISOString().slice(11, 19);
}
