// Why it matters: a heatmap with its rows and columns swapped, or cells off by one, puts
// every Sharpe at the wrong setting, and the owner would pick from a false surface.
import { describe, expect, it } from "vitest";

import { grid, shade } from "./surface";

const cell = (index: number[], sharpe: number | null) => ({
  index,
  run_id: `r${index.join("")}`,
  trial_number: 1,
  values: {},
  status: "completed",
  sharpe,
  neighbour_mean: null,
  worst_neighbour: null,
  net_pnl: null,
});

describe("grid", () => {
  it("puts the first axis on rows and the second on columns, last axis fastest", () => {
    const axes = { range_minutes: ["15", "30", "45"], stop_ticks: ["8", "12"] };
    const cells = [
      cell([0, 0], 1),
      cell([0, 1], 2),
      cell([1, 0], 3),
      cell([1, 1], 4),
      cell([2, 0], 5),
      cell([2, 1], 6),
    ];
    const g = grid(axes, cells);
    expect(g?.rowAxis).toBe("range_minutes");
    expect(g?.colAxis).toBe("stop_ticks");
    expect(g?.rows).toEqual(["15", "30", "45"]);
    expect(g?.cols).toEqual(["8", "12"]);
    expect(g?.at(2, 0)?.sharpe).toBe(5);
    expect(g?.at(0, 1)?.sharpe).toBe(2);
    expect(g?.at(3, 0)).toBeUndefined();
  });
  it("draws one parameter as a single row", () => {
    const g = grid({ range_minutes: ["10", "23", "35"] }, [
      cell([0], 1),
      cell([1], 2),
      cell([2], 3),
    ]);
    expect(g?.rowAxis).toBeNull();
    expect(g?.rows).toHaveLength(1);
    expect(g?.at(0, 2)?.sharpe).toBe(3);
  });
  it("leaves three or more parameters to the table", () => {
    expect(grid({ a: ["1"], b: ["1"], c: ["1"] }, [])).toBeUndefined();
  });
});

describe("shade", () => {
  it("outlines losing cells and scales the rest to the highest", () => {
    expect(shade(-0.1, 2)).toBe("h0");
    expect(shade(0, 2)).toBe("h0");
    expect(shade(0.01, 2)).toBe("h1");
    expect(shade(1, 2)).toBe("h2");
    expect(shade(2, 2)).toBe("h4");
    expect(shade(null, 2)).toBe("none");
    expect(shade(1, 0)).toBe("h0");
  });
});
