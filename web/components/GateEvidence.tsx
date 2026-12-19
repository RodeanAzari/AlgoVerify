// Each gate that ran, explained: what it tests and what it found, in plain words, with a
// small chart of the numbers it recorded (decision 0067). Hand-built SVG (docs/05):
// positive bars filled, negative outlined, the pass mark dashed, series colour by kind
// of test. Every chart has role="img" and a description that states its numbers.
import { Panel } from "@/components/ui";
import type { GateRow } from "@/lib/api";
import { type BarsSpec, evidence, fmt, type RangeSpec } from "@/lib/gate-evidence";
import { GATES } from "@/lib/gates";
import { extent, linear, ticks } from "@/lib/scale";

const W = 560;
const LABEL = 132; // room for bar labels on the left
const RIGHT = 70; // room for the value written past the bar's end
const ROW = 28;
const TOP = 22; // room for the mark's label
const AXIS = 24;

export function GateEvidence({
  gates,
  sharpe,
  failed,
}: {
  gates: GateRow[];
  sharpe: number | null;
  failed: string | null;
}) {
  if (gates.length === 0) return null;
  const names = new Map<string, string>(GATES);
  return (
    <section className="evidence" aria-labelledby="evidence-head">
      <h2 id="evidence-head" className="section-head">
        Gate evidence
      </h2>
      <p className="section-lede">
        What each gate that ran tested and found, from what it recorded. The verdict is the first
        failure{failed ? `, gate ${failed}` : ""}.
      </p>
      <div className="evidence-grid">
        {gates.map((g) => {
          const e = evidence(g, sharpe);
          return (
            <Panel
              key={g.gate}
              id={`gate-${g.gate}`}
              title={`Gate ${g.gate}: ${names.get(g.gate) ?? "unknown gate"}`}
              meta={
                <>
                  {g.gate === failed ? "verdict / " : ""}
                  {g.after_rejection ? "after rejection / " : ""}
                  {g.result}
                </>
              }
            >
              <div className="panel-body">
                {e.words.map((w) => (
                  <p key={w}>{w}</p>
                ))}
              </div>
              {e.chart?.kind === "bars" ? <BarsChart spec={e.chart} /> : null}
              {e.chart?.kind === "range" ? <RangeChart spec={e.chart} /> : null}
              {e.facts.length ? (
                <dl className="facts">
                  {e.facts.map(([k, v]) => (
                    <div key={k} className="fact">
                      <dt>{k}</dt>
                      <dd>{v}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}
            </Panel>
          );
        })}
      </div>
    </section>
  );
}

function BarsChart({ spec }: { spec: BarsSpec }) {
  const values = [0, ...spec.bars.map((b) => b.value), ...(spec.mark ? [spec.mark.value] : [])];
  const [lo, hi] = extent(values) ?? [0, 1];
  const pad = (hi - lo || Math.abs(hi) || 1) * 0.08;
  const d0 = lo < 0 ? lo - pad : 0;
  const d1 = hi > 0 ? hi + pad : 0;
  const x = linear(d0, d1 === d0 ? d0 + 1 : d1, LABEL, W - RIGHT);
  const H = TOP + spec.bars.length * ROW + AXIS;
  const bottom = H - AXIS;
  const description =
    `${spec.title}: ` +
    spec.bars.map((b) => `${b.label} ${fmt(b.value, spec.unit)}`).join(", ") +
    (spec.mark ? `; ${spec.mark.label}` : "") +
    ".";
  return (
    <div className="chart-wrap" tabIndex={0} role="region" aria-label="Chart, scrolls sideways">
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={description}>
        {ticks(d0, d1, 4).map((t) => (
          <g key={t}>
            <line className="c-grid" x1={x(t)} x2={x(t)} y1={TOP - 4} y2={bottom} />
            <text className="c-tick" x={x(t)} y={H - 8} textAnchor="middle">
              {fmt(t, spec.unit)}
            </text>
          </g>
        ))}
        {spec.bars.map((b, i) => {
          const y = TOP + i * ROW + 5;
          const left = Math.min(x(0), x(b.value));
          const width = Math.max(Math.abs(x(b.value) - x(0)), 1);
          const after = b.value >= 0 ? x(b.value) + 6 : x(0) + 6;
          return (
            <g key={b.label}>
              <text className="c-label" x={LABEL - 10} y={y + 12} textAnchor="end">
                {b.label}
              </text>
              <rect
                className={`c-hbar s-${b.series}${b.value < 0 ? " neg" : ""}`}
                x={left}
                y={y}
                width={width}
                height={ROW - 10}
              />
              <text className="c-value" x={after} y={y + 12}>
                {fmt(b.value, spec.unit)}
              </text>
            </g>
          );
        })}
        <line className="c-zero" x1={x(0)} x2={x(0)} y1={TOP - 4} y2={bottom} />
        {spec.mark ? (
          <g>
            <line
              className="c-bar-line"
              x1={x(spec.mark.value)}
              x2={x(spec.mark.value)}
              y1={TOP - 4}
              y2={bottom}
            />
            <text className="c-tick" x={x(spec.mark.value)} y={TOP - 8} textAnchor="middle">
              {spec.mark.label}
            </text>
          </g>
        ) : null}
      </svg>
    </div>
  );
}

function RangeChart({ spec }: { spec: RangeSpec }) {
  const values = [0, spec.low, spec.high, ...(spec.point ? [spec.point.value] : [])];
  const [lo, hi] = extent(values) ?? [0, 1];
  const pad = (hi - lo || 1) * 0.08;
  const x = linear(lo - pad, hi + pad, 24, W - 24);
  const H = 96;
  const mid = 46;
  const description =
    `${spec.title}: ${fmt(spec.low, spec.unit)} at the ${spec.ends[0]} to ` +
    `${fmt(spec.high, spec.unit)} at the ${spec.ends[1]}, median ${fmt(spec.mid, spec.unit)}` +
    (spec.point ? `; ${spec.point.label} ${fmt(spec.point.value, spec.unit)}` : "") +
    ".";
  return (
    <div className="chart-wrap" tabIndex={0} role="region" aria-label="Chart, scrolls sideways">
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={description}>
        <line className="c-zero" x1={x(0)} x2={x(0)} y1={mid - 22} y2={mid + 22} />
        <rect
          className="c-range"
          x={x(spec.low)}
          y={mid - 10}
          width={Math.max(x(spec.high) - x(spec.low), 1)}
          height={20}
        />
        <line
          className="c-range-mid"
          x1={x(spec.mid)}
          x2={x(spec.mid)}
          y1={mid - 10}
          y2={mid + 10}
        />
        {(
          [
            [spec.low, spec.ends[0]],
            [spec.mid, "median"],
            [spec.high, spec.ends[1]],
          ] as const
        ).map(([v, label], i) => (
          <text
            key={label}
            className="c-tick"
            x={x(v)}
            y={i === 1 ? mid - 16 : H - 10}
            textAnchor={i === 0 ? "start" : i === 2 ? "end" : "middle"}
          >
            {`${fmt(v, spec.unit)} ${label}`}
          </text>
        ))}
        {spec.point ? (
          <g>
            <circle className="c-range-point" cx={x(spec.point.value)} cy={mid} r={5} />
            <text className="c-value" x={x(spec.point.value)} y={mid + 26} textAnchor="middle">
              {`${spec.point.label} ${fmt(spec.point.value, spec.unit)}`}
            </text>
          </g>
        ) : null}
      </svg>
    </div>
  );
}
