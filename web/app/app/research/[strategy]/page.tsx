// Research mode for one strategy (design/app-research.html; docs/12, "Research mode").
// Read-only: running, sweeping and sending to audit stay on the command line until a job
// worker exists (owner, 4 Dec). The per-trade chart on the price bars waits for the API to
// find a snapshot's bars (decision 0039).
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import {
  drawdownText,
  EquityPanel,
  ParametersPanel,
  ReproPanel,
  TradesPanel,
} from "@/components/run-parts";
import { Footer, Metrics, PageHead, Panel, SyntheticBadge, TopBar } from "@/components/ui";
import { api, NotFound } from "@/lib/api";
import { rowChangeText } from "@/lib/describe";
import { count, dollars, stat } from "@/lib/format";

export const metadata: Metadata = { title: "Research" };

const RECENT = 8;

export default async function ResearchPage({
  params,
  searchParams,
}: {
  params: Promise<{ strategy: string }>;
  searchParams: Promise<{ run?: string | string[] }>;
}) {
  const [{ strategy }, { run: asked }] = await Promise.all([params, searchParams]);
  const ledger = await api.strategy(strategy).catch((e: unknown) => {
    if (e instanceof NotFound) notFound();
    throw e;
  });
  const research = ledger.trials.filter((t) => t.mode === "research");
  const firstTrial = Math.min(...ledger.trials.map((t) => t.trial_number));
  const row =
    typeof asked === "string"
      ? ledger.trials.find((t) => t.run_id === asked)
      : (research.find((t) => t.ending) ?? research[0] ?? ledger.trials[0]);
  if (!row) notFound();
  const run = await api.run(row.run_id);
  const { summary } = ledger;
  const base = `/app/research/${encodeURIComponent(strategy)}`;

  return (
    <>
      <TopBar
        crumbs={[
          <Link key="r" href="/app/research">
            Research
          </Link>,
          strategy,
        ]}
        facts={
          <>
            <span>trials {count(summary.trials)}</span>
            <span>
              gate 06 needs{" "}
              {summary.bar?.sharpe === null ? "out of reach" : stat(summary.bar?.sharpe)}
            </span>
          </>
        }
      />
      <main className="page">
        <PageHead
          title={<span className="mono">{strategy}</span>}
          badge={<SyntheticBadge synthetic={run.synthetic} />}
          sub={`${run.mode ?? "mode not recorded"} run, trial ${run.trial_number} / data until ${run.data_until ?? "-"} / holdout not mounted`}
          lede="A quick backtest with costs. It does not run the gates. Every run with a changed rule or parameter counts as a trial."
        />
        <Metrics
          label="This run"
          items={[
            {
              label: "Trials so far",
              value: count(summary.trials),
              note: "this strategy, all counted",
            },
            {
              label: "Gate 06 now needs",
              value: summary.bar?.sharpe === null ? "out of reach" : stat(summary.bar?.sharpe),
              note: summary.bar ? `Sharpe, at N = ${count(summary.bar.n_trials)}` : "no Sharpe yet",
            },
            {
              label: "This run, Sharpe",
              value: stat(run.stats?.sharpe),
              note: "annualised, net of costs",
            },
            {
              label: "Net P&L",
              value: run.stats ? dollars(run.stats.net_pnl) : "-",
              note: "development data",
            },
            {
              label: "Max drawdown",
              value: run.stats ? drawdownText(run.stats.max_drawdown) : "-",
              note: "of the running high",
            },
            {
              label: "Trades",
              value: run.stats ? count(run.stats.trades) : "-",
              note: run.stats ? `${count(run.stats.fills)} fills` : run.result,
            },
          ]}
        />
        <div className="columns">
          <div className="stack">
            <EquityPanel run={run} />
            <TradesPanel run={run} />
          </div>
          <div className="stack">
            <ParametersPanel run={run} />
            <Panel
              title="Recent runs"
              meta="a rerun with nothing changed is not counted"
              foot={
                <p>
                  All {count(ledger.trials.length)} runs are in the{" "}
                  <Link href={`/app/ledger?strategy=${encodeURIComponent(strategy)}`}>
                    research ledger
                  </Link>
                  . None can be deleted.
                </p>
              }
            >
              <div
                className="table-wrap"
                tabIndex={0}
                role="region"
                aria-label="Table, scrolls sideways"
              >
                <table className="data">
                  <caption className="visually-hidden">Recent research runs, newest first</caption>
                  <thead>
                    <tr>
                      <th scope="col">Trial</th>
                      <th scope="col">What changed</th>
                      <th scope="col" className="num">
                        Sharpe
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {research.slice(0, RECENT).map((t) => (
                      <tr key={t.run_id}>
                        <td className="num">
                          <Link
                            href={`${base}?run=${encodeURIComponent(t.run_id)}`}
                            aria-current={t.run_id === run.run_id ? "true" : undefined}
                          >
                            {t.trial_number}
                          </Link>
                          {t.run_id === run.run_id ? (
                            <span className="secondary">shown</span>
                          ) : null}
                        </td>
                        <td>{rowChangeText(t, firstTrial)}</td>
                        <td className="num">{stat(t.sharpe)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
            <Panel title="What research mode cannot do">
              <div className="panel-body">
                <p>
                  It cannot read the holdout, and it cannot produce a verdict. Results here are
                  hypothetical. Only a full audit runs the gates.
                </p>
              </div>
            </Panel>
            <ReproPanel run={run} record={row.closing_hash} />
          </div>
        </div>
        <Footer />
      </main>
    </>
  );
}
