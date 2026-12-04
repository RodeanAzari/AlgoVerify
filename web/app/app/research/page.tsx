// Research: pick a strategy. Its page shows the latest research run.
import type { Metadata } from "next";
import Link from "next/link";

import { BarValue, Empty, Footer, PageHead, Panel, SyntheticBadge, TopBar } from "@/components/ui";
import { api } from "@/lib/api";
import { count, stat, utc } from "@/lib/format";

export const metadata: Metadata = { title: "Research" };

export default async function ResearchIndex() {
  const strategies = await api.strategies();
  return (
    <>
      <TopBar crumbs={["Research"]} />
      <main className="page">
        <PageHead
          title="Research"
          sub={`${count(strategies.length)} strategies`}
          lede="Quick backtests on development data. The holdout is never mounted, and every changed run is a trial."
        />
        <Panel title="Strategies" meta="newest activity first">
          {strategies.length === 0 ? (
            <Empty>
              <p className="white">No research runs yet.</p>
              <p>
                Start one from the command line, for example <code>make sample-nq-research</code>.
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
                <caption className="visually-hidden">Strategies with research runs</caption>
                <thead>
                  <tr>
                    <th scope="col">Strategy</th>
                    <th scope="col" className="num">
                      Trials
                    </th>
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
                    <tr key={s.strategy_id}>
                      <td className="name-cell">
                        <Link
                          className="primary mono"
                          href={`/app/research/${encodeURIComponent(s.strategy_id)}`}
                        >
                          {s.strategy_id}
                        </Link>{" "}
                        <SyntheticBadge synthetic={s.synthetic} />
                      </td>
                      <td className="num">{count(s.trials)}</td>
                      <td className="num">{stat(s.best_sharpe)}</td>
                      <td className="num">
                        <BarValue bar={s.bar} />
                      </td>
                      <td className="num t2">{utc(s.last_activity)}</td>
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
