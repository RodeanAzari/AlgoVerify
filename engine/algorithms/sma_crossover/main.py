# Textbook moving-average crossover, run inside LEAN (decision 0007).
#
# Signals use as-traded closes. On a split the stored window is rescaled by the split
# factor, using only what is known that day, so a split is not a false signal and
# nothing is taken from the future. Buy when the fast average crosses above the slow
# one, sell everything when it crosses below. Size: 95% of cash, rounded down to whole
# lots. No fees. Orders fill at the next session's open. After a delisting warning no
# new orders are placed; LEAN liquidates at the last close.
#
# engine/reference.py simulates the same rules independently; the two must agree.
from collections import deque
from datetime import datetime
from math import floor

from AlgorithmImports import *  # noqa: F403


class Strategy(QCAlgorithm):  # noqa: F405
    def initialize(self) -> None:
        start = datetime.strptime(self.get_parameter("start"), "%Y-%m-%d")
        end = datetime.strptime(self.get_parameter("end"), "%Y-%m-%d")
        self.set_start_date(start.year, start.month, start.day)
        self.set_end_date(end.year, end.month, end.day)
        self.set_cash(int(self.get_parameter("cash")))
        self.fast = int(self.get_parameter("fast"))
        self.slow = int(self.get_parameter("slow"))
        self.lot = int(self.get_parameter("lot"))
        equity = self.add_equity(
            self.get_parameter("ticker"),
            Resolution.DAILY,  # noqa: F405
            data_normalization_mode=DataNormalizationMode.RAW,  # noqa: F405
        )
        equity.set_fee_model(ConstantFeeModel(0))  # noqa: F405
        self.symbol = equity.symbol
        # A constant benchmark: LEAN's default asks for SPY, and a symbol benchmark asks for
        # hourly data; neither is in the snapshot. Statistics are computed by the pipeline.
        self.set_benchmark(lambda _time: 1)
        self.closes: deque[float] = deque(maxlen=self.slow)
        self.stopped = False

    def on_data(self, data) -> None:  # type: ignore[no-untyped-def]
        s = self.symbol
        if data.splits.contains_key(s):
            split = data.splits[s]
            if split.type == SplitType.SPLIT_OCCURRED:  # noqa: F405
                factor = float(split.split_factor)
                self.closes = deque((c * factor for c in self.closes), maxlen=self.slow)
        if data.delistings.contains_key(s):
            self.stopped = True
        if self.stopped or not data.bars.contains_key(s):
            return
        close = float(data.bars[s].close)
        self.closes.append(close)
        if len(self.closes) < self.slow or self.transactions.get_open_orders(s):
            return
        if self.time.date() >= self.end_date.date():
            return  # an order placed on the last day could never fill
        window = list(self.closes)
        fast = sum(window[-self.fast :]) / self.fast
        slow = sum(window) / self.slow
        held = self.portfolio[s].quantity
        if fast > slow and held == 0:
            quantity = floor(float(self.portfolio.cash) * 0.95 / close / self.lot) * self.lot
            if quantity > 0:
                self.market_order(s, quantity)
        elif fast < slow and held > 0:
            self.market_order(s, -held)
