// Audit report for one trial (design/app-audit-report.html; docs/05). The verdict is the
// first failed gate (CLAUDE.md rule 4); a gate that could not run is an error, never a
// pass (rule 5).
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { GateEvidence } from "@/components/GateEvidence";
import { drawdownText, EquityPanel, ReproPanel } from "@/components/run-parts";
import { TradeChart } from "@/components/TradeChart";
import { Footer, Metrics, PageHead, Panel, SyntheticBadge, TopBar } from "@/components/ui";
import { api, NotFound, type GateRow, type RunDetail } from "@/lib/api";
import { count, dollars, stat } from "@/lib/format";
import { GATES } from "@/lib/gates";
import { endingStatus } from "@/lib/status";
import type { ChartTrade } from "@/lib/trades";

export const metadata: Metadata = { title: "Audit report" };

const OP_TEXT: Record<string, string> = { ">=": "≥", ">": ">", "<=": "≤", "<": "<" };

export default async function ReportPage({
  params,
}: {
  params: Promise<{ id: string; n: string }>;
}) {
  const { id, n } = await params;
  const trialNumber = Number(n);
  if (!/^\d{1,9}$/.test(n)) notFound();
  const ledger = await api.strategy(id).catch((e: unknown) => {
    if (e instanceof NotFound) notFound();
    throw e;
  });
  // The trial's own run, not an unchanged rerun of it.
  const row = ledger.trials.find((t) => t.trial_number === trialNumber && !t.rerun_of);
  if (!row) notFound();
  const run = await api.run(row.run_id);
  const status = endingStatus(run.ending, run.mode);
  const gated = run.mode === "standard" || run.mode === "diagnostic";
  const failed = run.ending?.first_failed ?? null;
  const strategyHref = `/app/ledger?strategy=${encodeURIComponent(id)}`;

  return (
    <>
      <TopBar
        crumbs={[
          <Link key="s" href="/app/strategies">
            Strategies
          </Link>,
          <Link key="l" href={strategyHref}>
            {id}
          </Link>,
          `Trial ${trialNumber}`,
        ]}
        facts={
          <>
            <span>trials now {count(ledger.summary.trials)}</span>
            <span>
              gate 06 needed here {stat(row.needed)} (N = {trialNumber})
            </span>
          </>
        }
      />
      <main className="page">
        <PageHead
          title={<span className="mono">{id}</span>}
          badge={
            <>
              {status.shape === "fail" ? (
                <span className="badge fail">{status.label}</span>
              ) : (
                <span className={`state-${status.shape}`}>{status.label}</span>
              )}
              <SyntheticBadge synthetic={run.synthetic} />
            </>
          }
          sub={`trial ${trialNumber} / ${run.mode ?? "mode not recorded"} run / thresholds ${run.thresholds_version ?? "-"} / data until ${run.data_until ?? "-"}`}
          lede={verdictText(run.mode, failed, gated, run.ending !== null)}
        />
        <Metrics
          label="Run summary"
          items={[
            {
              label: "Sharpe, net",
              value: stat(run.stats?.sharpe),
              note: run.stats ? `annualised, ${count(run.stats.n_returns)} sessions` : run.result,
            },
            {
              label: "Gate 06 needed",
              value: stat(row.needed),
              note: `at trial ${trialNumber}, normal returns assumed`,
            },
            {
              label: "Trials counted",
              value: count(trialNumber),
              note: `${count(ledger.summary.trials)} now`,
            },
            {
              label: "Max drawdown",
              value: run.stats ? drawdownText(run.stats.max_drawdown) : "-",
              note: "of the running high",
            },
            {
              label: "Net P&L",
              value: run.stats ? dollars(run.stats.net_pnl) : "-",
              note: run.stats ? `${count(run.stats.trades)} trades` : "not available",
            },
          ]}
        />
        {run.stats && "root" in run.parameters ? (
          <Panel
            title="Price and trades"
            meta={`${run.parameters.root}, the contract held each session`}
            foot={
              run.synthetic ? (
                <p>Synthetic data: made-up prices from the sample generator, not market history.</p>
              ) : (
                <p>
                  Hypothetical results from historical data. Prices are shown to you alone, on this
                  machine.
                </p>
              )
            }
          >
            <TradeChart runId={run.run_id} trades={chartTrades(run)} equity={chartEquity(run)} />
          </Panel>
        ) : null}
        <div className="columns">
          <div className="stack">
            <GatesPanel gates={run.gates} failed={failed} gated={gated} />
            <EquityPanel run={run} />
          </div>
          <div className="stack">
            <ReproPanel run={run} record={row.closing_hash} />
            {failed === "06" ? (
              <Panel title="What would change this result">
                <div className="panel-body">
                  <p>
                    A longer record at the same Sharpe, or months of paper trading inside the
                    expected range. Another variant will not: each one is a trial and raises gate
                    06&apos;s bar.
                  </p>
                </div>
              </Panel>
            ) : null}
          </div>
        </div>
        <GateEvidence gates={run.gates} sharpe={run.stats?.sharpe ?? null} failed={failed} />
        <Footer />
      </main>
    </>
  );
}

/** The run's trades as the chart takes them: times in UTC seconds, figures as numbers. */
function chartTrades(run: RunDetail): ChartTrade[] {
  const seconds = (iso: string) => Math.floor(Date.parse(iso) / 1000);
  const num = (x: string | null | undefined) => (x === null || x === undefined ? null : Number(x));
  return run.trades.map((t) => ({
    n: t.n,
    side: t.side === "short" ? "short" : "long",
    quantity: Number(t.quantity),
    entry: seconds(t.entry_time),
    entryPrice: Number(t.entry_price),
    exit: t.exit_time === null ? null : seconds(t.exit_time),
    exitPrice: num(t.exit_price),
    points: num(t.points),
    net: num(t.net_dollars),
  }));
}

function chartEquity(run: RunDetail): [number, number][] {
  return run.equity.map(([t, v]) => [Number(t), Number(v)]);
}

function verdictText(
  mode: string | null,
  failed: string | null,
  gated: boolean,
  ended: boolean,
): string {
  if (!gated) return "A research run. It ran no gates and has no verdict.";
  if (!ended) {
    return "This run's ending was not kept: it closed before endings were kept, or it is still running. Its verdict cannot be shown here.";
  }
  if (!failed) return "No gate failed among those that ran. This is not a verification.";
  if (mode === "diagnostic") {
    return `The verdict is gate ${failed}, the first that failed. Later gates ran for information only and are marked after rejection; they do not change the verdict.`;
  }
  return `The verdict is gate ${failed}, the first that failed. Gates after it did not run.`;
}

function GatesPanel({
  gates,
  failed,
  gated,
}: {
  gates: GateRow[];
  failed: string | null;
  gated: boolean;
}) {
  const byGate = new Map(gates.map((g) => [g.gate, g]));
  const tally = (r: string) => gates.filter((g) => g.result === r).length;
  return (
    <Panel
      title="Gates"
      meta={
        gated
          ? `${tally("pass")} passed / ${tally("fail") + tally("error")} failed or errored`
          : "not run"
      }
    >
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Table, scrolls sideways">
        <table className="data">
          <caption className="visually-hidden">
            Gate results in order; the verdict is the first failure
          </caption>
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Gate</th>
              <th scope="col" className="num">
                Value
              </th>
              <th scope="col" className="num">
                Mark
              </th>
              <th scope="col" className="num">
                Result
              </th>
            </tr>
          </thead>
          <tbody>
            {GATES.map(([gate, name]) => {
              const g = byGate.get(gate);
              const isVerdict = gate === failed;
              return (
                <tr key={gate} className={isVerdict ? "failed" : undefined}>
                  <td className="mono">{gate}</td>
                  <td>
                    <span className="primary">
                      {g ? <a href={`#gate-${gate}`}>{name}</a> : name}
                    </span>
                    {g?.statistic ? <span className="secondary">{g.statistic}</span> : null}
                    {g?.after_rejection ? (
                      <span className="secondary">diagnostic, after rejection</span>
                    ) : null}
                  </td>
                  <td className="num">{g?.value ? trimValue(g.value) : ""}</td>
                  <td className="num t2">
                    {g?.op && g.mark ? `${OP_TEXT[g.op] ?? g.op} ${g.mark}` : ""}
                  </td>
                  <td className="num">
                    <ResultMark result={g?.result} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function ResultMark({ result }: { result: string | undefined }) {
  switch (result) {
    case "pass":
      return <span className="state-pass">pass</span>;
    case "fail":
      return <span className="badge fail">fail</span>;
    case "error":
      return <span className="badge fail">error</span>;
    case "reported":
      return <span className="state-reported">reported</span>;
    case "not_applicable":
      return <span className="state-none">not applicable</span>;
    default:
      return <span className="state-none">not run</span>;
  }
}

/** Gate values are exact decimals; show at most four places. */
function trimValue(value: string): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return Number.isInteger(n) ? String(n) : stat(n, Math.abs(n) >= 100 ? 1 : 4);
}
