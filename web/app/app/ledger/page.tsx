// Research ledger (design/app-research-ledger.html; docs/05). Every trial of one
// strategy in order, gate 06's bar at each, and the chain check.
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { LedgerChart } from "@/components/charts";
import {
  BarValue,
  Empty,
  Footer,
  Metrics,
  PageHead,
  Panel,
  StatusMark,
  SyntheticBadge,
  TopBar,
} from "@/components/ui";
import { api, NotFound, type TrialRow } from "@/lib/api";
import { modeText, rowChangeText, trialHref } from "@/lib/describe";
import { count, shortHash, stat, utc } from "@/lib/format";
import { endingStatus } from "@/lib/status";

export const metadata: Metadata = { title: "Research ledger" };

export default async function LedgerPage({
  searchParams,
}: {
  searchParams: Promise<{ strategy?: string | string[] }>;
}) {
  const { strategy: asked } = await searchParams;
  const [strategies, chain] = await Promise.all([api.strategies(), api.chain()]);
  const chosen = typeof asked === "string" ? asked : strategies[0]?.strategy_id;

  const picker = (
    <form className="picker" method="get" action="/app/ledger">
      <label htmlFor="strategy" className="t3">
        Strategy
      </label>
      <select id="strategy" name="strategy" defaultValue={chosen}>
        {strategies.map((s) => (
          <option key={s.strategy_id} value={s.strategy_id}>
            {s.strategy_id}, {s.trials} {s.trials === 1 ? "trial" : "trials"}
          </option>
        ))}
      </select>
      <button type="submit" className="button">
        Show
      </button>
    </form>
  );

  if (!chosen) {
    return (
      <>
        <TopBar crumbs={["Research ledger"]} />
        <main className="page">
          <PageHead title="Research ledger" />
          <div className="panel">
            <Empty>
              <p className="white">The ledger has no trials yet.</p>
              <p>
                Record one from the command line, for example <code>make sample-nq-research</code>.
              </p>
            </Empty>
          </div>
          <Footer />
        </main>
      </>
    );
  }

  const ledger = await api.strategy(chosen).catch((e: unknown) => {
    if (e instanceof NotFound) notFound();
    throw e;
  });
  const { summary, trials } = ledger;
  const oldest = trials[trials.length - 1];
  const newest = trials[0];
  const firstBar = ledger.bars[0];

  return (
    <>
      <TopBar crumbs={["Research ledger"]} facts={picker} />
      <main className="page">
        <PageHead
          title={<span className="mono">{summary.strategy_id}</span>}
          badge={<SyntheticBadge synthetic={summary.synthetic} />}
          sub={
            `${count(summary.trials)} trials, all system-recorded` +
            (oldest ? ` / first trial ${utc(oldest.created_at)}` : "")
          }
          lede="Every version you ran, in order. Records cannot be edited or deleted, and each one raises the bar for the next."
        />
        <Metrics
          label="Ledger summary"
          items={[
            {
              label: "Trials",
              value: count(summary.trials),
              note: `${count(summary.runs - summary.trials)} unchanged reruns, not counted`,
            },
            {
              label: "Gate 06 needs next",
              value: summary.bar?.sharpe === null ? "out of reach" : stat(summary.bar?.sharpe),
              note: firstBar
                ? `at N = ${summary.bar?.n_trials ?? "-"}; was ${stat(firstBar.sharpe)} at trial 1`
                : "no Sharpe yet",
            },
            {
              label: "Best Sharpe so far",
              value: stat(summary.best_sharpe),
              note: summary.best_trial !== null ? `trial ${summary.best_trial}` : "none yet",
            },
            {
              label: "Latest record",
              value: shortHash(newest?.closing_hash),
              note: chain.ok
                ? `chain intact, ${count(chain.records)} records checked now`
                : `chain broken at record ${chain.first_bad_seq ?? "?"}`,
              fail: !chain.ok,
            },
          ]}
        />
        <div className="columns">
          <Panel title="Trials" meta={`newest first / ${count(trials.length)} runs`}>
            <div
              className="table-wrap"
              tabIndex={0}
              role="region"
              aria-label="Table, scrolls sideways"
            >
              <table className="data">
                <caption className="visually-hidden">
                  Every run of this strategy, newest first, with gate 06&apos;s bar at each trial
                </caption>
                <thead>
                  <tr>
                    <th scope="col">#</th>
                    <th scope="col">What changed</th>
                    <th scope="col">Ending</th>
                    <th scope="col" className="num">
                      Sharpe
                    </th>
                    <th scope="col" className="num">
                      Needed
                    </th>
                    <th scope="col" className="num">
                      Record
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {trials.map((row) => (
                    <TrialLine
                      key={row.run_id}
                      row={row}
                      strategyId={summary.strategy_id}
                      firstTrial={oldest?.trial_number ?? 1}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
          <div className="stack">
            <Panel
              title="The bar rises with every trial"
              meta="Sharpe by trial number"
              foot={
                <p>
                  Each square is one trial; the dashed line is the Sharpe gate 06 needed at that
                  trial, assuming {summary.bar?.assumption ?? "normal returns"}. Next trial:{" "}
                  <BarValueInline bar={summary.bar} />.
                </p>
              }
            >
              <LedgerChart
                points={[...trials]
                  .filter((t) => !t.rerun_of)
                  .reverse()
                  .map((t) => ({ trial: t.trial_number, sharpe: t.sharpe, needed: t.needed }))}
              />
            </Panel>
            <Panel title="Why records cannot be removed">
              <div className="panel-body">
                <p>
                  Each record stores the hash of the one before it. Removing or editing a record
                  breaks every hash after it, and the chain check fails. The trial count, and so
                  gate 06&apos;s bar, comes from this ledger.
                </p>
              </div>
            </Panel>
          </div>
        </div>
        <Footer />
      </main>
    </>
  );
}

function TrialLine({
  row,
  strategyId,
  firstTrial,
}: {
  row: TrialRow;
  strategyId: string;
  firstTrial: number;
}) {
  const status = endingStatus(row.ending, row.mode);
  return (
    <tr className={status.shape === "fail" ? "failed" : undefined}>
      <td className="num">
        <Link href={trialHref(strategyId, row)}>{row.trial_number}</Link>
      </td>
      <td>
        <span className="primary">{rowChangeText(row, firstTrial)}</span>
        <span className="secondary">
          {modeText(row)} / {utc(row.created_at)}
        </span>
      </td>
      <td className="nowrap">
        <StatusMark status={status} />
        {row.closing_hash === null && (row.mode === "standard" || row.mode === "diagnostic") ? (
          <span className="secondary">
            <Link href={`/app/runs/${encodeURIComponent(row.run_id)}`}>live view</Link>
          </span>
        ) : null}
      </td>
      <td className="num">{stat(row.sharpe)}</td>
      <td className="num t2">{stat(row.needed)}</td>
      <td className="num t2">{shortHash(row.closing_hash)}</td>
    </tr>
  );
}

function BarValueInline({ bar }: { bar: Parameters<typeof BarValue>[0]["bar"] }) {
  if (!bar) return <>no Sharpe yet</>;
  return (
    <>
      {bar.sharpe === null ? "out of reach" : stat(bar.sharpe)} at N = {count(bar.n_trials)}
    </>
  );
}
