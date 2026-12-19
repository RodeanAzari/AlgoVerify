// Server-side reads from the local viewer API (decision 0039). Pages call these from
// server components only, so the browser never talks to the API. Types come from the
// generated schema (lib/api-schema.ts, from api/openapi.json); none are written by hand.
import "server-only";

import type { components } from "./api-schema";

type Schemas = components["schemas"];
export type StrategySummary = Schemas["StrategySummary"];
export type StrategyLedger = Schemas["StrategyLedger"];
export type TrialRow = Schemas["TrialRow"];
export type GateRow = Schemas["GateRow"];
export type Bar = Schemas["Bar"];
export type Ending = Schemas["Ending"];
export type RunDetail = Schemas["RunDetail"];
export type Trade = Schemas["Trade"];
export type SweepSummary = Schemas["SweepSummary"];
export type SweepView = Schemas["SweepView"];
export type SweepCellView = Schemas["SweepCellView"];
export type ChainView = Schemas["ChainView"];
export type PortfolioView = Schemas["PortfolioView"];
export type PortfolioMember = Schemas["PortfolioMember"];
export type CombinedView = Schemas["CombinedView"];
export type AdditionView = Schemas["AdditionView"];

const BASE = process.env.ALGOVERIFY_API_URL ?? "http://127.0.0.1:8000";

export class NotFound extends Error {}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${BASE}${path}`, { cache: "no-store" });
  // 422: the id failed the API's pattern, so no such object exists.
  if (response.status === 404 || response.status === 422) throw new NotFound(path);
  if (!response.ok) throw new Error(`viewer API ${response.status} on ${path}`);
  return (await response.json()) as T;
}

const id = (value: string) => encodeURIComponent(value);

/** A portfolio, or why it can't be built (the API's 422 reason, which carries no strategy
 * content). A member outside the workspace is NotFound. */
export type PortfolioRead = { view: PortfolioView } | { refused: string };

async function portfolio(query: string): Promise<PortfolioRead> {
  const path = `/api/portfolio${query}`;
  const response = await fetch(`${BASE}${path}`, { cache: "no-store" });
  if (response.status === 404) throw new NotFound(path);
  if (response.status === 422) {
    const body = (await response.json()) as { detail?: unknown };
    return { refused: typeof body.detail === "string" ? body.detail : "bad member or weight" };
  }
  if (!response.ok) throw new Error(`viewer API ${response.status} on ${path}`);
  return { view: (await response.json()) as PortfolioView };
}

export type BarsResponse = Schemas["BarsResponse"];

/** A run's chart bars for the browser, passed through as the API sent them (decision
 * 0066): the route checks the input, the API decides. A 422 carries its reason, which
 * names no strategy content. */
async function bars(runId: string, query: URLSearchParams): Promise<Response> {
  const response = await fetch(`${BASE}/api/runs/${id(runId)}/bars?${query}`, {
    cache: "no-store",
  });
  return new Response(await response.text(), {
    status: response.status,
    headers: { "content-type": "application/json" },
  });
}

export type RunProgress = Schemas["RunProgress"];
export type SystemStatus = Schemas["SystemStatus"];

/** A run's progress for the browser's refresh, passed through as the API sent it
 * (decision 0068). */
async function progressRaw(runId: string): Promise<Response> {
  const response = await fetch(`${BASE}/api/runs/${id(runId)}/progress`, { cache: "no-store" });
  return new Response(await response.text(), {
    status: response.status,
    headers: { "content-type": "application/json" },
  });
}

export const api = {
  strategies: () => get<StrategySummary[]>("/api/strategies"),
  strategy: (strategyId: string) => get<StrategyLedger>(`/api/strategies/${id(strategyId)}`),
  sweeps: (strategyId: string) => get<SweepSummary[]>(`/api/strategies/${id(strategyId)}/sweeps`),
  run: (runId: string) => get<RunDetail>(`/api/runs/${id(runId)}`),
  progress: (runId: string) => get<RunProgress>(`/api/runs/${id(runId)}/progress`),
  progressRaw,
  status: () => get<SystemStatus>("/api/status"),
  sweep: (sweepId: string) => get<SweepView>(`/api/sweeps/${id(sweepId)}`),
  chain: () => get<ChainView>("/api/chain"),
  portfolio,
  bars,
};
