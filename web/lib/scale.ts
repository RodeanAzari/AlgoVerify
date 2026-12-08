// Small helpers for the hand-built SVG charts (docs/05: charts are hand-built SVG).

export interface Scale {
  (value: number): number;
  domain: [number, number];
}

/** Maps [d0, d1] onto [r0, r1]. A flat domain maps to the middle of the range. */
export function linear(d0: number, d1: number, r0: number, r1: number): Scale {
  const span = d1 - d0;
  const f = ((value: number) =>
    span === 0 ? (r0 + r1) / 2 : r0 + ((value - d0) / span) * (r1 - r0)) as Scale;
  f.domain = [d0, d1];
  return f;
}

/** About `count` round tick values covering [min, max]: steps of 1, 2 or 5 times 10^k. */
export function ticks(min: number, max: number, count = 4): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  if (min === max) return [min];
  const raw = (max - min) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw) ?? 10 * power;
  // Whole multiples of the step, with a tolerance so float noise (-0.3 / 0.1 is
  // -2.9999999999999996) does not drop an end tick.
  const first = Math.ceil(min / step - 1e-9);
  const last = Math.floor(max / step + 1e-9);
  const out: number[] = [];
  for (let i = first; i <= last; i++) out.push(Number((i * step).toFixed(12)));
  return out;
}

/** The smallest and largest of the values, or undefined when there are none. */
export function extent(values: number[]): [number, number] | undefined {
  if (values.length === 0) return undefined;
  return [Math.min(...values), Math.max(...values)];
}

/** An SVG path through the points. */
export function linePath(points: [number, number][]): string {
  return points
    .map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`)
    .join("");
}

/** Decimals needed so that neighbouring ticks print differently: at least 2. */
export function tickDigits(values: number[]): number {
  const steps = values
    .slice(1)
    .map((v, i) => Math.abs(v - (values[i] ?? v)))
    .filter((d) => d > 0);
  if (steps.length === 0) return 2;
  const step = Math.min(...steps);
  return Math.max(2, Math.ceil(-Math.log10(step) - 1e-9));
}
