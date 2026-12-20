// What a strategy's latest gated run says, in the words and shapes of docs/05 ("Pass,
// fail and other states"). Pure, so it is tested without a server.
import type { components } from "./api-schema";
import { GATES } from "./gates";

type Ending = components["schemas"]["Ending"];
type GateRow = components["schemas"]["GateRow"];
type LatestGated = components["schemas"]["LatestGated"];

export type Status =
  | { shape: "fail"; label: string } // filled orange badge
  | { shape: "plain"; label: string } // outlined grey badge
  | { shape: "pass"; label: string } // lowercase blue mono text
  | { shape: "reported"; label: string } // secondary mono text
  | { shape: "none"; label: string }; // grey mono text

/** A run's ending. Only gated runs (standard, diagnostic) can say no gate failed. */
export function endingStatus(ending: Ending | null | undefined, mode?: string | null): Status {
  if (!ending) return { shape: "none", label: "ending not kept" };
  if (ending.first_failed) return { shape: "fail", label: `rejected ${ending.first_failed}` };
  if (ending.status === "error") return { shape: "fail", label: "run error" };

  if (ending.status === "cancelled") return { shape: "plain", label: "cancelled" };
  if (mode === "standard" || mode === "diagnostic")
    return { shape: "pass", label: "no gate failed" };
  return { shape: "reported", label: "completed, no gates" };
}

/** The trial page's lede. An error before any gate failed is an error, never "no gate
 * failed" (rule 5). */
export function verdictText(
  ending: Ending | null | undefined,
  mode: string | null | undefined,
): string {
  const failed = ending?.first_failed ?? null;
  if (mode !== "standard" && mode !== "diagnostic") {
    return "A research run. It ran no gates and has no verdict.";
  }
  if (!ending) {
    return "This run's ending was not kept: it closed before endings were kept, or it is still running. Its verdict cannot be shown here.";
  }
  if (failed && mode === "diagnostic") {
    return `The verdict is gate ${failed}, the first that failed. Later gates ran for information only and are marked after rejection; they do not change the verdict.`;
  }
  if (failed)
    return `The verdict is gate ${failed}, the first that failed. Gates after it did not run.`;
  if (ending.status === "error") {
    return "The run ended in an error before any gate failed. An error is never a pass, and this run has no verdict.";
  }
  if (ending.status === "cancelled") return "The run was cancelled. It still counts as a trial.";
  return "No gate failed among those that ran. This is not a verification.";
}

const ERROR_SHOWN = 120;

/** Why a trial has no price chart, or null when it has one. The chart needs the run's
 * results and a futures contract to draw. */
export function noChartText(
  ending: Ending | null | undefined,
  hasResults: boolean,
  futures: boolean,
): string | null {
  if (hasResults && futures) return null;
  if (hasResults) return "No price chart: this run traded no futures contract.";
  if (!ending) {
    return "No price chart: this run's results were not kept. It closed before results were kept, or it is still running.";
  }
  if (ending.status === "error") {
    const error = ending.error ?? "no message recorded";
    const shown = error.length > ERROR_SHOWN ? `${error.slice(0, ERROR_SHOWN)}…` : error;
    return `No price chart: the run ended in an engine error before any results were kept (${shown}).`;
  }
  if (ending.status === "cancelled")
    return "No price chart: the run was cancelled before it had results.";
  return "No price chart: this run kept no results.";
}

export function strategyStatus(latest: LatestGated | null | undefined): Status {
  if (!latest) return { shape: "none", label: "research only" };
  return endingStatus(latest.ending, latest.mode);
}

export type Mark = "pass" | "fail" | "error" | "reported" | "none" | "blank";

/** One mark per gate 00 to 11. A gate with no row did not run: a dash. */
export function gateMarks(gates: GateRow[]): { gate: string; mark: Mark; result: string }[] {
  const byGate = new Map(gates.map((g) => [g.gate, g.result]));
  return GATES.map(([gate]) => {
    const result = byGate.get(gate);
    return { gate, result: result ?? "not run", mark: markOf(result) };
  });
}

function markOf(result: string | undefined): Mark {
  switch (result) {
    case "pass":
    case "fail":
    case "error":
    case "reported":
      return result;
    case "not_applicable":
      return "blank";
    default:
      return "none";
  }
}
