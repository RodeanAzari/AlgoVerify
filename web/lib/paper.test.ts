// Hand-worked cases for the paper-trading page's wording (decision 0058). A wrong side, a
// flipped tick sign or a misread status would misstate what paper trading did.
import { describe, expect, it } from "vitest";

import type { components } from "./live-schema";
import {
  contractMonth,
  deploymentStatus,
  ordinal,
  rangeStatus,
  side,
  tickText,
  unpairedNote,
} from "./paper";

type Schemas = components["schemas"];

const row = (stop: Partial<Schemas["DeploymentRow"]>): Schemas["DeploymentRow"] => ({
  deployment_id: "d",
  strategy_id: "orb",
  broker: "ibkr-paper",
  started_at: "2024-03-04T13:59:00+00:00",
  stopped_at: "2024-03-06T21:00:00+00:00",
  stop_reason: "finished",
  fills: 6,
  config_version: 1,
  risk_set_by_owner: false,
  limits: { max_position: 1, max_daily_loss: 1000, max_open_orders: 2 },
  reconciliation: null,
  ...stop,
});

const point = (outside: "below" | "above" | null): Schemas["MonitorPoint"] => ({
  session: "2024-03-04",
  pnl: "0",
  cumulative: "0",
  low: "-1",
  median: "0",
  high: "1",
  percentile: 0.5,
  outside,
});

const view = (
  points: Schemas["MonitorPoint"][],
  alert = false,
  run = 0,
): Schemas["MonitorView"] => ({
  trial: "t",
  strategy_id: "orb",
  broker: "ibkr-paper",
  made_at: "2026-12-17T00:00:00+00:00",
  config_version: 1,
  set_by_owner: false,
  percentiles: [5, 95],
  alert_after_sessions: 5,
  deployments: 1,
  not_counted: 0,
  in_progress: 0,
  outside_run: run,
  alert,
  sessions: points,
});

describe("contracts, sides and ticks", () => {
  it("names a contract month", () => {
    expect(contractMonth(202403)).toBe("Mar 2024");
    expect(contractMonth(202512)).toBe("Dec 2025");
    expect(() => contractMonth(202413)).toThrow();
    expect(() => contractMonth(202400)).toThrow();
  });
  it("reads a signed quantity as a side", () => {
    expect(side(1)).toBe("buy 1");
    expect(side(-2)).toBe("sell 2");
    expect(side(0)).toBe("none");
  });
  it("signs ticks with worse positive and pluralises", () => {
    expect(tickText("1")).toBe("+1 tick");
    expect(tickText("-1")).toBe("-1 tick");
    expect(tickText("-2")).toBe("-2 ticks");
    expect(tickText("0")).toBe("0");
    expect(tickText(null)).toBe("-");
    expect(() => tickText("x")).toThrow();
  });
});

describe("statuses", () => {
  it("tells running from each way of stopping", () => {
    expect(deploymentStatus(row({ stopped_at: null, stop_reason: null }))).toEqual({
      shape: "pass",
      label: "running",
    });
    expect(deploymentStatus(row({ stop_reason: "error" })).shape).toBe("fail");
    expect(deploymentStatus(row({ stop_reason: "kill_switch" })).label).toBe(
      "stopped, kill switch",
    );
    expect(deploymentStatus(row({})).label).toBe("stopped, finished");
  });
  it("reads the latest session against the range, the alert first", () => {
    expect(rangeStatus(view([])).shape).toBe("none");
    expect(rangeStatus(view([point("below"), point(null)]))).toEqual({
      shape: "pass",
      label: "inside range",
    });
    expect(rangeStatus(view([point(null), point("above")])).label).toBe("above range");
    expect(rangeStatus(view([point("below")], true, 5))).toEqual({
      shape: "fail",
      label: "outside range, 5 sessions",
    });
  });
  it("writes percentiles as ordinals", () => {
    expect([0.01, 0.02, 0.03, 0.04, 0.11, 0.12, 0.13, 0.21, 0.39, 1].map(ordinal)).toEqual([
      "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "39th", "100th",
    ]); // prettier-ignore
    expect(ordinal(0)).toBe("0th");
  });
});

describe("unpaired trades", () => {
  const pair = (kind: Schemas["FillPair"]["kind"], why: string | null): Schemas["FillPair"] => ({
    kind,
    time: "t",
    month: 202403,
    quantity: 1,
    live_price: null,
    rerun_price: null,
    ticks: null,
    why,
  });
  it("is silent when every trade paired, and counts the unexplained", () => {
    expect(unpairedNote([pair("matched", null)])).toBeNull();
    expect(unpairedNote([pair("missed", "late start"), pair("extra", "stopping")])).toBe(
      "2 trades have no partner; the record explains each.",
    );
    expect(unpairedNote([pair("missed", null), pair("matched", null)])).toBe(
      "1 trade has no partner; 1 with no reason on record.",
    );
  });
});
