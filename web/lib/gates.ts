// Gate ids and names, as in docs/03-validation-pipeline.md.
export const GATES = [
  ["00", "Data and spec audit"],
  ["01", "Fidelity"],
  ["02", "Baseline"],
  ["03", "Cost stress"],
  ["04", "Parameter robustness"],
  ["05", "Out-of-sample structure"],
  ["06", "Significance"],
  ["07", "Regimes and stress"],
  ["08", "Risk sizing"],
  ["09", "Locked holdout"],
  ["10", "Second-engine check"],
  ["11", "Incubation"],
] as const;

export type GateId = (typeof GATES)[number][0];
