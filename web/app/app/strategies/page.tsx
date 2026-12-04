// Strategies list (design/app-strategies.html; docs/05). Read-only: actions stay on the
// command line until a job worker exists (owner, 4 Dec).
import type { Metadata } from "next";
import Link from "next/link";

import {
  Empty,
  Footer,
  BarValue,
  GateBar,
  GateLegend,
  Metrics,
  PageHead,
  Panel,
  StatusMark,
  SyntheticBadge,
  TopBar,
} from "@/components/ui";
import { api, type StrategySummary } from "@/lib/api";
import { count, stat, utc } from "@/lib/format";
import { strategyStatus } from "@/lib/status";

export const metadata: Metadata = { title: "Strategies" };

export default async function StrategiesPage() {
  const strategies = await api.strategies();
  const trials = strategies.reduce((sum, s) => sum + s.trials, 0);
  const runs = strategies.reduce((sum, s) => sum + s.runs, 0);
  const sweeps = strategies.reduce((sum, s) => sum + s.sweeps, 0);
  const rejected = strategies.filter((s) => s.latest_gated?.ending?.first_failed).length;
  const gated = strategies.filter((s) => s.latest_gated).length;

  return (
    <>
      <TopBar crumbs={["Strategies"]} />
      <main className="page">
        <PageHead
          title="Strategies"
          sub={`${count(strategies.length)} strategies / ${count(trials)} trials in ledger`}
          lede="Rejected strategies stay in this list. They are part of the record that makes a pass meaningful."
        />
        <Metrics
          label="Ledger totals"
          items={[
            {
              label: "Strategies",
              value: count(strategies.length),
              note: `${gated} sent to the gates`,
            },
            { label: "Trials in ledger", value: count(trials), note: "every one counted" },
            {
              label: "Runs",
              value: count(runs),
              note: `${count(runs - trials)} unchanged reruns, not counted`,
            },
            { label: "Sweeps", value: count(sweeps), note: "every cell a trial" },
            { label: "Rejected", value: count(rejected), note: "latest gated run" },
          ]}
        />
        <Panel title="All strategies" meta="newest activity first">
          {strategies.length === 0 ? (
            <Empty>
              <p className="white">No strategies in this ledger yet.</p>
              <p>
                Record one from the command line, for example <code>make sample-nq-research</code>.
              </p>
            </Empty>
          ) : (
            <>
              <div
                className="table-wrap"
                tabIndex={0}
                role="region"
                aria-label="Table, scrolls sideways"
              >
                <table className="data">
                  <caption className="visually-hidden">
                    Strategies with their trial counts, latest gate results and gate 06 bar
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Strategy</th>
                      <th scope="col" className="num">
                        Trials
                      </th>
                      <th scope="col" className="num">
                        Sweeps
                      </th>
                      <th scope="col">Gates 00 to 11</th>
                      <th scope="col">Status</th>
                      <th scope="col" className="num">
                        Best Sharpe
                      </th>
                      <th scope="col" className="num">
                        Gate 06 needs
                      </th>
                      <th scope="col" className="num">
                        Updated
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {strategies.map((s) => (
                      <StrategyRow key={s.strategy_id} s={s} />
                    ))}
                  </tbody>
                </table>
              </div>
              <GateLegend
                extra={
                  <span>
                    Gates are from the latest gated run. Sharpe is annualised, net of costs.
                  </span>
                }
              />
            </>
          )}
        </Panel>
        <Footer />
      </main>
    </>
  );
}

function StrategyRow({ s }: { s: StrategySummary }) {
  const status = strategyStatus(s.latest_gated);
  return (
    <tr className={status.shape === "fail" ? "failed" : undefined}>
      <td className="name-cell">
        <Link
          className="primary mono"
          href={`/app/ledger?strategy=${encodeURIComponent(s.strategy_id)}`}
        >
          {s.strategy_id}
        </Link>{" "}
        <SyntheticBadge synthetic={s.synthetic} />
        <span className="secondary">
          {count(s.runs)} {s.runs === 1 ? "run" : "runs"}
          {s.latest_gated ? (
            <>
              {" / latest gated: "}
              <Link
                href={`/app/strategies/${encodeURIComponent(s.strategy_id)}/trials/${s.latest_gated.trial_number}`}
              >
                trial {s.latest_gated.trial_number}
              </Link>
            </>
          ) : null}
        </span>
      </td>
      <td className="num">{count(s.trials)}</td>
      <td className="num">{count(s.sweeps)}</td>
      <td>
        {s.latest_gated ? (
          <GateBar gates={s.latest_gated.gates} />
        ) : (
          <span className="state-none">none run</span>
        )}
      </td>
      <td className="nowrap">
        <StatusMark status={status} />
      </td>
      <td className="num">
        {stat(s.best_sharpe)}
        {s.best_trial !== null ? <span className="secondary">trial {s.best_trial}</span> : null}
      </td>
      <td className="num">
        <BarValue bar={s.bar} />
      </td>
      <td className="num t2">{utc(s.last_activity)}</td>
    </tr>
  );
}
