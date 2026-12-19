"use client";
// A trial as it runs (design/app-run-in-progress.html; decision 0068). It asks the page's
// own server for the run's progress every few seconds until the ledger has closed the
// run, then links to the full report. Whether the run ended comes from the ledger.
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { Metrics, PageHead, Panel, StatusMark } from "@/components/ui";
import { gateValue, utc } from "@/lib/format";
import {
  clockText,
  elapsedSeconds,
  type LiveGate,
  liveGates,
  logTime,
  nowText,
  progressUrl,
  type RunProgress,
} from "@/lib/run-progress";
import { endingStatus } from "@/lib/status";

const EVERY_MS = 3000;
const OP_TEXT: Record<string, string> = { ">=": "≥", ">": ">", "<=": "≤", "<": "<" };

export function RunLive({ initial }: { initial: RunProgress }) {
  const [p, setP] = useState(initial);
  const [now, setNow] = useState(() => Date.now());
  const [offline, setOffline] = useState(false);
  const ended = p.closed;
  const log = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Keep the newest line in sight as lines arrive; the log is oldest first.
    const el = log.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [p.log.length]);

  useEffect(() => {
    if (ended) return;
    let stop = false;
    const url = progressUrl(p.run_id);
    const ask = async () => {
      try {
        const response = await fetch(url, { cache: "no-store" });
        if (!response.ok) throw new Error(String(response.status));
        const next = (await response.json()) as RunProgress;
        if (!stop) {
          setP(next);
          setOffline(false);
        }
      } catch {
        if (!stop) setOffline(true); // kept on screen as last seen; asked again next tick
      }
    };
    const poll = setInterval(() => void ask(), EVERY_MS);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      stop = true;
      clearInterval(poll);
      clearInterval(tick);
    };
  }, [ended, p.run_id]);

  const gates = liveGates(p);
  const judged = gates.filter(
    (g) => g.state !== "running" && g.state !== "queued" && g.state !== "not run",
  );
  const passed = gates.filter((g) => g.state === "pass").length;
  const elapsed = elapsedSeconds(p, now);
  const report = `/app/strategies/${encodeURIComponent(p.strategy_id)}/trials/${p.trial_number}`;

  return (
    <>
      <PageHead
        title={<span className="mono">{p.strategy_id}</span>}
        badge={
          ended ? (
            <StatusMark status={endingStatus(p.ending, p.mode)} />
          ) : (
            <span className="badge outline">running{p.gate ? ` / gate ${p.gate}` : ""}</span>
          )
        }
        sub={`trial ${p.trial_number} / started ${utc(p.started_at)} / ${p.mode ?? "mode not recorded"} run / thresholds ${p.thresholds_version ?? "-"} / data until ${p.data_until ?? "-"}`}
        lede={
          ended ? (
            <>
              The ledger has closed this run. <Link href={report}>See the full report</Link>.
            </>
          ) : (
            "You can close this page. The run goes on, and its result is saved to the ledger whatever it is."
          )
        }
      />
      {offline ? (
        <p className="notice" role="status">
          Cannot reach the viewer right now. Showing what was last seen; asking again.
        </p>
      ) : null}
      {!p.tracked ? (
        <p className="notice">
          {ended
            ? "This run's progress was not tracked. Its ending below comes from the ledger."
            : "This run's progress is not tracked: the command that started it writes no progress file, or the file is gone. The page will show its ending when the ledger records one."}
        </p>
      ) : null}
      <Metrics
        label="Run progress"
        items={[
          {
            label: "Gates passed",
            value: `${passed} of ${judged.length}`,
            note: `${judged.length} judged so far`,
          },
          {
            label: ended ? "Ended" : "Now running",
            value: ended ? (p.ending?.status ?? "closed") : (p.gate ?? "-"),
            note: ended
              ? !p.ending
                ? "ending not kept"
                : p.ending.first_failed
                  ? `verdict gate ${p.ending.first_failed}`
                  : "no gate failed"
              : (nowText(p) ?? ""),
          },
          {
            label: "Elapsed",
            value: elapsed === null ? "-" : clockText(elapsed),
            note: ended
              ? elapsed === null
                ? "no progress file to measure from"
                : "start to last update"
              : elapsed === null
                ? "unknown: progress not tracked"
                : "no estimate of time left",
          },
          {
            label: "Last update",
            value: p.updated_at ? logTime(p.updated_at) : "-",
            note: "UTC, from the progress file",
          },
          { label: "Holdout", value: "locked", note: "opens at gate 09 only" },
        ]}
      />
      <div className="columns">
        <div className="stack">
          <Panel
            title="Gates"
            meta={`${passed} passed / ${gates.filter((g) => g.state === "running").length} running / ${gates.filter((g) => g.state === "queued").length} queued`}
          >
            <GatesTable gates={gates} />
          </Panel>
        </div>
        <div className="stack">
          <Panel title="Run log" meta={ended ? "ended" : "live"}>
            {p.log.length ? (
              <div
                className="runlog"
                ref={log}
                tabIndex={0}
                role="region"
                aria-label="Run log, scrolls"
              >
                <ol>
                  {p.log.map((line, i) => (
                    <li key={i} className={i === p.log.length - 1 && !ended ? "latest" : undefined}>
                      <time className="t">{logTime(line.at)}</time>
                      <span>{line.text}</span>
                    </li>
                  ))}
                </ol>
              </div>
            ) : (
              <div className="panel-body">
                <p>No log for this run.</p>
              </div>
            )}
          </Panel>
          <p className="note-after">
            To stop the run, press Ctrl-C in the terminal running it. A stopped run still counts as
            a trial.
          </p>
        </div>
      </div>
    </>
  );
}

function GatesTable({ gates }: { gates: LiveGate[] }) {
  return (
    <div className="table-wrap" tabIndex={0} role="region" aria-label="Table, scrolls sideways">
      <table className="data">
        <caption className="visually-hidden">Gates in order, as the run reaches them</caption>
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
          {gates.map((g) => (
            <tr
              key={g.gate}
              className={
                g.state === "running"
                  ? "running"
                  : g.state === "fail" || g.state === "error"
                    ? "failed"
                    : undefined
              }
            >
              <td className="mono">{g.gate}</td>
              <td>
                <span className="primary">{g.name}</span>
                {g.statistic ? <span className="secondary">{g.statistic}</span> : null}
                {g.afterRejection ? <span className="secondary">after rejection</span> : null}
              </td>
              <td className="num">{g.value ? gateValue(g.value) : ""}</td>
              <td className="num t2">
                {g.op && g.mark ? `${OP_TEXT[g.op] ?? g.op} ${g.mark}` : ""}
              </td>
              <td className="num">
                <State state={g.state} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function State({ state }: { state: LiveGate["state"] }) {
  switch (state) {
    case "pass":
      return <span className="state-pass">pass</span>;
    case "fail":
    case "error":
      return <span className="badge fail">{state}</span>;
    case "running":
      return <span className="badge outline">running</span>;
    case "reported":
      return <span className="state-reported">reported</span>;
    default:
      return <span className="state-none">{state}</span>;
  }
}
