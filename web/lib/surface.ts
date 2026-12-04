// Lays a sweep's cells out as the heatmap's rows and columns. The API sends axes with
// their names sorted and values in grid order, and cells in grid order with the last axis
// fastest (decision 0039). Pure, so it is tested without a server.
import type { components } from "./api-schema";

type Cell = components["schemas"]["SweepCellView"];

export interface Grid {
  rowAxis: string | null; // null: a one-parameter sweep, drawn as one row
  colAxis: string;
  rows: string[];
  cols: string[];
  at: (row: number, col: number) => Cell | undefined;
}

/** The grid for one or two swept parameters; undefined for more (shown as a table only). */
export function grid(axes: Record<string, string[]>, cells: Cell[]): Grid | undefined {
  const names = Object.keys(axes);
  const byIndex = new Map(cells.map((c) => [c.index.join(","), c]));
  if (names.length === 1) {
    const [colAxis] = names as [string];
    return {
      rowAxis: null,
      colAxis,
      rows: [""],
      cols: axes[colAxis] ?? [],
      at: (_row, col) => byIndex.get(String(col)),
    };
  }
  if (names.length === 2) {
    const [rowAxis, colAxis] = names as [string, string];
    return {
      rowAxis,
      colAxis,
      rows: axes[rowAxis] ?? [],
      cols: axes[colAxis] ?? [],
      at: (row, col) => byIndex.get(`${row},${col}`),
    };
  }
  return undefined;
}

/** Shade 0 (loses money or zero: outlined) to 4 (the highest positive Sharpe). */
export function shade(sharpe: number | null, highest: number): "none" | `h${0 | 1 | 2 | 3 | 4}` {
  if (sharpe === null || !Number.isFinite(sharpe)) return "none";
  if (sharpe <= 0 || highest <= 0) return "h0";
  const level = Math.min(4, Math.max(1, Math.ceil((4 * sharpe) / highest)));
  return `h${level as 1 | 2 | 3 | 4}`;
}
