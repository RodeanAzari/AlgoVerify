// The portfolio page's pure helpers (decision 0048), tested without a server.
import type { Status } from "./status";

type Search = Record<string, string | string[] | undefined>;

const list = (value: string | string[] | undefined): string[] =>
  value === undefined ? [] : Array.isArray(value) ? value : [value];

/** The API query for the page's search parameters: members and weights, in order. */
export function portfolioQuery(search: Search): string {
  const params = new URLSearchParams();
  for (const m of list(search.member)) params.append("member", m);
  for (const w of list(search.weight)) params.append("weight", w);
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** A member's status in the shapes of docs/05: gates passed in blue, failures filled. */
export function memberStatus(status: string): Status {
  if (status === "research") return { shape: "reported", label: "research" };
  if (status === "passed 09" || status === "cleared 00-08") return { shape: "pass", label: status };
  if (status.startsWith("failed ") || status.startsWith("error ")) {
    return { shape: "fail", label: status };
  }
  return { shape: "plain", label: status };
}

/** Which member's addition to show: the one named by `adds`, else the last. */
export function chosenAddition<T extends { strategy_id: string }>(
  additions: T[],
  adds: string | string[] | undefined,
): T | undefined {
  const wanted = list(adds)[0];
  return additions.find((a) => a.strategy_id === wanted) ?? additions[additions.length - 1];
}

/** "2024-02-13 to 2024-03-07", or a single date. */
export function dateSpan(dates: string[]): string {
  const first = dates[0];
  const last = dates[dates.length - 1];
  if (!first || !last) return "-";
  return first === last ? first : `${first} to ${last}`;
}
