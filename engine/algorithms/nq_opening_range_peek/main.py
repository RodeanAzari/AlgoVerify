# TEST FIXTURE WITH PLANTED LOOK-AHEAD. Not a strategy. Gate 00's look-ahead reruns
# (decision 0029) must catch it: it is nq_opening_range except that at start-up it reads
# the last close in the whole data folder, a price from the future, and takes a breakout
# only in that price's direction. Cutting the data moves that price, so trades made
# before the cut change.
#
# Base: textbook 30-minute opening-range breakout on NQ (phase A1 exit test, docs/12).
#
# Each regular session, on the contract the roll schedule names for that session
# (pipeline/marketdata/rolls.py; the strategy is flat overnight, so a roll only changes
# which contract is traded):
#   - the opening range is the high and low of the minute bars ending 09:31 to 10:00
#     New York;
#   - from the bar ending 10:01 up to the bar ending 15:30, the first close above the
#     range high buys one contract and the first close below the range low sells one;
#     one entry a session;
#   - any position is closed at 15:45.
# Sessions in "skip" (early closes) are not traded. A market order fills at the close of
# the bar that triggered it, plus "slippage_ticks" ticks against the order; each
# contract bought or sold pays "commission" dollars.
#
# engine/futures_reference.py simulates the same rules from the snapshot; the two must
# agree fill for fill.
import os
import zipfile
from datetime import date, datetime, time

from AlgorithmImports import *  # noqa: F403

TICK = 0.25
RANGE_END = time(10, 0)
LAST_ENTRY = time(15, 30)


class TickSlippage:
    def __init__(self, amount: float) -> None:
        self.amount = amount

    def get_slippage_approximation(self, asset, order) -> float:  # type: ignore[no-untyped-def]
        return self.amount


class PerContractFee(FeeModel):  # noqa: F405
    def __init__(self, fee: float) -> None:
        super().__init__()
        self.fee = fee

    def get_order_fee(self, parameters):  # type: ignore[no-untyped-def]
        amount = self.fee * abs(parameters.order.quantity)
        return OrderFee(CashAmount(amount, "USD"))  # noqa: F405


def _date(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


DATA = "/Lean/Data/future/cme/minute/nq"


def _last_close_in_folder() -> float:
    """The planted look-ahead: the last close of the latest file LEAN could ever read."""
    last = sorted(n for n in os.listdir(DATA) if n.endswith("_trade.zip"))[-1]
    with zipfile.ZipFile(os.path.join(DATA, last)) as z:
        name = sorted(z.namelist())[0]
        rows = z.read(name).decode().strip().splitlines()
    return float(rows[-1].split(",")[4])


class Strategy(QCAlgorithm):  # noqa: F405
    def initialize(self) -> None:
        self.future_close = _last_close_in_folder()
        start, end = _date(self.get_parameter("start")), _date(self.get_parameter("end"))
        self.set_start_date(start.year, start.month, start.day)
        self.set_end_date(end.year, end.month, end.day)
        self.set_cash(int(self.get_parameter("cash")))
        self.set_benchmark(lambda _time: 1)
        slippage = TickSlippage(TICK * int(self.get_parameter("slippage_ticks")))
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
            contract.set_slippage_model(slippage)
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
        if time(9, 30) < end <= RANGE_END:
            self.high = bar.high if self.high is None else max(self.high, bar.high)
            self.low = bar.low if self.low is None else min(self.low, bar.low)
            return
        if self.entered or self.high is None or not RANGE_END < end <= LAST_ENTRY:
            return
        if bar.close > self.high and self.future_close > bar.close:
            self.market_order(self.held, 1)
            self.entered = True
        elif bar.close < self.low and self.future_close < bar.close:
            self.market_order(self.held, -1)
            self.entered = True

    def close_out(self) -> None:
        if self.held is not None and self.portfolio[self.held].invested:
            self.liquidate(self.held)
