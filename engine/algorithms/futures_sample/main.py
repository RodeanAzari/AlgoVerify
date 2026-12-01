# Phase A0 sample (docs/12-owner-first.md): one intraday futures trade a day, on
# synthetic data written by engine/futures_sample.py.
#
# One fixed contract, ES expiring 15 March 2024; no continuous contract and no roll
# (rolls are phase A1). Regular hours only. Each session: buy one contract at 10:00 New
# York, sell it at 15:45. No fees.
from datetime import datetime

from AlgorithmImports import *  # noqa: F403


class Strategy(QCAlgorithm):  # noqa: F405
    def initialize(self) -> None:
        start = datetime.strptime(self.get_parameter("start"), "%Y-%m-%d")
        end = datetime.strptime(self.get_parameter("end"), "%Y-%m-%d")
        self.set_start_date(start.year, start.month, start.day)
        self.set_end_date(end.year, end.month, end.day)
        self.set_cash(int(self.get_parameter("cash")))
        es = Futures.Indices.SP_500_E_MINI  # noqa: F405
        symbol = Symbol.create_future(es, Market.CME, datetime(2024, 3, 15))  # noqa: F405
        contract = self.add_future_contract(symbol, Resolution.MINUTE)  # noqa: F405
        contract.set_fee_model(ConstantFeeModel(0))  # noqa: F405
        self.contract = contract.symbol
        self.set_benchmark(lambda _time: 1)
        rules = self.date_rules.every_day(self.contract)
        self.schedule.on(rules, self.time_rules.at(10, 0), self.enter)
        self.schedule.on(rules, self.time_rules.at(15, 45), self.exit)

    def enter(self) -> None:
        if not self.portfolio[self.contract].invested:
            self.market_order(self.contract, 1)

    def exit(self) -> None:
        if self.portfolio[self.contract].invested:
            self.liquidate(self.contract)
