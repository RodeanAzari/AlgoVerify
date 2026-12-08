// The portfolio view (design/app-portfolio.html; decision 0048): how the owner's
// strategies behave together on their overlapping sessions. Every figure is reported,
// with no pass mark, and nothing here says to add, remove or size a strategy (rule 11).
// Weights come from the address (?member=<run>&weight=<w>); changing them from the page
// waits for a job worker (owner, 4 Dec).
import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { PortfolioChart } from "@/components/charts";
import {
  Empty,
  Footer,
  Metrics,
  PageHead,
  Panel,
  StatusMark,
  SyntheticBadge,
  TopBar,
} from "@/components/ui";
import { api, NotFound, type CombinedView, type PortfolioView } from "@/lib/api";
import { count, percent, stat } from "@/lib/format";
import { chosenAddition, dateSpan, memberStatus, portfolioQuery } from "@/lib/portfolio";

export const metadata: Metadata = { title: "Portfolio" };

type Search = Record<string, string | string[] | undefined>;

const LEDE =
  "How your strategies behave together. Figures are reported, with no pass mark, and are hypothetical.";

const fall = (share: number) => percent(-share);

export default async function PortfolioPage({ searchParams }: { searchParams: Promise<Search> }) {
  const search = await searchParams;
  const read = await api.portfolio(portfolioQuery(search)).catch((e: unknown) => {
    if (e instanceof NotFound) notFound();
    throw e;
  });
  return (
    <>
      <TopBar crumbs={["Portfolio"]} facts={<span>weights from the address</span>} />
      <main className="page">
        {"refused" in read ? (
          <Refused reason={read.refused} />
        ) : (
          <View p={read.view} search={search} />
        )}
        <Footer />
      </main>
    </>
  );
}

function Refused({ reason }: { reason: string }) {
  return (
    <>
      <PageHead title="Portfolio" lede={LEDE} />
      <Panel title="Nothing to combine">
        <Empty>
          <p className="white">This portfolio can&apos;t be built: {reason}.</p>
          <p>
            Members are completed runs with kept results, for example{" "}
            <code>
              /app/portfolio?member=&lt;run&gt;&amp;weight=3&amp;member=&lt;run&gt;&amp;weight=1
            </code>
            .
          </p>
        </Empty>
      </Panel>
    </>
  );
}

function View({ p, search }: { p: PortfolioView; search: Search }) {
  const n = p.members.length;
  const pairs = (n * (n - 1)) / 2;
  const research = p.members.some((m) => m.status === "research");
  const added = chosenAddition(p.additions, search.adds);
  return (
    <>
      <PageHead
        title="Portfolio"
        badge={<SyntheticBadge synthetic={p.synthetic} />}
        sub={`${count(n)} strategies / overlapping dates ${dateSpan(p.dates)} / development data`}
        lede={LEDE}
      />
      <Metrics
        label="Portfolio summary"
        items={[
          { label: "Strategies", value: count(n), note: "one completed run each" },
          {
            label: "Combined Sharpe",
            value: stat(p.combined.sharpe),
            note: "at the weights below",
          },
          {
            label: "Combined drawdown",
            value: fall(p.combined.max_drawdown),
            note: "worst, overlapping dates",
          },
          {
            label: "Drawdown range",
            value: `${percent(p.drawdown_range[0])} to ${percent(p.drawdown_range[1])}`,
            note: `5th to 95th, ${count(p.paths)} resampled paths`,
          },
          {
            label: "Average correlation",
            value: stat(p.average_correlation),
            note: pairs ? `session returns, ${count(pairs)} pairs` : "needs two strategies",
          },
          {
            label: "Peak margin used",
            value: percent(p.combined.peak_margin, 0),
            note: "of stated capital, initial margin",
          },
        ]}
      />
      <div className="columns">
        <div className="stack">
          <Panel title="Combined equity" meta="white: combined / grey: each strategy">
            <PortfolioChart
              dates={p.dates}
              combined={p.equity}
              members={p.members.map((m, i) => ({
                name: m.strategy_id,
                equity: p.member_equity[i] ?? [],
              }))}
            />
          </Panel>
          <Panel
            title="Strategies"
            meta="weights sum to 100%"
            foot={
              research ? (
                <p>
                  A strategy still in research is shown for planning only. Its figures have not been
                  through the gates.
                </p>
              ) : undefined
            }
          >
            <div
              className="table-wrap"
              tabIndex={0}
              role="region"
              aria-label="Table, scrolls sideways"
            >
              <table className="data">
                <caption className="visually-hidden">Each strategy at its weight</caption>
                <thead>
                  <tr>
                    <th scope="col">Strategy</th>
                    <th scope="col" className="num">
                      Weight
                    </th>
                    <th scope="col" className="num">
                      Sharpe
                    </th>
                    <th scope="col" className="num">
                      Drawdown
                    </th>
                    <th scope="col" className="num">
                      Risk share
                    </th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {p.members.map((m) => (
                    <tr key={m.run_id}>
                      <td className="name-cell">
                        <Link
                          className="primary mono"
                          href={`/app/strategies/${encodeURIComponent(m.strategy_id)}/trials/${m.trial_number}`}
                        >
                          {m.strategy_id}
                        </Link>
                        <span className="secondary">
                          trial {count(m.trial_number)} of {count(m.trials)}
                        </span>
                      </td>
                      <td className="num">{percent(m.weight, 0)}</td>
                      <td className="num">{stat(m.sharpe)}</td>
                      <td className="num">{fall(m.max_drawdown)}</td>
                      <td className="num">
                        {m.share_of_risk === null ? "-" : percent(m.share_of_risk, 0)}
                      </td>
                      <td>
                        <StatusMark status={memberStatus(m.status)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
          <Panel title="Correlation of session returns" meta="overlapping dates only">
            <div
              className="table-wrap"
              tabIndex={0}
              role="region"
              aria-label="Table, scrolls sideways"
            >
              <table className="data">
                <caption className="visually-hidden">
                  Correlation of each pair of strategies&apos; session returns
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Strategy</th>
                    {p.members.map((m, j) => (
                      <th key={m.run_id} scope="col" className="num">
                        {j + 1}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {p.members.map((m, i) => (
                    <tr key={m.run_id}>
                      <td className="name-cell mono">
                        {i + 1} {m.strategy_id}
                      </td>
                      {(p.correlation[i] ?? []).map((c, j) => (
                        <td key={j} className="num">
                          {stat(c)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>
        <div className="stack">
          {added ? (
            <Panel
              title={`What ${added.strategy_id} adds`}
              meta={n > 1 ? `compared with the other ${count(n - 1)}` : "the only strategy"}
              foot={
                <p>Reported for your decision. Nothing here says to add or remove a strategy.</p>
              }
            >
              <dl className="facts">
                <Change
                  label="combined Sharpe"
                  without={added.without}
                  with_it={added.with_it}
                  show={(c) => stat(c.sharpe)}
                />
                <Change
                  label="combined drawdown"
                  without={added.without}
                  with_it={added.with_it}
                  show={(c) => fall(c.max_drawdown)}
                />
                <Change
                  label="peak margin used"
                  without={added.without}
                  with_it={added.with_it}
                  show={(c) => percent(c.peak_margin, 0)}
                />
                <div>
                  <dt>highest correlation</dt>
                  <dd>
                    {added.highest_correlation
                      ? `${stat(added.highest_correlation.correlation)}, with ${added.highest_correlation.strategy_id}`
                      : "-"}
                  </dd>
                </div>
              </dl>
              {n > 1 ? (
                <div className="panel-body">
                  <p>
                    Show another:{" "}
                    {p.additions
                      .filter((a) => a.strategy_id !== added.strategy_id)
                      .map((a, k) => (
                        <span key={a.strategy_id}>
                          {k > 0 ? ", " : null}
                          <Link href={addsHref(search, a.strategy_id)}>{a.strategy_id}</Link>
                        </span>
                      ))}
                  </p>
                </div>
              ) : null}
            </Panel>
          ) : null}
          <Panel
            title="Margin together"
            meta="share of stated capital"
            foot={
              <p>
                Initial margin on the most contracts held at any time in a session, so overnight and
                day-trade margin are overstated, never understated.
              </p>
            }
          >
            <dl className="facts">
              <div>
                <dt>peak, all strategies</dt>
                <dd>{percent(p.combined.peak_margin, 0)}</dd>
              </div>
              {p.members.map((m) => (
                <div key={m.run_id}>
                  <dt>{m.strategy_id}, of its own cash</dt>
                  <dd>{percent(m.peak_margin, 0)}</dd>
                </div>
              ))}
            </dl>
          </Panel>
          <Panel title="Weights" meta="read-only">
            <div className="panel-body">
              <p>
                Weights are shares of a stated capital, rebalanced every session. Set them in the
                address:{" "}
                <code>?member=&lt;run&gt;&amp;weight=3&amp;member=&lt;run&gt;&amp;weight=1</code>.
                With none, each strategy&apos;s latest trial with a kept result is used at equal
                weights.
              </p>
            </div>
          </Panel>
        </div>
      </div>
    </>
  );
}

function Change({
  label,
  without,
  with_it,
  show,
}: {
  label: string;
  without: CombinedView | null | undefined;
  with_it: CombinedView;
  show: (c: CombinedView) => string;
}) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{without ? `${show(without)} to ${show(with_it)}` : show(with_it)}</dd>
    </div>
  );
}

function addsHref(search: Search, strategy: string): string {
  const query = portfolioQuery(search);
  const join = query ? "&" : "?";
  return `/app/portfolio${query}${join}adds=${encodeURIComponent(strategy)}`;
}
