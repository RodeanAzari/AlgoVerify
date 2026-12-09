# TEST FIXTURE: A RULE WITH MANY KNOBS, FOR OVERFITTING. Not a strategy. The A2 exit
# harness (docs/12, docs/03 "Tests the pipeline must always pass") tries hundreds of
# random settings of it on synthetic data, where no setting has an edge, takes the best
# in-sample one and puts it through the gates, which must reject it.
#
# Each regular session, on the contract the roll schedule names for that session (the
# position is flat overnight, so a roll only changes which contract is traded):
#   - the decision bar is the first bar that traded ending at or after 09:30 plus
#     "entry_minute" New York (none if there is none by 15:30);
#   - the move is that bar's close less the close of the last traded bar ending at or
#     before the decision bar's end minus "lookback_minutes", among the session's
#     regular-hours bars (ending 09:31 onwards, the only ones LEAN delivers here); no
#     trade if there is none, so a lookback reaching before the open never trades;
#   - if the move is at least "threshold_tenths" tenths of a tick either way (and not
#     zero), one contract is bought on a rise or sold on a fall, at the decision bar;
#   - the position is closed at the first traded bar ending "hold_minutes" or more after
#     the decision bar, or at 15:45, whichever comes first.
# Sessions in "skip" (early closes) are not traded. A market order fills at the open of
# the contract's next bar that traded, after the bar it was sent on, plus
# "slippage_ticks" ticks against the order (decision 0054); an entry not filled by
# 15:45 is cancelled, and an exit not filled by then is sent again. Each contract
# bought or sold pays "commission" dollars.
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
        self.decide_at = (
            datetime.combine(start, time(9, 30))
            + timedelta(minutes=int(self.get_parameter("entry_minute")))
        ).time()
        self.lookback = timedelta(minutes=int(self.get_parameter("lookback_minutes")))
        self.threshold = TICK * int(self.get_parameter("threshold_tenths")) / 10
        self.hold = timedelta(minutes=int(self.get_parameter("hold_minutes")))
        self.set_benchmark(lambda _time: 1)
        slippage = TICK * int(self.get_parameter("slippage_ticks"))
        fee = float(self.get_parameter("commission"))
        skip = self.get_parameter("skip")
        self.skip = {_date(d) for d in skip.split(",")} if skip else set()
        # "contracts": first session held, then the contract's expiry, for each roll.
        nq = Futures.Indices.NASDAQ_100_E_MINI  # noqa: F405
        self.rolls = []
        for item in self.get_parameter("contracts").split(","):
            first, expiry = item.split(":")
            symbol = Symbol.create_future(nq, Market.CME, datetime.combine(_date(expiry), time()))  # noqa: F405
            contract = self.add_future_contract(symbol, Resolution.MINUTE)  # noqa: F405
            contract.set_fill_model(NextOpenFill(self, slippage))
            contract.set_fee_model(PerContractFee(fee))
            self.rolls.append((_date(first), contract.symbol))
        self.held = None
        self.day = None
        self.closes = []  # (bar end, close) of the held contract today, in order
        self.decided = False
        self.entered_at = None
        self.done = False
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
            self.closes = []
            self.decided = False
            self.entered_at = None
            self.done = False
        if self.held is None or self.done or not data.bars.contains_key(self.held):
            return
        bar = data.bars[self.held]
        if bar.is_fill_forward:
            return  # a repeated bar: the contract did not trade that minute
        self.closes.append((now, bar.close))
        if self.entered_at is not None:
            if now >= self.entered_at + self.hold:
                self.liquidate(self.held, asynchronous=True)
                self.done = True
            return
        if self.decided or not self.decide_at <= now.time() <= LAST_ENTRY:
            return
        self.decided = True
        before = [c for t, c in self.closes if t <= now - self.lookback]
        if not before:
            return
        move = bar.close - before[-1]
        if move != 0 and abs(move) >= self.threshold:
            self.market_order(self.held, 1 if move > 0 else -1, asynchronous=True)
            self.entered_at = now

    def close_out(self) -> None:
        self.done = True
        if self.held is None:
            return
        # The tag tells the runner the cancel is the strategy's (engine/runner.py).
        self.transactions.cancel_open_orders(self.held, "cancelled by the strategy")
        if self.portfolio[self.held].invested:
            self.liquidate(self.held, asynchronous=True)
