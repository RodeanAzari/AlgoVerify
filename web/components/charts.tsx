// Hand-built SVG charts (docs/05, "Design system"). Colours come from classes in
// app/styles.css that use the tokens: blue for backtest series, muted grey for drawdown,
// a dashed line for gate 06's bar. Every chart has role="img" and a description that
// states what it shows.
import { count, decimal, percent, stat } from "@/lib/format";
import { extent, linear, linePath, tickDigits, ticks } from "@/lib/scale";

const W = 680;
const LW = 460; // the ledger chart sits in the narrow column
const PAD = { left: 84, right: 16, top: 16, bottom: 28 };

export interface LedgerPoint {
  trial: number;
  sharpe: number | null;
  needed: number | null;
}

/** Each trial's Sharpe as a square, gate 06's bar at that trial as a dashed line. */
export function LedgerChart({ points }: { points: LedgerPoint[] }) {
  const H = 240;
  const values = points.flatMap((p) => [p.sharpe, p.needed]).filter((v): v is number => v !== null);
  const span = extent([0, ...values]);
  const trials = extent(points.map((p) => p.trial));
  if (!span || !trials || values.length === 0) {
    return <p className="empty">No trial has a Sharpe yet.</p>;
  }
  const x = linear(trials[0] - 0.5, trials[1] + 0.5, PAD.left, LW - PAD.right);
  const y = linear(span[0], span[1], H - PAD.bottom, PAD.top);
  const needed = points.filter((p) => p.needed !== null);
  const last = points[points.length - 1];
  const best = Math.max(...points.map((p) => p.sharpe ?? Number.NEGATIVE_INFINITY));
  const description =
    `Sharpe of each of ${count(points.length)} trials beside the Sharpe gate 06 needed at that trial. ` +
    `Best so far ${stat(best)}; at the latest trial the bar was ${stat(last?.needed)}.`;
  const xTicks = ticks(trials[0], trials[1], Math.min(6, trials[1] - trials[0] || 1)).filter(
    Number.isInteger,
  );
  return (
    <div className="chart-wrap" tabIndex={0} role="region" aria-label="Chart, scrolls sideways">
      <svg className="chart" viewBox={`0 0 ${LW} ${H}`} role="img" aria-label={description}>
        <YAxis y={y} values={ticks(span[0], span[1], 4)} format={(v) => stat(v, 1)} />
        {xTicks.map((t) => (
          <text key={t} className="c-tick" x={x(t)} y={H - 8} textAnchor="middle">
            {t}
          </text>
        ))}
        {needed.length > 1 ? (
          <path
            className="c-bar-line"
            d={linePath(needed.map((p) => [x(p.trial), y(p.needed ?? 0)]))}
          />
        ) : null}
        {points.map((p) =>
          p.sharpe === null ? null : (
            <rect
              key={p.trial}
              className={p === last ? "c-point-last" : "c-point"}
              x={x(p.trial) - 3.5}
              y={y(p.sharpe) - 3.5}
              width="7"
              height="7"
            />
          ),
        )}
      </svg>
    </div>
  );
}

/** Equity at each session close, with the drawdown below it on its own scale. */
export function EquityChart({
  equity,
  drawdown,
}: {
  equity: [number, string][];
  drawdown: [number, string][];
}) {
  const H = 300;
  const split = 210; // equity above, drawdown below
  const times = extent(equity.map(([t]) => t));
  const levels = extent(equity.map(([, v]) => Number(v)));
  if (!times || !levels || equity.length < 2) {
    return <p className="empty">This run kept fewer than two equity points.</p>;
  }
  const dd = drawdown.map(([t, v]) => [t, Number(v)] as const);
  const worst = Math.min(0, ...dd.map(([, v]) => v));
  const x = linear(times[0], times[1], PAD.left, W - PAD.right);
  const y = linear(levels[0], levels[1], split - 12, PAD.top);
  const yd = linear(worst, 0, H - PAD.bottom, split + 8);
  const area =
    linePath(dd.map(([t, v]) => [x(t), yd(v)])) +
    `L${x(times[1]).toFixed(1)},${yd(0).toFixed(1)}L${x(times[0]).toFixed(1)},${yd(0).toFixed(1)}Z`;
  const first = equity[0]?.[1] ?? "0";
  const final = equity[equity.length - 1]?.[1] ?? "0";
  const description =
    `Equity from ${decimal(first)} to ${decimal(final)} over ${count(equity.length)} session closes; ` +
    `deepest drawdown ${percent(worst)}.`;
  return (
    <div className="chart-wrap" tabIndex={0} role="region" aria-label="Chart, scrolls sideways">
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={description}>
        <YAxis y={y} values={ticks(levels[0], levels[1], 4)} format={(v) => count(v)} />
        <YAxis y={yd} values={[0, worst]} format={(v) => percent(v, 1)} />
        <TimeTicks x={x} from={times[0]} to={times[1]} y={H - 8} />
        <path className="c-area" d={area} />
        <path className="c-line" d={linePath(equity.map(([t, v]) => [x(t), y(Number(v))]))} />
      </svg>
    </div>
  );
}

function YAxis({
  y,
  values,
  format,
}: {
  y: (v: number) => number;
  values: number[];
  format: (v: number) => string;
}) {
  return (
    <g>
      {values.map((v) => (
        <g key={v}>
          <line className="c-grid" x1={PAD.left} x2={W - PAD.right} y1={y(v)} y2={y(v)} />
          <text className="c-tick" x={PAD.left - 8} y={y(v) + 3.5} textAnchor="end">
            {format(v)}
          </text>
        </g>
      ))}
    </g>
  );
}

function TimeTicks({
  x,
  from,
  to,
  y,
}: {
  x: (t: number) => number;
  from: number;
  to: number;
  y: number;
}) {
  const n = 5;
  const stamps = Array.from({ length: n }, (_, i) => from + ((to - from) * i) / (n - 1));
  return (
    <g>
      {stamps.map((t, i) => (
        <text
          key={t}
          className="c-tick"
          x={x(t)}
          y={y}
          textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"}
        >
          {new Date(t * 1000).toISOString().slice(0, 10)}
        </text>
      ))}
    </g>
  );
}

/** The combined equity in white over each member's in grey, all from 1.0x, by session. */
export function PortfolioChart({
  dates,
  combined,
  members,
}: {
  dates: string[];
  combined: number[];
  members: { name: string; equity: number[] }[];
}) {
  const H = 300;
  const all = [1, ...combined, ...members.flatMap((m) => m.equity)];
  const levels = extent(all);
  if (!levels || combined.length < 2) {
    return <p className="empty">The members share fewer than two sessions.</p>;
  }
  const x = linear(0, combined.length - 1, PAD.left, W - PAD.right);
  const y = linear(levels[0], levels[1], H - PAD.bottom, PAD.top);
  const line = (values: number[]) => linePath(values.map((v, i) => [x(i), y(v)]));
  const last = combined[combined.length - 1] ?? 1;
  const description =
    `Combined equity at the stated weights over ${count(dates.length)} overlapping sessions, ` +
    `from 1.0x to ${stat(last)}x, drawn over each of ${count(members.length)} strategies.`;
  const labelAt = [0, Math.floor((dates.length - 1) / 2), dates.length - 1];
  const levelTicks = ticks(levels[0], levels[1], 4);
  const digits = tickDigits(levelTicks);
  return (
    <div className="chart-wrap" tabIndex={0} role="region" aria-label="Chart, scrolls sideways">
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={description}>
        <YAxis y={y} values={levelTicks} format={(v) => `${stat(v, digits)}x`} />
        {[...new Set(labelAt)].map((i, k, shown) => (
          <text
            key={i}
            className="c-tick"
            x={x(i)}
            y={H - 8}
            textAnchor={k === 0 ? "start" : k === shown.length - 1 ? "end" : "middle"}
          >
            {dates[i]}
          </text>
        ))}
        {members.map((m) => (
          <path key={m.name} className="c-line-muted" d={line(m.equity)} />
        ))}
        <path className="c-line-combined" d={line(combined)} />
      </svg>
    </div>
  );
}

export interface RangePoint {
  cumulative: number;
  low: number;
  median: number;
  high: number;
}

/** Paper P&L since the first session against the expected range: the band between the
 * configured percentiles, the median dashed, paper in aqua, all from 0 at day 0. */
export function RangeChart({
  points,
  percentiles,
}: {
  points: RangePoint[];
  percentiles: number[];
}) {
  const H = 280;
  const all: RangePoint[] = [{ cumulative: 0, low: 0, median: 0, high: 0 }, ...points];
  const levels = extent(all.flatMap((p) => [p.cumulative, p.low, p.high]));
  if (!levels || points.length === 0) {
    return <p className="empty">No paper session has been measured yet.</p>;
  }
  const n = all.length - 1;
  const x = linear(0, Math.max(n, 1), PAD.left, W - PAD.right);
  const y = linear(Math.min(levels[0], 0), Math.max(levels[1], 0), H - PAD.bottom, PAD.top);
  const band =
    linePath(all.map((p, i) => [x(i), y(p.high)])) +
    all
      .map((p, i) => [x(i), y(p.low)] as const)
      .reverse()
      .map(([a, b]) => `L${a.toFixed(1)},${b.toFixed(1)}`)
      .join("") +
    "Z";
  const last = all[n] ?? all[0];
  const [lo, hi] = percentiles;
  const money = (v: number) => `${v < 0 ? "-" : ""}$${count(Math.abs(Math.round(v)))}`;
  const description =
    `Paper P&L over ${count(n)} sessions, ${money(last?.cumulative ?? 0)} at the latest, ` +
    `against the expected range from the ${lo}th to the ${hi}th percentile, ` +
    `${money(last?.low ?? 0)} to ${money(last?.high ?? 0)} at the latest session.`;
  const dayTicks = [...new Set([0, Math.round(n / 2), n])];
  return (
    <div className="chart-wrap" tabIndex={0} role="region" aria-label="Chart, scrolls sideways">
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={description}>
        <YAxis
          y={y}
          values={ticks(Math.min(levels[0], 0), Math.max(levels[1], 0), 4)}
          format={money}
        />
        {dayTicks.map((d, k) => (
          <text
            key={d}
            className="c-tick"
            x={x(d)}
            y={H - 8}
            textAnchor={k === 0 ? "start" : k === dayTicks.length - 1 ? "end" : "middle"}
          >
            session {d}
          </text>
        ))}
        <path className="c-band" d={band} />
        <path className="c-bar-line" d={linePath(all.map((p, i) => [x(i), y(p.median)]))} />
        <path className="c-line-paper" d={linePath(all.map((p, i) => [x(i), y(p.cumulative)]))} />
      </svg>
    </div>
  );
}
