// Plain words for what a trial changed and how it ran. Pure, so it is tested without a
// server. Parameter values are the owner's own and stay on this local page.
import type { components } from "./api-schema";

type Change = components["schemas"]["Change"];
type TrialRow = components["schemas"]["TrialRow"];

export function changeText(changes: Change[]): string {
  // A counted trial with no parameter change changed its code (an unchanged rerun is
  // not a new trial); callers name first runs and reruns themselves.
  if (changes.length === 0) return "parameters unchanged";
  if (changes.every((c) => c.before === null)) return "first run";
  return changes
    .map((c) => {
      if (c.before === null) return `${c.name} set to ${c.after}`;
      if (c.after === null) return `${c.name} removed (was ${c.before})`;
      return `${c.name} ${c.before} to ${c.after}`;
    })
    .join("; ");
}

/** What a row of the ledger changed, naming first runs and unchanged reruns. */
export function rowChangeText(
  row: Pick<TrialRow, "changes" | "rerun_of" | "trial_number">,
  firstTrial: number,
): string {
  if (row.rerun_of) return "rerun, nothing changed";
  if (row.trial_number === firstTrial && row.changes.every((c) => c.before === null)) {
    return "first run";
  }
  return changeText(row.changes);
}

export function modeText(row: Pick<TrialRow, "mode" | "sweep_id" | "rerun_of">): string {
  const parts = [row.mode ?? "mode not recorded"];
  if (row.sweep_id) parts.push("sweep cell");
  if (row.rerun_of) parts.push("rerun, same trial");
  return parts.join(", ");
}

/** Where a trial is shown: gated trials on the audit report, the rest on research. */
export function trialHref(
  strategyId: string,
  row: Pick<TrialRow, "mode" | "run_id" | "trial_number">,
) {
  const s = encodeURIComponent(strategyId);
  return row.mode === "standard" || row.mode === "diagnostic"
    ? `/app/strategies/${s}/trials/${row.trial_number}`
    : `/app/research/${s}?run=${encodeURIComponent(row.run_id)}`;
}
