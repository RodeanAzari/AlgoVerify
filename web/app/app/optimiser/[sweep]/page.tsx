// A sweep's whole surface (design/app-optimiser.html; decision 0037). Every combination
// is a trial. The suggestion is the middle of a stable region, never the single best cell
// (owner, 3 Dec). Picking a setting stays on the command line (owner, 4 Dec).
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { Footer, Metrics, PageHead, Panel, SyntheticBadge, TopBar } from "@/components/ui";
import { api, NotFound, type SweepCellView, type SweepView } from "@/lib/api";
import { count, dollars, stat, utc } from "@/lib/format";
import { grid, shade } from "@/lib/surface";

export const metadata: Metadata = { title: "Optimiser" };

export default async function SweepPage({ params }: { params: Promise<{ sweep: string }> }) {
  const { sweep: sweepId } = await params;
  const sweep = await api.sweep(sweepId).catch((e: unknown) => {
    if (e instanceof NotFound) notFound();
    throw e;
  });
  const cells = sweep.cells;
  const suggested = sweep.suggested === null ? undefined : cells[sweep.suggested];
  const best = sweep.best.map((i) => cells[i]).filter((c): c is SweepCellView => !!c);
  const bestShown = best[0];
  const bestIsSuggested = sweep.suggested !== null && sweep.best.includes(sweep.suggested);
  const research = `/app/research/${encodeURIComponent(sweep.strategy_id)}`;

  return (
    <>
      <TopBar
        crumbs={[
          <Link key="o" href="/app/optimiser">
            Optimiser
          </Link>,
          sweep.strategy_id,
        ]}
        facts={
          <>
            <span>trials now {count(sweep.bar_now.n_trials - 1)}</span>
            <span>gate 06 needs {barText(sweep.bar_now.sharpe)}</span>
          </>
        }
      />
      <main className="page">
        <PageHead
          title="Parameter sweep"
          badge={<SyntheticBadge synthetic={sweep.synthetic} />}
          sub={`${sweep.strategy_id} / ${count(cells.length)} combinations / ${utc(sweep.created_at)} / ${count(sweep.completed)} completed`}
          lede="Every combination is a trial. The whole surface is shown, and the suggestion is the middle of a stable region, never the single best cell."
        />
        <Metrics
          label="Sweep summary"
          items={[
            { label: "Combinations", value: count(cells.length), note: "each one counted" },
            {
              label: "Profitable",
              value: count(sweep.profitable),
              note: `of ${count(sweep.completed)} completed, net of costs`,
            },
            {
              label: "Best cell",
              value: stat(bestShown?.sharpe),
              note: bestIsSuggested ? "also the suggestion" : "not suggested",
            },
            {
              label: "Suggested",
              value: stat(suggested?.neighbour_mean),
              note: suggested ? "mean Sharpe with its neighbours" : "no stable region found",
            },
            { label: "Spread of Sharpe", value: stat(sweep.spread), note: "feeds gate 06" },
          ]}
        />
        <div className="columns">
          <div className="stack">
            <Panel title="Sharpe by setting" meta="annualised, net of costs">
              <Heatmap sweep={sweep} />
              <div className="legend">
                <span>
                  <span className="key-solid" aria-hidden="true" /> suggested
                </span>
                <span>
                  <span className="key-dashed" aria-hidden="true" /> best single cell, not suggested
                </span>
                <span>
                  <span className="key-hollow" aria-hidden="true" /> loses money or zero
                </span>
              </div>
            </Panel>
            <Panel
              title="Suggested setting against the best cell"
              foot={
                <p>
                  A setting whose neighbours fall away is a peak, and peaks rarely survive new data.
                  The choice is yours and is recorded.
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
                  <caption className="visually-hidden">
                    The suggested setting beside the best single cell
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col"></th>
                      <th scope="col">Setting</th>
                      <th scope="col" className="num">
                        Sharpe
                      </th>
                      <th scope="col" className="num">
                        Mean of neighbours
                      </th>
                      <th scope="col" className="num">
                        Worst neighbour
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {suggested ? <CompareRow label="Suggested" cell={suggested} /> : null}
                    {best.map((c) => (
                      <CompareRow key={c.run_id} label="Best cell" cell={c} />
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
            <CellsPanel sweep={sweep} research={research} />
          </div>
          <div className="stack">
            <Panel
              title="What this sweep cost"
              foot={<p>The bar before and its estimate after were shown before the sweep ran.</p>}
            >
              <dl className="facts">
                <div>
                  <dt>trials before</dt>
                  <dd>{count(sweep.trials_before)}</dd>
                </div>
                <div>
                  <dt>trials added</dt>
                  <dd>{count(cells.length)}</dd>
                </div>
                <div>
                  <dt>gate 06 needed before</dt>
                  <dd>{barText(sweep.bar_before.sharpe)}</dd>
                </div>
                <div>
                  <dt>estimate shown for after</dt>
                  <dd>{barText(sweep.bar_after.sharpe)}</dd>
                </div>
                <div>
                  <dt>gate 06 needs now</dt>
                  <dd>
                    {barText(sweep.bar_now.sharpe)} at N = {count(sweep.bar_now.n_trials)}
                  </dd>
                </div>
              </dl>
            </Panel>
            <Panel title="Declared ranges" meta="locked when the sweep started">
              <dl className="facts">
                {Object.entries(sweep.axes).map(([name, values]) => (
                  <div key={name}>
                    <dt className="mono">{name}</dt>
                    <dd>{values.join(", ")}</dd>
                  </div>
                ))}
              </dl>
            </Panel>
            <Panel title="Recorded picks" meta="in the ledger">
              {sweep.choices.length === 0 ? (
                <div className="panel-body">
                  <p>No setting picked yet. Picks are made from the command line and recorded.</p>
                </div>
              ) : (
                <dl className="facts">
                  {sweep.choices.map((c, i) => {
                    const picked = cells.find((cell) => cell.run_id === c.run_id);
                    return (
                      <div key={i}>
                        <dt>
                          {picked ? settingText(picked) : "a cell"}
                          {c.suggested ? ", the suggestion" : ", not the suggestion"}
                        </dt>
                        <dd>{typeof c.created_at === "string" ? utc(c.created_at) : ""}</dd>
                      </div>
                    );
                  })}
                </dl>
              )}
            </Panel>
            <Panel title="Next step">
              <div className="panel-body">
                <p>
                  Pick a setting and send it to a full audit, from the command line. It runs the
                  gates against {count(sweep.bar_now.n_trials - 1)} trials. The holdout has not been
                  read.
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

function barText(sharpe: number | null): string {
  return sharpe === null ? "out of reach" : stat(sharpe);
}

function settingText(cell: SweepCellView): string {
  return Object.entries(cell.values)
    .map(([k, v]) => `${k} ${v}`)
    .join(", ");
}

function CompareRow({ label, cell }: { label: string; cell: SweepCellView }) {
  return (
    <tr>
      <th scope="row" className="primary">
        {label}
      </th>
      <td className="mono">{settingText(cell)}</td>
      <td className="num">{stat(cell.sharpe)}</td>
      <td className="num">{stat(cell.neighbour_mean)}</td>
      <td className="num">{stat(cell.worst_neighbour)}</td>
    </tr>
  );
}

function Heatmap({ sweep }: { sweep: SweepView }) {
  const g = grid(sweep.axes, sweep.cells);
  if (!g) {
    return (
      <div className="panel-body">
        <p>More than two parameters were swept; every cell is in the table below.</p>
      </div>
    );
  }
  const highest = Math.max(0, ...sweep.cells.map((c) => c.sharpe ?? 0));
  const suggestedId = sweep.suggested === null ? null : sweep.cells[sweep.suggested]?.run_id;
  const bestIds = new Set(sweep.best.map((i) => sweep.cells[i]?.run_id));
  return (
    <div className="heat-wrap" tabIndex={0} role="region" aria-label="Heatmap, scrolls sideways">
      <table className="heat">
        <caption className="visually-hidden">
          Sharpe for each setting of {g.rowAxis ? `${g.rowAxis} (rows) and ` : ""}
          {g.colAxis} (columns)
        </caption>
        <thead>
          <tr>
            <th scope="col">{g.rowAxis ? `${g.rowAxis} \\ ${g.colAxis}` : g.colAxis}</th>
            {g.cols.map((v) => (
              <th scope="col" key={v}>
                {v}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {g.rows.map((rv, r) => (
            <tr key={rv || "row"}>
              <th scope="row">{g.rowAxis ? rv : "Sharpe"}</th>
              {g.cols.map((cv, c) => {
                const cell = g.at(r, c);
                const marks = [
                  shade(cell?.sharpe ?? null, highest),
                  cell && cell.run_id === suggestedId ? "suggested" : "",
                  cell && bestIds.has(cell.run_id) && cell.run_id !== suggestedId ? "best" : "",
                ];
                const role =
                  cell?.run_id === suggestedId
                    ? ", suggested"
                    : cell && bestIds.has(cell.run_id)
                      ? ", best cell, not suggested"
                      : "";
                return (
                  <td key={cv} className={marks.filter(Boolean).join(" ")}>
                    {stat(cell?.sharpe)}
                    <span className="visually-hidden">{role}</span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CellsPanel({ sweep, research }: { sweep: SweepView; research: string }) {
  return (
    <Panel title="Every cell" meta={`${count(sweep.cells.length)} trials`}>
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Table, scrolls sideways">
        <table className="data">
          <caption className="visually-hidden">Every cell of the sweep, in grid order</caption>
          <thead>
            <tr>
              <th scope="col">Trial</th>
              <th scope="col">Setting</th>
              <th scope="col">Ending</th>
              <th scope="col" className="num">
                Sharpe
              </th>
              <th scope="col" className="num">
                Neighbours
              </th>
              <th scope="col" className="num">
                Net P&amp;L
              </th>
            </tr>
          </thead>
          <tbody>
            {sweep.cells.map((c) => (
              <tr key={c.run_id}>
                <td className="num">
                  <Link href={`${research}?run=${encodeURIComponent(c.run_id)}`}>
                    {c.trial_number}
                  </Link>
                </td>
                <td className="mono">{settingText(c)}</td>
                <td className="mono t2">{c.status ?? "not kept"}</td>
                <td className="num">{stat(c.sharpe)}</td>
                <td className="num t2">{stat(c.neighbour_mean)}</td>
                <td className="num">{c.net_pnl ? dollars(c.net_pnl) : "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
