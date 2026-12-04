// Parts of a run shared by the research page and the audit report.
import { EquityChart } from "@/components/charts";
import { Empty, Panel } from "@/components/ui";
import type { RunDetail } from "@/lib/api";
import { count, decimal, percent, shortHash, utc } from "@/lib/format";

export function EquityPanel({ run }: { run: RunDetail }) {
  return (
    <Panel
      title="Equity and drawdown"
      meta="net of costs, at each session close"
      foot={
        run.synthetic ? (
          <p>Synthetic data: made-up prices from the sample generator, not market history.</p>
        ) : undefined
      }
    >
      {run.stats ? (
        <EquityChart equity={run.equity} drawdown={run.drawdown} />
      ) : (
        <Empty>
          <p>Results for this run are not available: {run.result}.</p>
        </Empty>
      )}
    </Panel>
  );
}

const SHOWN_TRADES = 20;

export function TradesPanel({ run }: { run: RunDetail }) {
  const trades = [...run.trades].reverse().slice(0, SHOWN_TRADES);
  return (
    <Panel
      title="Trades"
      meta={`${count(run.trades.length)} / showing the latest ${count(trades.length)}`}
      foot={<p>Points are per contract, from entry to exit, before costs. Times are UTC.</p>}
    >
      {trades.length === 0 ? (
        <Empty>
          <p>No trades{run.stats ? " in this run" : ": results not available"}.</p>
        </Empty>
      ) : (
        <div className="table-wrap" tabIndex={0} role="region" aria-label="Table, scrolls sideways">
          <table className="data">
            <caption className="visually-hidden">Round-trip trades, newest first</caption>
            <thead>
              <tr>
                <th scope="col" className="num">
                  #
                </th>
                <th scope="col">Contract</th>
                <th scope="col">Side</th>
                <th scope="col" className="num">
                  Qty
                </th>
                <th scope="col" className="num">
                  Entry
                </th>
                <th scope="col" className="num">
                  Exit
                </th>
                <th scope="col" className="num">
                  Points
                </th>
              </tr>
            </thead>
            <tbody>
              {trades.map((t) => (
                <tr key={t.n}>
                  <td className="num">{count(t.n)}</td>
                  <td className="mono">{t.symbol}</td>
                  <td className="mono">{t.side}</td>
                  <td className="num">{decimal(t.quantity)}</td>
                  <td className="num">
                    {decimal(t.entry_price)}
                    <span className="secondary">{utc(t.entry_time)}</span>
                  </td>
                  <td className="num">
                    {t.exit_price ? decimal(t.exit_price) : "open"}
                    {t.exit_time ? <span className="secondary">{utc(t.exit_time)}</span> : null}
                  </td>
                  <td className="num">{t.points ? decimal(t.points, { signed: true }) : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

/** What reproduces the run (CLAUDE.md: seed, snapshot, engine version, code hash). */
export function ReproPanel({ run, record }: { run: RunDetail; record: string | null }) {
  const facts: [string, string][] = [
    ["Run", run.run_id],
    ["Recorded", utc(run.created_at)],
    ["Seed", String(run.seed)],
    ["Code hash", shortHash(run.code_hash)],
    ["Data snapshot", shortHash(run.data_snapshot_id)],
    ["Data until", run.data_until ?? "-"],
    ["Engine", shortHash(run.engine_version.split("@sha256:")[1] ?? run.engine_version)],
    ["Pipeline", run.pipeline_version.slice(0, 12)],
    ["Thresholds", run.thresholds_version ?? "-"],
    ["Closing record", shortHash(record)],
  ];
  return (
    <Panel title="Reproducibility" meta="what reruns it">
      <dl className="facts">
        {facts.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

export function ParametersPanel({ run }: { run: RunDetail }) {
  const entries = Object.entries(run.parameters).sort(([a], [b]) => a.localeCompare(b));
  return (
    <Panel title="Parameters" meta={`trial ${run.trial_number}`}>
      <dl className="facts">
        {entries.map(([k, v]) => (
          <div key={k}>
            <dt className="mono">{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

export function drawdownText(maxDrawdown: string): string {
  return percent(-Number(maxDrawdown), 2);
}
