// Optimiser: every recorded sweep, newest first. Planning and running a sweep stay on the
// command line until a job worker exists (owner, 4 Dec).
import type { Metadata } from "next";
import Link from "next/link";

import { Empty, Footer, PageHead, Panel, TopBar } from "@/components/ui";
import { api } from "@/lib/api";
import { count, utc } from "@/lib/format";

export const metadata: Metadata = { title: "Optimiser" };

export default async function OptimiserIndex() {
  const strategies = await api.strategies();
  const lists = await Promise.all(
    strategies
      .filter((s) => s.sweeps > 0)
      .map(async (s) => (await api.sweeps(s.strategy_id)).map((w) => ({ ...w, strategy: s }))),
  );
  const sweeps = lists.flat().sort((a, b) => b.created_at.localeCompare(a.created_at));
  return (
    <>
      <TopBar crumbs={["Optimiser"]} />
      <main className="page">
        <PageHead
          title="Optimiser"
          sub={`${count(sweeps.length)} sweeps`}
          lede="Every combination in a sweep is a trial and raises gate 06's bar. The cost is shown before anything runs."
        />
        <Panel title="Sweeps" meta="newest first">
          {sweeps.length === 0 ? (
            <Empty>
              <p className="white">No sweeps yet.</p>
              <p>
                Plan and run one from the command line, for example{" "}
                <code>make sample-nq-sweep</code>.
              </p>
            </Empty>
          ) : (
            <div
              className="table-wrap"
              tabIndex={0}
              role="region"
              aria-label="Table, scrolls sideways"
            >
              <table className="data">
                <caption className="visually-hidden">Recorded parameter sweeps</caption>
                <thead>
                  <tr>
                    <th scope="col">Sweep</th>
                    <th scope="col">Parameters</th>
                    <th scope="col" className="num">
                      Cells
                    </th>
                    <th scope="col" className="num">
                      Trials before
                    </th>
                    <th scope="col" className="num">
                      Recorded
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {sweeps.map((w) => (
                    <tr key={w.sweep_id}>
                      <td className="name-cell">
                        <Link
                          className="primary mono"
                          href={`/app/optimiser/${encodeURIComponent(w.sweep_id)}`}
                        >
                          {w.strategy.strategy_id}
                        </Link>
                        <span className="secondary">{w.sweep_id.slice(0, 8)}</span>
                      </td>
                      <td className="mono">
                        {Object.entries(w.axes)
                          .map(([k, v]) => `${k}: ${v.length} values`)
                          .join("; ")}
                      </td>
                      <td className="num">{count(w.n_cells)}</td>
                      <td className="num">{count(w.trials_before)}</td>
                      <td className="num t2">{utc(w.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
        <Footer />
      </main>
    </>
  );
}
