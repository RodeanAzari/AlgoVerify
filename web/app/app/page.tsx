// Home: the whole system as a map, each part with live facts read from this machine
// (decision 0069). The ledger, data and trials come from the viewer API; paper trading
// from its own server in live/ (CLAUDE.md rule 16). Facts only: what is on record, never
// what to trade. The page re-reads itself every 10 seconds.
import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { AutoRefresh } from "@/components/AutoRefresh";
import { Footer, PageHead, StatusMark, TopBar } from "@/components/ui";
import { api } from "@/lib/api";
import { count, utc } from "@/lib/format";
import { live, Offline, type Overview } from "@/lib/live";
import { paperLines, runText } from "@/lib/overview";
import { strategyStatus } from "@/lib/status";

export const metadata: Metadata = { title: "Overview" };

async function paper(): Promise<Overview | null> {
  try {
    return await live.overview();
  } catch (e) {
    if (e instanceof Offline) return null;
    throw e;
  }
}

export default async function HomePage() {
  const [strategies, chain, status, overview] = await Promise.all([
    api.strategies(),
    api.chain(),
    api.status(),
    paper(),
  ]);
  const trials = strategies.reduce((sum, s) => sum + s.trials, 0);
  const gated = strategies.filter((s) => s.latest_gated);
  const lines = paperLines(overview);
  const [deployed, reconciled, monitored, killSwitch] = overview ? lines : [lines[0], lines[0]];

  return (
    <>
      <TopBar crumbs={["Overview"]} />
      <main className="page">
        <AutoRefresh everyMs={10_000} />
        <PageHead
          title="AlgoVerify"
          sub="the whole system, read from this machine now"
          lede="Read it top to bottom: data and the record, then testing, then paper trading. Each box shows what is on record and links to its page."
        />

        <Row label="1 · Data and the record">
          <Stage
            title="Market data"
            role="Snapshots the trials read. The holdout is cut off by date and only gate 09 reads it."
          >
            <li>
              {status.snapshots.length
                ? `Snapshots here: ${status.snapshots.join(", ")}`
                : "No snapshot found on this machine."}
            </li>
            {status.holdout.map((h) => (
              <li key={h.root}>
                {h.root}: holdout locked from {h.starts}
              </li>
            ))}
          </Stage>
          <Stage
            title="Ledger"
            role="Every trial recorded before it runs; append-only and hash-chained."
            mark={
              chain.ok ? (
                <span className="state-pass">chain verified</span>
              ) : (
                <span className="badge fail">chain broken</span>
              )
            }
            href="/app/ledger"
            link="Research ledger"
          >
            <li>{count(chain.records)} records</li>
            {!chain.ok ? <li>First bad record: {chain.first_bad_seq ?? "-"}</li> : null}
            <li>Thresholds {status.thresholds_version}</li>
          </Stage>
        </Row>

        <Row label="2 · Testing">
          <Stage
            title="Trials"
            role="A backtest in LEAN, then the gates. Every attempt counts."
            href="/app/strategies"
            link="Strategies"
          >
            <li>
              {count(strategies.length)} strategies, {count(trials)} trials
            </li>
            {status.running.length === 0 ? <li>No trial open now.</li> : null}
            {status.running.map((r) => (
              <li key={r.run_id}>
                <Link href={`/app/runs/${encodeURIComponent(r.run_id)}`}>
                  {r.strategy_id}, trial {r.trial_number}
                </Link>
                : {runText(r)}
                {r.tracked ? "" : ` (started ${utc(r.started_at)})`}
              </li>
            ))}
          </Stage>
          <Stage
            title="Gates 00 to 08"
            role="Twelve ordered tests; the verdict is the first gate failed."
          >
            {gated.length === 0 ? <li>No gated trial yet.</li> : null}
            {gated.map((s) => (
              <li key={s.strategy_id}>
                <Link
                  href={`/app/strategies/${encodeURIComponent(s.strategy_id)}/trials/${s.latest_gated?.trial_number ?? ""}`}
                >
                  {s.strategy_id}
                </Link>
                , latest gated trial: <StatusMark status={strategyStatus(s.latest_gated)} />
              </li>
            ))}
          </Stage>
          <Stage
            title="Gate 09: holdout"
            role="One read of data nothing else has touched, once per strategy."
          >
            <li>
              {status.holdout_reads === 0
                ? "The holdout has never been read."
                : `${count(status.holdout_reads)} holdout ${status.holdout_reads === 1 ? "read" : "reads"} on record.`}
            </li>
          </Stage>
        </Row>

        <Row label="3 · Paper trading, then hand-over">
          <Stage
            title="Paper trading"
            role="Your IBKR paper account only, under the risk guard and kill switch."
            mark={overview ? null : <span className="state-none">server off</span>}
            href="/app/paper"
            link="Paper trading"
          >
            <li>{deployed}</li>
            {killSwitch ? <li>{killSwitch}</li> : null}
          </Stage>
          <Stage
            title="Reconcile and monitor"
            role="Each fill against a LEAN rerun; daily P&L against gate 08's range."
            href="/app/paper"
            link="Paper trading"
          >
            <li>{reconciled}</li>
            {monitored ? <li>{monitored}</li> : null}
          </Stage>
          <Stage
            title="Exit check and hand-over"
            role="Thirty reconciled sessions, then a rule sheet and a program you run yourself."
          >
            <li>
              Run from the terminal: <code>make paper-exit</code>, <code>make rule-sheet</code>,{" "}
              <code>make handover</code>. Their results are not shown here yet.
            </li>
          </Stage>
        </Row>
        <Footer />
      </main>
    </>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section className="map-row" aria-label={label}>
      <h2 className="micro map-label">{label}</h2>
      <ol className="map-stages">{children}</ol>
    </section>
  );
}

function Stage({
  title,
  role,
  mark,
  href,
  link,
  children,
}: {
  title: string;
  role: string;
  mark?: ReactNode;
  href?: string;
  link?: string;
  children: ReactNode;
}) {
  return (
    <li className="stage">
      <div className="stage-head">
        <h3>{title}</h3>
        {mark}
      </div>
      <p className="stage-role">{role}</p>
      <ul className="stage-facts">{children}</ul>
      {href ? (
        <Link className="stage-link" href={href}>
          {link ?? "Open"}
        </Link>
      ) : null}
    </li>
  );
}
