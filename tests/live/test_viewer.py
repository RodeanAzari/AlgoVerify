"""The paper-trading server's reading of a reconciliation report (decision 0058).

Why it matters: the screen's fills table is the owner's view of where paper trading and
the backtest differ. Each kind of trade in the report must appear once, as its kind,
with its own prices and reason, in time order.
"""

from live.viewer import FillPair, pairs


def _order(at: str, qty: int, price: str | None) -> dict[str, object]:
    return {"requested": at, "month": 202403, "quantity": qty, "filled": qty if price else 0,
            "price": price, "due": None}  # fmt: skip


def test_each_kind_of_trade_appears_once_in_time_order() -> None:
    report = {
        "matched": [{"live": _order("2024-03-04T15:00:00+00:00", 1, "100.25"),
                     "rerun": {"time": "x", "month": 202403, "quantity": 1, "price": "100.00"},
                     "ticks": "1"}],
        "missed": [{"rerun": {"time": "2024-03-04T14:00:00+00:00", "month": 202403,
                              "quantity": -1, "price": "99.00"}, "why": None}],
        "extra": [{"live": _order("2024-03-04T16:00:00+00:00", -1, "101.00"),
                   "why": "its session was not rerun"}],
        "unfilled": [_order("2024-03-04T13:00:00+00:00", 1, None)],
    }  # fmt: skip
    assert pairs(report) == [
        FillPair(kind="unfilled", time="2024-03-04T13:00:00+00:00", month=202403, quantity=1,
                 live_price=None, rerun_price=None, ticks=None, why="the order did not fill"),
        FillPair(kind="missed", time="2024-03-04T14:00:00+00:00", month=202403, quantity=-1,
                 live_price=None, rerun_price="99.00", ticks=None, why=None),
        FillPair(kind="matched", time="2024-03-04T15:00:00+00:00", month=202403, quantity=1,
                 live_price="100.25", rerun_price="100.00", ticks="1", why=None),
        FillPair(kind="extra", time="2024-03-04T16:00:00+00:00", month=202403, quantity=-1,
                 live_price="101.00", rerun_price=None, ticks=None,
                 why="its session was not rerun"),
    ]  # fmt: skip


def test_committed_schema_matches_the_code_and_every_route_is_a_get() -> None:
    # The web app's paper-trading types are generated from live/openapi.json.
    import json

    from live.viewer import SCHEMA_PATH, schema_text

    assert SCHEMA_PATH.read_text() == schema_text(), "run `make live-schema`"
    paths = json.loads(schema_text())["paths"]
    assert set(paths) == {"/live/overview", "/live/deployments/{deployment_id}"}
    assert {method for ops in paths.values() for method in ops} == {"get"}
