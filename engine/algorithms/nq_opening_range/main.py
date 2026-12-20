# Textbook 30-minute opening-range breakout on NQ or MNQ (phase A1 exit test, docs/12).
#
# Each regular session, on the contract the roll schedule names for that session
# (pipeline/marketdata/rolls.py; the strategy is flat overnight, so a roll only changes
# which contract is traded):
#   - the opening range is the high and low of the minute bars ending 09:31 to 09:30
#     plus "range_minutes" New York (10:00 at the textbook 30);
#   - from the next bar up to the bar ending 15:30, the first close above the
#     range high buys one contract and the first close below the range low sells one;
#     one entry a session;
#   - any position is closed at 15:45.
# Sessions in "skip" (early closes) are not traded. A market order fills at the open of
# the contract's next bar that traded, after the bar that triggered it, plus
# "slippage_ticks" ticks against the order (decision 0054); an entry not filled by
# 15:45 is cancelled. Each contract bought or sold pays "commission" dollars.
#
# engine/futures_reference.py simulates the same rules from the snapshot; the two must
# agree fill for fill.
from datetime import date, datetime, time, timedelta

from AlgorithmImports import *  # noqa: F403

TICK = 0.25
LAST_ENTRY = time(15, 30)


class NextOpenFill(FillModel):  # noqa: F405
    """A market order fills at the open of the contract's first traded bar after the
    one it was placed on, plus the slippage against it (decision 0054)."""

    def __init__(self, algorithm, slippage: float) -> None:  # type: ignore[no-untyped-def]
        super().__init__()
        self.algorithm = algorithm
        self.slippage = slippage

    def market_fill(self, asset, order):  # type: ignore[no-untyped-def]
        fill = OrderEvent(order, self.algorithm.utc_time, OrderFee.ZERO)  # noqa: F405
        bar = asset.get_last_data()
        placed = order.time.replace(tzinfo=None)
        if (
            self.algorithm.utc_time.replace(tzinfo=None) <= placed  # the bar it was placed on
            or bar is None
            # The contract did not trade this minute: LEAN keeps fill-forward bars out
            # of the cache, so its last bar is an older one.
            or bar.end_time != asset.local_time
        ):
            return fill  # not filled yet; tried again at the next time step
        side = 1 if order.quantity > 0 else -1
        fill.fill_price = bar.open + side * self.slippage
        fill.fill_quantity = order.quantity
        fill.status = OrderStatus.FILLED  # noqa: F405
        return fill


class PerContractFee(FeeModel):  # noqa: F405
    def __init__(self, fee: float) -> None:
        super().__init__()
        self.fee = fee

    def get_order_fee(self, parameters):  # type: ignore[no-untyped-def]
        amount = self.fee * abs(parameters.order.quantity)
        return OrderFee(CashAmount(amount, "USD"))  # noqa: F405


def _date(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


class Strategy(QCAlgorithm):  # noqa: F405
    def initialize(self) -> None:
        start, end = _date(self.get_parameter("start")), _date(self.get_parameter("end"))
        self.set_start_date(start.year, start.month, start.day)
        self.set_end_date(end.year, end.month, end.day)
        self.set_cash(int(self.get_parameter("cash")))
        minutes = int(self.get_parameter("range_minutes"))
        self.range_end = (datetime.combine(start, time(9, 30)) + timedelta(minutes=minutes)).time()
        self.set_benchmark(lambda _time: 1)
        slippage = TICK * int(self.get_parameter("slippage_ticks"))
        fee = float(self.get_parameter("commission"))
        skip = self.get_parameter("skip")
        self.skip = {_date(d) for d in skip.split(",")} if skip else set()
        # "contracts": first session held, then the contract's expiry, for each roll.
        # "lean_future" is LEAN's ticker: NQ, or MNQ on NQ's prices (decision 0070).
        ticker = self.get_parameter("lean_future")
        self.rolls = []
        for item in self.get_parameter("contracts").split(","):
            first, expiry = item.split(":")
            expires = datetime.combine(_date(expiry), time())
            symbol = Symbol.create_future(ticker, Market.CME, expires)  # noqa: F405
            contract = self.add_future_contract(symbol, Resolution.MINUTE)  # noqa: F405
            contract.set_fill_model(NextOpenFill(self, slippage))
            contract.set_fee_model(PerContractFee(fee))
            self.rolls.append((_date(first), contract.symbol))
        self.held = None
        self.day = None
        self.high = self.low = None
        self.entered = False
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(15, 45), self.close_out)

    def _contract_for(self, day: date):  # type: ignore[no-untyped-def]
        held = None
        for first, symbol in self.rolls:
            if first <= day:
                held = symbol
        return held

    def on_data(self, data) -> None:  # type: ignore[no-untyped-def]
        now = self.time
        if now.date() != self.day:
            self.day = now.date()
            self.held = None if self.day in self.skip else self._contract_for(self.day)
            self.high = self.low = None
            self.entered = False
        if self.held is None or not data.bars.contains_key(self.held):
            return
        bar = data.bars[self.held]
        if bar.is_fill_forward:
            return  # a repeated bar: the contract did not trade that minute
        end = now.time()
        if time(9, 30) < end <= self.range_end:
            self.high = bar.high if self.high is None else max(self.high, bar.high)
            self.low = bar.low if self.low is None else min(self.low, bar.low)
            return
        if self.entered or self.high is None or not self.range_end < end <= LAST_ENTRY:
            return
        if bar.close > self.high:
            self.market_order(self.held, 1, asynchronous=True)
            self.entered = True
        elif bar.close < self.low:
            self.market_order(self.held, -1, asynchronous=True)
            self.entered = True

    def close_out(self) -> None:
        if self.held is None:
            return
        # The tag tells the runner the cancel is the strategy's (engine/runner.py).
        self.transactions.cancel_open_orders(self.held, "cancelled by the strategy")
        if self.portfolio[self.held].invested:
            self.liquidate(self.held, asynchronous=True)
