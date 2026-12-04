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
