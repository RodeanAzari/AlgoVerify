"use client";
// The trial chart (decision 0066): the contract the run held, with every trade on it, and
// the run's equity in a pane below on the same time axis. Zooming fetches finer bars from
// the page's own server (app/data/runs/[run]/bars). Entries are arrows; exits are circles
// for a gain and squares for a loss, so the two differ by shape as well as colour.
import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  LineSeries,
  type SeriesMarker,
  TickMarkType,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  around,
  barOf,
  type ChartTrade,
  nyText,
  type Order,
  ordered,
  SESSION,
  summary,
} from "@/lib/trades";

type Bars = {
  resolution: number;
  bars: { time: number; open: number; high: number; low: number; close: number }[];
  rolls: { time: number; month: number }[];
  first: number;
  last: number;
};
type Loaded = { from: number; to: number; resolution: number; times: number[] };

const SHOWN = 50;
const COARSE = 60; // at hourly bars or coarser, only exits are marked, without text
const money = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

function signed(v: number | null, inDollars: boolean): string {
  if (v === null) return "-";
  const sign = v > 0 ? "+" : v < 0 ? "-" : "";
  return inDollars
    ? `${sign}$${money.format(Math.abs(v))}`
    : `${sign}${Math.abs(v).toFixed(2)} pts`;
}

function resolutionText(r: number): string {
  if (r === SESSION) return "one bar a session";
  return r >= 60 ? `${r / 60}-hour bars` : `${r}-minute bars`;
}

const nyParts = (seconds: number, options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat("en-GB", { timeZone: "America/New_York", ...options }).format(
    new Date(seconds * 1000),
  );

export function TradeChart({
  runId,
  trades,
  equity,
}: {
  runId: string;
  trades: ChartTrade[];
  equity: [number, number][];
}) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const marks = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const loaded = useRef<Loaded | null>(null);
  const bounds = useRef<{ first: number; last: number } | null>(null);
  const quiet = useRef(false); // our own range changes do not fetch again
  const want = useRef<{ from: number; to: number } | null>(null); // a trade asked for
  const [state, setState] = useState<
    { kind: "loading" } | { kind: "error"; reason: string } | { kind: "ready"; resolution: number }
  >({ kind: "loading" });
  const [order, setOrder] = useState<Order>("time");
  const [all, setAll] = useState(false);
  const [chosen, setChosen] = useState<number | null>(null);
  const stats = useMemo(() => summary(trades), [trades]);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const css = getComputedStyle(document.documentElement);
    const v = (name: string) => css.getPropertyValue(name).trim();
    const c = createChart(el, {
      autoSize: true,
      layout: {
        background: { color: v("--panel") },
        textColor: v("--text-2"),
        fontFamily: v("--font-mono"),
        fontSize: 11,
        panes: { separatorColor: v("--line"), enableResize: true },
        attributionLogo: true,
      },
      grid: { vertLines: { color: v("--line-row") }, horzLines: { color: v("--line-row") } },
      rightPriceScale: { borderColor: v("--line") },
      timeScale: {
        borderColor: v("--line"),
        timeVisible: true,
        secondsVisible: false,
        tickMarkFormatter: (t: Time, type: TickMarkType) => {
          const s = Number(t);
          if (type === TickMarkType.Year) return nyParts(s, { year: "numeric" });
          if (type === TickMarkType.Month) return nyParts(s, { month: "short", year: "2-digit" });
          if (type === TickMarkType.DayOfMonth)
            return nyParts(s, { day: "2-digit", month: "short" });
          return nyParts(s, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
        },
      },
      localization: { timeFormatter: (t: Time) => `${nyText(Number(t))} NY` },
    });
    const series = c.addSeries(CandlestickSeries, {
      upColor: v("--panel"),
      downColor: v("--chart-muted"),
      borderUpColor: v("--text-3"),
      borderDownColor: v("--text-3"),
      wickUpColor: v("--text-3"),
      wickDownColor: v("--text-3"),
      priceLineVisible: false,
    });
    const line = c.addSeries(
      LineSeries,
      {
        color: v("--blue"),
        lineWidth: 1,
        priceLineVisible: false,
        priceFormat: { type: "price", precision: 0, minMove: 1 },
      },
      1,
    );
    c.panes()[1]?.setHeight(110);
    const points = new Map<number, number>();
    for (const [t, value] of equity) points.set(t, value); // the last sample at a time wins
    line.setData(
      [...points]
        .sort((a, b) => a[0] - b[0])
        .map(([t, value]) => ({ time: t as UTCTimestamp, value })),
    );
    chart.current = c;
    candles.current = series;
    marks.current = createSeriesMarkers(series, []);

    const markersFor = (b: Bars): SeriesMarker<Time>[] => {
      const times = b.bars.map((x) => x.time);
      const coarse = b.resolution === SESSION || b.resolution >= COARSE;
      const out: SeriesMarker<Time>[] = [];
      for (const t of trades) {
        const entryBar = barOf(t.entry, times, b.resolution);
        if (entryBar !== null && !coarse) {
          out.push({
            time: entryBar as UTCTimestamp,
            position: t.side === "long" ? "belowBar" : "aboveBar",
            shape: t.side === "long" ? "arrowUp" : "arrowDown",
            color: v("--blue"),
            text: `#${t.n}`,
          });
        }
        const value = t.net ?? t.points;
        const exitBar = t.exit === null ? null : barOf(t.exit, times, b.resolution);
        if (exitBar !== null && value !== null) {
          const gain = value >= 0;
          out.push({
            time: exitBar as UTCTimestamp,
            position: t.side === "long" ? "aboveBar" : "belowBar",
            shape: gain ? "circle" : "square",
            color: gain ? v("--blue") : v("--fail"),
            text: coarse ? undefined : signed(value, t.net !== null),
            size: coarse ? 0.6 : 1,
          });
        }
      }
      if (!coarse) {
        for (const r of b.rolls) {
          const at = barOf(r.time, times, b.resolution);
          if (at !== null)
            out.push({
              time: at as UTCTimestamp,
              position: "aboveBar",
              shape: "square",
              color: v("--chart-muted"),
              text: `roll to ${r.month}`,
              size: 0.5,
            });
        }
      }
      return out.sort((a, b2) => Number(a.time) - Number(b2.time));
    };

    let cancelled = false;
    const load = async (frm?: number, to?: number): Promise<Bars | string> => {
      const q = new URLSearchParams();
      if (frm !== undefined) q.set("frm", String(Math.max(0, Math.floor(frm))));
      if (to !== undefined) q.set("to", String(Math.ceil(to)));
      const r = await fetch(`/data/runs/${encodeURIComponent(runId)}/bars?${q}`, {
        cache: "no-store",
      });
      const body = (await r.json()) as Bars | { detail?: unknown };
      if (!r.ok || !("bars" in body)) {
        return "detail" in body && typeof body.detail === "string"
          ? body.detail
          : `the price data could not be read (${r.status})`;
      }
      return body;
    };
    const apply = (b: Bars, keep?: { from: number; to: number }) => {
      series.setData(b.bars.map((x) => ({ ...x, time: x.time as UTCTimestamp })));
      marks.current?.setMarkers(markersFor(b));
      const times = b.bars.map((x) => x.time);
      loaded.current = {
        from: times[0] ?? b.first,
        to: (times.at(-1) ?? b.last) + 60,
        resolution: b.resolution,
        times,
      };
      bounds.current = { first: b.first, last: b.last };
      if (keep) {
        quiet.current = true;
        c.timeScale().setVisibleRange({
          from: keep.from as UTCTimestamp,
          to: keep.to as UTCTimestamp,
        });
        window.setTimeout(() => (quiet.current = false), 50);
      }
      setState({ kind: "ready", resolution: b.resolution });
    };

    let timer = 0;
    let busy = false;
    const onRange = (range: { from: Time; to: Time } | null) => {
      if (!range || quiet.current) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(async () => {
        const have = loaded.current;
        const edge = bounds.current;
        if (!have || !edge || busy) return;
        // A trade's window, if one was asked for: the chart snaps to the bars it has, which
        // at daily bars would lose the hours around the trade.
        const goal = want.current ?? { from: Number(range.from), to: Number(range.to) };
        const from = Math.max(goal.from, edge.first);
        const to = Math.min(goal.to, edge.last + 60);
        const span = Math.max(to - from, 60);
        const outside = from < have.from || to > have.to;
        const finer = have.resolution !== 1 && span < (have.to - have.from) / 4;
        if (!outside && !finer) {
          want.current = null;
          return;
        }
        busy = true;
        const got = await load(from - span / 2, to + span / 2);
        busy = false;
        if (cancelled) return;
        if (typeof got === "string") setState({ kind: "error", reason: got });
        else apply(got, goal);
        want.current = null;
      }, 250);
    };
    c.timeScale().subscribeVisibleTimeRangeChange(onRange);

    void load().then((got) => {
      if (cancelled) return;
      if (typeof got === "string") setState({ kind: "error", reason: got });
      else {
        apply(got);
        c.timeScale().fitContent();
      }
    });
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      c.timeScale().unsubscribeVisibleTimeRangeChange(onRange);
      c.remove();
      chart.current = null;
    };
  }, [runId, trades, equity]);

  const zoomTo = (t: ChartTrade) => {
    setChosen(t.n);
    const { from, to } = around(t);
    want.current = { from, to };
    chart.current
      ?.timeScale()
      .setVisibleRange({ from: from as UTCTimestamp, to: to as UTCTimestamp });
    box.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };
  const zoomOut = () => chart.current?.timeScale().fitContent();

  const list = ordered(trades, order);
  const shown = all ? list : list.slice(0, SHOWN);

  return (
    <div className="tc">
      <div className="tc-tools">
        <p className="tc-summary">
          {stats.closed} closed trades: {stats.winners} gained, {stats.losers} lost.
          {stats.best ? (
            <>
              {" "}
              Best{" "}
              <button
                type="button"
                className="link-button"
                onClick={() => stats.best && zoomTo(stats.best)}
              >
                #{stats.best.n}{" "}
                {signed(stats.inDollars ? stats.best.net : stats.best.points, stats.inDollars)}
              </button>
              , worst{" "}
              <button
                type="button"
                className="link-button"
                onClick={() => stats.worst && zoomTo(stats.worst)}
              >
                #{stats.worst?.n}{" "}
                {signed(
                  stats.worst ? (stats.inDollars ? stats.worst.net : stats.worst.points) : null,
                  stats.inDollars,
                )}
              </button>
              .
            </>
          ) : null}
        </p>
        <div className="tc-buttons">
          <span className="meta" aria-live="polite">
            {state.kind === "loading"
              ? "loading prices"
              : state.kind === "ready"
                ? resolutionText(state.resolution)
                : ""}
          </span>
          <button type="button" className="button" onClick={zoomOut}>
            Whole run
          </button>
        </div>
      </div>
      {state.kind === "error" ? (
        <p className="tc-error">Prices can&apos;t be shown: {state.reason}.</p>
      ) : null}
      <div
        ref={box}
        className="tc-chart"
        role="group"
        aria-label="Price of the contract held, with each trade marked, and the run's equity below. Scroll or pinch to zoom; drag to move."
      />
      <p className="tc-key">
        <span className="k-entry">▲▼ entry, long or short</span>
        <span className="k-gain">● exit with a gain</span>
        <span className="k-loss">■ exit with a loss</span>
        <span className="k-roll">■ roll to the next contract</span>
        <span>Below: equity, net of costs. Times are New York.</span>
      </p>
      <div className="tc-order" role="group" aria-label="Order the trades">
        {(["time", "best", "worst"] as const).map((o) => (
          <button
            key={o}
            type="button"
            className="button"
            aria-pressed={order === o}
            onClick={() => setOrder(o)}
          >
            {o === "time" ? "In order" : o === "best" ? "Best first" : "Worst first"}
          </button>
        ))}
      </div>
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Trades, scrolls sideways">
        <table className="data">
          <caption className="visually-hidden">
            Every trade; choose one to see it on the chart
          </caption>
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Side</th>
              <th scope="col">Entry, New York</th>
              <th scope="col">Exit</th>
              <th scope="col" className="num">
                Points
              </th>
              <th scope="col" className="num">
                {stats.inDollars ? "Net" : ""}
              </th>
            </tr>
          </thead>
          <tbody>
            {shown.map((t) => {
              const value = t.net ?? t.points;
              return (
                <tr key={t.n} className={chosen === t.n ? "chosen" : undefined}>
                  <td className="mono">
                    <button type="button" className="link-button" onClick={() => zoomTo(t)}>
                      #{t.n}
                    </button>
                  </td>
                  <td>{t.side}</td>
                  <td className="nowrap">{nyText(t.entry)}</td>
                  <td className="nowrap">{t.exit === null ? "open at the end" : nyText(t.exit)}</td>
                  <td className="num">{t.points === null ? "-" : t.points.toFixed(2)}</td>
                  <td
                    className={`num ${value !== null && value < 0 ? "t-loss" : value !== null && value > 0 ? "t-gain" : ""}`}
                  >
                    {stats.inDollars ? signed(t.net, true) : ""}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {list.length > SHOWN ? (
        <button type="button" className="button tc-more" onClick={() => setAll(!all)}>
          {all ? `Show the first ${SHOWN}` : `Show all ${list.length} trades`}
        </button>
      ) : null}
    </div>
  );
}
