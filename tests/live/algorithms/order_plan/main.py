# Test algorithm for the risk guard (tests/integration/test_live_simulated.py): places the
# orders in "plan" on the one contract in "contracts" ("first-session:expiry"), at the
# bar ending at each New York time: "HH:MM:market:quantity" or
# "HH:MM:limit:quantity:price", comma-separated. Not a strategy.
from datetime import datetime, time

from AlgorithmImports import *  # noqa: F403


class Strategy(QCAlgorithm):  # noqa: F405
    def initialize(self) -> None:
        start = datetime.strptime(self.get_parameter("start"), "%Y-%m-%d")
        end = datetime.strptime(self.get_parameter("end"), "%Y-%m-%d")
        self.set_start_date(start.year, start.month, start.day)
        self.set_end_date(end.year, end.month, end.day)
        self.set_cash(1_000_000)
        self.set_benchmark(lambda _time: 1)
        expiry = datetime.strptime(self.get_parameter("contracts").split(":")[1], "%Y-%m-%d")
        nq = Futures.Indices.NASDAQ_100_E_MINI  # noqa: F405
        symbol = Symbol.create_future(nq, Market.CME, expiry)  # noqa: F405
        self.contract = self.add_future_contract(symbol, Resolution.MINUTE).symbol  # noqa: F405
        self.plan = {}
        for item in self.get_parameter("plan").split(","):
            hh, mm, kind, *rest = item.split(":")
            self.plan.setdefault(time(int(hh), int(mm)), []).append((kind, rest))

    def on_data(self, data) -> None:  # type: ignore[no-untyped-def]
        if not data.bars.contains_key(self.contract):
            return
        for kind, rest in self.plan.pop(self.time.time(), []):
            if kind == "market":
                self.market_order(self.contract, int(rest[0]))
            else:
                self.limit_order(self.contract, int(rest[0]), float(rest[1]))
