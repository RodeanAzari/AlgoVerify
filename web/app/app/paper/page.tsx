// Paper trading (design/app-live-trading.html, with the range panel of
// design/app-monitoring.html; decisions 0057 and 0058). Paper only: AlgoVerify never
// trades real money. Read-only: stopping stays on `make kill`, and the design's "Go live"
// and "Override" are not built. Data comes from the paper-trading server in live/, never
// from the main viewer API (rule 16). Nothing here says to trade, stop or resize (rule 11).
import type { Metadata } from "next";
import Link from "next/link";

import { RangeChart } from "@/components/charts";
import { Empty, Footer, Metrics, PageHead, Panel, StatusMark, TopBar } from "@/components/ui";
import {
  live,
  NotFound,
  Offline,
  type DeploymentDetail,
  type DeploymentRow,
  type MonitorView,
  type Overview,
} from "@/lib/live";
import { count, decimal, dollars, utc } from "@/lib/format";
import {
  contractMonth,
  deploymentStatus,
  ordinal,
  rangeStatus,
  side,
  tickText,
  unpairedNote,
} from "@/lib/paper";

export const metadata: Metadata = { title: "Paper trading" };

type Search = Record<string, string | string[] | undefined>;

const LEDE =
  "Your own IBKR paper account, run from this computer. AlgoVerify never trades real money. " +
  "This page reports fills, limits and the expected range. It does not tell you what to trade.";

export default async function PaperPage({ searchParams }: { searchParams: Promise<Search> }) {
  const search = await searchParams;
  let overview: Overview;
  try {
    overview = await live.overview();
  } catch (e) {
    if (e instanceof Offline) return <Shell>{<NotRunning />}</Shell>;
    throw e;
  }
  const chosen = typeof search.deployment === "string" ? search.deployment : undefined;
  const shown =
    chosen ?? overview.deployments.find((d) => d.reconciliation !== null)?.deployment_id;
  let detail: DeploymentDetail | null = null;
  if (shown) {
    try {
      detail = await live.deployment(shown);
    } catch (e) {
      if (!(e instanceof NotFound)) throw e;
    }
  }
  return (
    <Shell>
      <View o={overview} detail={detail} unknown={chosen !== undefined && detail === null} />
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <>
      <TopBar crumbs={["Paper trading"]} facts={<span>stop all: make kill</span>} />
      <main className="page">
        {children}
        <Footer />
      </main>
    </>
  );
}

function Head({ sub }: { sub?: string }) {
  return (
    <PageHead
      title="Paper trading"
      badge={<span className="badge outline">owner only, local</span>}
      sub={sub}
      lede={LEDE}
    />
  );
}

function NotRunning() {
  return (
    <>
      <Head />
      <Panel title="The paper-trading server is not running">
        <Empty>
          <p className="white">This page reads from a separate server that only it uses.</p>
          <p>
            Start it with <code>make live-viewer</code>, then reload.
          </p>
        </Empty>
      </Panel>
    </>
  );
}

function View({
  o,
  detail,
  unknown,
}: {
  o: Overview;
  detail: DeploymentDetail | null;
  unknown: boolean;
}) {
  const running = o.deployments.filter((d) => d.stopped_at === null).length;
  const latest = o.deployments[0];
  const monitor = o.monitoring[0];
  const sub = latest
    ? `IBKR paper / ${count(running)} running / latest started ${utc(latest.started_at)}`
    : "IBKR paper / nothing deployed yet";
  if (o.deployments.length === 0 && o.monitoring.length === 0) {
    return (
      <>
        <Head sub={sub} />
        <Panel title="No paper deployment yet">
          <Empty>
            <p className="white">Nothing has been paper traded on this machine.</p>
            <p>
              Start a deployment with <code>make paper</code>; reconcile a stopped one with{" "}
              <code>make reconcile ID=&lt;id&gt;</code> and compare a trial&apos;s deployments with
              its expected range with <code>make monitor TRIAL=&lt;id&gt;</code>.
            </p>
          </Empty>
        </Panel>
      </>
    );
  }
  const recon = o.deployments.find((d) => d.reconciliation !== null)?.reconciliation;
  const last = monitor?.sessions[monitor.sessions.length - 1];
  return (
    <>
      <Head sub={sub} />
      <Metrics
        label="Paper trading summary"
        items={[
          {
            label: "Running",
            value: count(running),
            note: plural(o.deployments.length, "deployment") + " on record",
          },
          {
            label: "Paper P&L",
            value: last ? dollars(last.cumulative) : "-",
            note: monitor
              ? `${count(monitor.sessions.length)} sessions, net of costs`
              : "not measured",
          },
          {
            label: "Fills matched",
            value: recon ? `${count(recon.matched)} of ${count(pairedTotal(recon))}` : "-",
            note: recon ? `${count(recon.unexplained)} unexplained` : "no reconciliation yet",
            fail: recon ? recon.unexplained > 0 : false,
          },
          {
            label: "Kill switch",
            value: "make kill",
            note: o.last_kill_switch
              ? `last used ${utc(o.last_kill_switch.requested_at)}`
              : "not used yet",
          },
        ]}
      />
      <div className="columns">
        <div className="stack">
          {monitor ? <RangePanel m={monitor} /> : null}
          <DeploymentsPanel rows={o.deployments} shown={detail?.deployment.deployment_id} />
          <FillsPanel detail={detail} unknown={unknown} />
        </div>
        <div className="stack">
          {latest ? <LimitsPanel d={latest} /> : null}
          {monitor ? <RulesPanel m={monitor} /> : null}
          <Panel title="Connection">
            <dl className="facts">
              {[
                ["broker", "IBKR paper account"],
                ["orders", "paper accounts only"],
                ["stop all", "make kill"],
                ["real money", "never, by decision 0057"],
              ].map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
          </Panel>
        </div>
      </div>
    </>
  );
}

function plural(n: number, word: string): string {
  return `${count(n)} ${word}${n === 1 ? "" : "s"}`;
}

type Recon = NonNullable<DeploymentRow["reconciliation"]>;

function pairedTotal(r: Recon): number {
  return r.matched + r.missed + r.extra + r.unfilled;
}

function RangePanel({ m }: { m: MonitorView }) {
  const [lo, hi] = m.percentiles;
  const last = m.sessions[m.sessions.length - 1];
  return (
    <Panel
      title={`${m.strategy_id}, paper`}
      meta={
        <>
          <StatusMark status={rangeStatus(m)} /> P&amp;L since the first session, net of costs
        </>
      }
      foot={
        <p>
          Range from trial <span className="mono">{m.trial}</span>&apos;s development results,
          resampled as gate 08 does. Measured {utc(m.made_at)}.
        </p>
      }
    >
      <RangeChart
        percentiles={m.percentiles}
        points={m.sessions.map((s) => ({
          cumulative: Number(s.cumulative),
          low: Number(s.low),
          median: Number(s.median),
          high: Number(s.high),
        }))}
      />
      <div className="legend">
        <span>
          <span className="key-line paper" aria-hidden="true" />
          Paper fills
        </span>
        <span>
          <span className="key-line median" aria-hidden="true" />
          Expected median
        </span>
        <span>
          <span className="key-band" aria-hidden="true" />
          Expected range, {lo}th to {hi}th percentile
        </span>
      </div>
      {last ? (
        <Metrics
          label="Latest session against the range"
          items={[
            {
              label: "Paper P&L",
              value: dollars(last.cumulative),
              note: `session ${m.sessions.length}`,
            },
            {
              label: "Expected now",
              value: `${dollars(last.low)} to ${dollars(last.high)}`,
              note: `median ${dollars(last.median)}`,
            },
            { label: "Position in range", value: ordinal(last.percentile), note: "percentile" },
            {
              label: "Sessions outside",
              value: count(m.outside_run),
              note: `alert after ${m.alert_after_sessions}`,
              fail: m.alert,
            },
          ]}
        />
      ) : null}
    </Panel>
  );
}

function DeploymentsPanel({ rows, shown }: { rows: DeploymentRow[]; shown?: string }) {
  return (
    <Panel title="Deployments" meta={`${count(rows.length)} on record`}>
      {rows.length === 0 ? (
        <Empty>
          <p>No deployment yet.</p>
        </Empty>
      ) : (
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Table, scrolls sideways">
          <table className="data">
            <caption className="visually-hidden">
              Paper deployments, newest first, with their reconciliation against the backtest
            </caption>
            <thead>
              <tr>
                <th scope="col">Deployment</th>
                <th scope="col">Status</th>
                <th scope="col">Started</th>
                <th scope="col" className="num">
                  Fills
                </th>
                <th scope="col" className="num">
                  Matched
                </th>
                <th scope="col" className="num">
                  Mean diff.
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d.deployment_id}>
                  <td>
                    <Link
                      className="primary mono"
                      href={`/app/paper?deployment=${encodeURIComponent(d.deployment_id)}`}
                      aria-current={d.deployment_id === shown ? "true" : undefined}
                    >
                      {d.deployment_id.slice(0, 12)}
                    </Link>
                    <span className="secondary">{d.strategy_id}</span>
                  </td>
                  <td>
                    <StatusMark status={deploymentStatus(d)} />
                  </td>
                  <td className="nowrap mono">{utc(d.started_at)}</td>
                  <td className="num">{d.fills === null ? "-" : count(d.fills)}</td>
                  <td className="num">
                    {d.reconciliation
                      ? `${count(d.reconciliation.matched)} of ${count(pairedTotal(d.reconciliation))}`
                      : "-"}
                  </td>
                  <td className="num">{tickText(d.reconciliation?.mean_ticks ?? null)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function FillsPanel({ detail, unknown }: { detail: DeploymentDetail | null; unknown: boolean }) {
  if (!detail) {
    return (
      <Panel title="Fills against the backtest">
        <Empty>
          <p>
            {unknown
              ? "No such deployment on record."
              : "No deployment has been reconciled yet: run make reconcile ID=<id> once one stops."}
          </p>
        </Empty>
      </Panel>
    );
  }
  const d = detail.deployment;
  const note = unpairedNote(detail.pairs);
  return (
    <Panel
      title="Fills against the backtest"
      meta={`${d.deployment_id.slice(0, 12)} / reconciliation ${d.reconciliation?.report ?? "-"}`}
      foot={
        <p>
          {note ? `${note} ` : ""}Difference is paper minus backtest in ticks, positive when paper
          paid more.
        </p>
      }
    >
      {detail.pairs.length === 0 ? (
        <Empty>
          <p>
            {d.reconciliation
              ? "Neither paper trading nor the backtest traded."
              : "Not reconciled yet: run make reconcile ID=<id> once it stops."}
          </p>
        </Empty>
      ) : (
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Table, scrolls sideways">
          <table className="data">
            <caption className="visually-hidden">
              Each paper order paired with the backtest rerun&apos;s fill on the same bars
            </caption>
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Contract</th>
                <th scope="col">Side</th>
                <th scope="col" className="num">
                  Paper
                </th>
                <th scope="col" className="num">
                  Backtest
                </th>
                <th scope="col" className="num">
                  Difference
                </th>
              </tr>
            </thead>
            <tbody>
              {detail.pairs.map((p, i) => (
                <tr
                  key={`${p.time}-${i}`}
                  className={p.kind !== "matched" && !p.why ? "failed" : undefined}
                >
                  <td className="nowrap mono">
                    {utc(p.time)}
                    {p.kind !== "matched" ? (
                      <span className="secondary">
                        {p.kind}
                        {p.why ? `: ${p.why}` : ", unexplained"}
                      </span>
                    ) : null}
                  </td>
                  <td className="nowrap">{contractMonth(p.month)}</td>
                  <td className="nowrap mono">{side(p.quantity)}</td>
                  <td className="num">{p.live_price ? decimal(p.live_price) : "-"}</td>
                  <td className="num">{p.rerun_price ? decimal(p.rerun_price) : "-"}</td>
                  <td className="num">{tickText(p.ticks)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function LimitsPanel({ d }: { d: DeploymentRow }) {
  return (
    <Panel
      title="Risk limits"
      meta="checked before every order"
      foot={
        <p>
          A breach flattens the position and stops the strategy.{" "}
          {d.risk_set_by_owner
            ? `Set by you, config ${d.config_version}.`
            : `Placeholders in config ${d.config_version}, not set by you.`}
        </p>
      }
    >
      <dl className="facts">
        {[
          ["Position, each instrument", plural(d.limits.max_position, "contract")],
          ["Daily loss", `$${count(d.limits.max_daily_loss)}`],
          ["Open orders", count(d.limits.max_open_orders)],
        ].map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

function RulesPanel({ m }: { m: MonitorView }) {
  const [lo, hi] = m.percentiles;
  return (
    <Panel
      title="Range rules"
      meta={`config ${m.config_version}`}
      foot={
        <p>
          {m.set_by_owner
            ? "Set by you before the paper period."
            : "The design's illustrative values, not set by you yet."}{" "}
          An alert is a report, not advice.
        </p>
      }
    >
      <dl className="facts">
        {[
          ["expected range", `${lo}th to ${hi}th percentile`],
          ["alert after", `${count(m.alert_after_sessions)} sessions outside`],
          ["deployments counted", count(m.deployments)],
          ["not counted", count(m.not_counted)],
        ].map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}
