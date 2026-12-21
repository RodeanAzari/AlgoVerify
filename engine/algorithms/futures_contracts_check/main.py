# Check algorithm for engine/lean_futures.py (tests/engine/test_lean_futures.py): proves
# LEAN reads several contracts of one root from the converted folder.
#
# Each session: at 10:00 New York buy one contract expiring on "long" and sell one
# expiring on "short"; at 15:45 close both. No fees and LEAN's default fills, so each
# fill can be checked against the snapshot's bars. "ticker" is LEAN's ticker for the
# root, NQ when not given (decision 0074).
from datetime import datetime

from AlgorithmImports import *  # noqa: F403


class Strategy(QCAlgorithm):  # noqa: F405
    def initialize(self) -> None:
        start = datetime.strptime(self.get_parameter("start"), "%Y-%m-%d")
        end = datetime.strptime(self.get_parameter("end"), "%Y-%m-%d")
        self.set_start_date(start.year, start.month, start.day)
        self.set_end_date(end.year, end.month, end.day)
        self.set_cash(1_000_000)
        ticker = self.get_parameter("ticker", "NQ")
        self.legs = []
        for name, quantity in (("long", 1), ("short", -1)):
            expiry = datetime.strptime(self.get_parameter(name), "%Y-%m-%d")
            symbol = Symbol.create_future(ticker, Market.CME, expiry)  # noqa: F405
            contract = self.add_future_contract(symbol, Resolution.MINUTE)  # noqa: F405
            contract.set_fee_model(ConstantFeeModel(0))  # noqa: F405
            self.legs.append((contract.symbol, quantity))
        self.set_benchmark(lambda _time: 1)
        rules = self.date_rules.every_day(self.legs[0][0])
        self.schedule.on(rules, self.time_rules.at(10, 0), self.enter)
        self.schedule.on(rules, self.time_rules.at(15, 45), self.exit)

    def enter(self) -> None:
        for symbol, quantity in self.legs:
            self.market_order(symbol, quantity)

    def exit(self) -> None:
        for symbol, _ in self.legs:
            if self.portfolio[symbol].invested:
                self.liquidate(symbol)
