// Server-side reads from the paper-trading server in live/ (decision 0058), never from
// the main viewer API: paper-trading data stays behind live/ (CLAUDE.md rule 16). Types
// come from the generated lib/live-schema.ts (live/openapi.json).
import "server-only";

import type { components } from "./live-schema";

type Schemas = components["schemas"];
export type Overview = Schemas["Overview"];
export type DeploymentRow = Schemas["DeploymentRow"];
export type DeploymentDetail = Schemas["DeploymentDetail"];
export type FillPair = Schemas["FillPair"];
export type MonitorView = Schemas["MonitorView"];
export type MonitorPoint = Schemas["MonitorPoint"];

const BASE = process.env.ALGOVERIFY_LIVE_URL ?? "http://127.0.0.1:8001";

/** The server is not running: the page says how to start it instead of failing. */
export class Offline extends Error {}
export class NotFound extends Error {}

async function get<T>(path: string): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, { cache: "no-store" });
  } catch {
    throw new Offline(path);
  }
  if (response.status === 404 || response.status === 422) throw new NotFound(path);
  if (!response.ok) throw new Error(`paper-trading server ${response.status} on ${path}`);
  return (await response.json()) as T;
}

export const live = {
  overview: () => get<Overview>("/live/overview"),
  deployment: (id: string) => get<DeploymentDetail>(`/live/deployments/${encodeURIComponent(id)}`),
};
