// Every number on screen is formatted here (docs/05, "Front-end rules"). Values from the
// API arrive as numbers (statistics) or decimal strings (money, prices, points); decimal
// strings are formatted without passing through floating point.

const DASH = "-";

/** A Sharpe ratio or similar statistic: two decimals, ASCII minus. */
export function stat(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  const fixed = value.toFixed(digits);
  return fixed === `-${(0).toFixed(digits)}` ? (0).toFixed(digits) : fixed;
}

/** A count with thousands separators. */
export function count(value: number): string {
  return groupDigits(String(Math.trunc(value)));
}

/** A decimal string with thousands separators, keeping its own digits. */
export function decimal(value: string, options: { signed?: boolean } = {}): string {
  const parsed = parseDecimal(value);
  const sign = parsed.negative ? "-" : options.signed && !parsed.zero ? "+" : "";
  const fraction = parsed.fraction ? `.${parsed.fraction}` : "";
  return `${sign}${groupDigits(parsed.integer)}${fraction}`;
}

/** Money in whole dollars, signed: "+$1,234", "-$306", "$0". Rounds half away from zero. */
export function dollars(value: string): string {
  const parsed = parseDecimal(value);
  const whole = roundHalfUp(parsed.integer, parsed.fraction);
  if (whole === "0") return "$0";
  return `${parsed.negative ? "-" : "+"}$${groupDigits(whole)}`;
}

/** A fraction as a percentage with one decimal: "-0.098" -> "-9.8%". */
export function percent(value: string | number, digits = 1): string {
  const n = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(n)) return DASH;
  return `${stat(n * 100, digits)}%`;
}

/** A ledger hash shortened the way the designs show it: "a41c77e0..9b3d". */
export function shortHash(hash: string | null | undefined): string {
  if (!hash) return DASH;
  return hash.length <= 14 ? hash : `${hash.slice(0, 8)}..${hash.slice(-4)}`;
}

/** A UTC timestamp, labelled as UTC: "2026-12-04 19:36 UTC". */
export function utc(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) throw new Error(`not a timestamp: ${iso}`);
  const pad = (n: number) => String(n).padStart(2, "0");
  return (
    `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ` +
    `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())} UTC`
  );
}

/** A UTC date only: "2026-12-04". */
export function utcDate(iso: string): string {
  return utc(iso).slice(0, 10);
}

/** A gate id as the badges show it: "06" -> "GATE 06". */
export function gateLabel(gate: string): string {
  return `GATE ${gate}`;
}

interface Parsed {
  negative: boolean;
  integer: string;
  fraction: string;
  zero: boolean;
}

function parseDecimal(value: string): Parsed {
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(value.trim());
  if (!match) throw new Error(`not a decimal: ${value}`);
  const integer = (match[2] ?? "0").replace(/^0+(?=\d)/, "");
  const fraction = match[3] ?? "";
  const zero = /^0*$/.test(integer + fraction);
  return { negative: match[1] === "-" && !zero, integer, fraction, zero };
}

function roundHalfUp(integer: string, fraction: string): string {
  if (!fraction || Number(fraction[0]) < 5) return integer;
  return addOne(integer);
}

function addOne(digits: string): string {
  const out = digits.split("");
  for (let i = out.length - 1; i >= 0; i--) {
    if (out[i] !== "9") {
      out[i] = String(Number(out[i]) + 1);
      return out.join("");
    }
    out[i] = "0";
  }
  return `1${out.join("")}`;
}

function groupDigits(digits: string): string {
  const negative = digits.startsWith("-");
  const body = negative ? digits.slice(1) : digits;
  return `${negative ? "-" : ""}${body.replace(/\B(?=(\d{3})+(?!\d))/g, ",")}`;
}

/** A gate's recorded value, short: integers as they are, others to four decimals (one
 * from 100 up). */
export function gateValue(value: string): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return Number.isInteger(n) ? String(n) : stat(n, Math.abs(n) >= 100 ? 1 : 4);
}
