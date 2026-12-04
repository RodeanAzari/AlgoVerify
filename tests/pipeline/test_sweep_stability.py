"""The optimiser's suggestion rule (docs/12, "Counted optimiser"; decision 0037).

Why it matters: the optimiser must never hand the owner its luckiest cell. It suggests
the centre of a stable region, judged by each cell's average with its neighbours, never
the best single cell (owner, 3 Dec: not even on a smooth hill), and never a cell beside
one that failed or never traded. Every expected value below is worked by hand.
"""

import pytest

from pipeline.sweep import stability


def test_an_isolated_peak_loses_to_a_plateau() -> None:
    # 5 x 5. A plateau of 1.0 over rows 1-3, columns 0-2; a peak of 3.0 at (0, 4) whose
    # neighbours lose 1.0; zero elsewhere.
    grid = [[0.0] * 5 for _ in range(5)]
    for r in (1, 2, 3):
        for c in (0, 1, 2):
            grid[r][c] = 1.0
    grid[0][4] = 3.0
    grid[0][3] = grid[1][3] = grid[1][4] = -1.0
    st = stability((5, 5), [v for row in grid for v in row])

    assert st.best == (4,)
    assert st.suggested == 2 * 5 + 1  # (2, 1): all nine cells are 1.0
    assert st.neighbour_mean[11] == pytest.approx(1.0)
    assert st.neighbour_mean[1 * 5 + 1] == pytest.approx(6 / 9)  # row 0 is zero
    assert st.neighbour_mean[4] == pytest.approx(0.0)  # (3 - 1 - 1 - 1) / 4
    assert st.worst_neighbour[4] == -1.0
    assert st.worst_neighbour[11] == 1.0


def test_the_best_cell_is_never_suggested_even_on_a_smooth_hill() -> None:
    # Means: 0.3, 0.5, 0.6667, 0.5667, 0.4. The best cell (2) has the best mean too.
    st = stability((5,), [0.1, 0.5, 0.9, 0.6, 0.2])
    assert st.best == (2,)
    assert st.neighbour_mean == pytest.approx([0.3, 0.5, 2.0 / 3, 1.7 / 3, 0.4])
    assert st.suggested == 3


def test_every_cell_tied_for_best_is_excluded_and_ties_go_to_grid_order() -> None:
    # Best 0.5 at 0, 2 and 4; cells 1 and 3 both have mean 0.4; the first wins.
    st = stability((5,), [0.5, 0.2, 0.5, 0.2, 0.5])
    assert st.best == (0, 2, 4)
    assert st.suggested == 1


def test_a_cell_beside_a_failed_or_flat_cell_has_no_mean_and_is_not_suggested() -> None:
    # Cell 2 has no Sharpe, so cells 1, 2 and 3 have no mean. Interior candidates 4, 5:
    # (0.8 + 0.7 + 0.75) / 3 = 0.75 and (0.7 + 0.75 + 0.1) / 3 = 0.5167.
    st = stability((7,), [0.2, 0.9, None, 0.8, 0.7, 0.75, 0.1])
    assert st.neighbour_mean[1:4] == [None, None, None]
    assert st.neighbour_mean[4] == pytest.approx(0.75)
    assert st.suggested == 4
    assert st.worst_neighbour[3] == 0.7  # the missing cell is left out of the worst


def test_interior_cells_are_preferred_to_edge_cells() -> None:
    # Edge cell 0 has the highest mean, 0.65; the interior's best is cell 1, 0.4333.
    st = stability((5,), [0.7, 0.6, 0.0, 0.0, 1.0])
    assert st.neighbour_mean[0] == pytest.approx(0.65)
    assert st.suggested == 1


def test_an_axis_of_two_values_has_no_interior() -> None:
    # 2 x 3: the first axis has no interior, the second's interior is column 1.
    # Values by row: [0.1, 0.4, 0.3], [0.2, 0.9, 0.5]. Best is (1, 1) = 4. Means of the
    # column-1 cells: (0, 1) is all six cells, 2.4 / 6 = 0.4.
    st = stability((2, 3), [0.1, 0.4, 0.3, 0.2, 0.9, 0.5])
    assert st.best == (4,)
    assert st.neighbour_mean[1] == pytest.approx(0.4)
    assert st.suggested == 1
    # With only two values on every axis, every cell is a candidate.
    assert stability((2,), [0.1, 0.3]).suggested == 0


def test_neighbours_include_diagonals_in_three_dimensions() -> None:
    st = stability((3, 3, 3), [float(i) for i in range(27)])
    assert st.neighbour_mean[13] == pytest.approx(13.0)  # the centre sees all 27
    # Corner (0, 0, 0) sees 0, 1, 3, 4, 9, 10, 12, 13: 52 / 8.
    assert st.neighbour_mean[0] == pytest.approx(6.5)
    assert st.best == (26,)
    assert st.suggested == 13


def test_nothing_is_suggested_without_sharpes() -> None:
    st = stability((3,), [None, None, None])
    assert (st.best, st.suggested) == ((), None)
    assert st.neighbour_mean == [None, None, None]


@pytest.mark.parametrize(("shape", "n"), [((3,), 2), ((2, 2), 5), ((), 0), ((0,), 0)])
def test_sharpes_must_fill_the_grid(shape: tuple[int, ...], n: int) -> None:
    with pytest.raises(ValueError, match="fill the grid"):
        stability(shape, [0.1] * n)
