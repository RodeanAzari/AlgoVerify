# Donchian trend following on one futures contract at a time (decision 0076).
#
# A bar belongs to the CME trade date of its end time in New York: that date up to
# 17:00, the next one after. A contract's close on a trade date is its last traded
# bar's close. Closes count from trade dates on or after "start" less "warmup_days"
# calendar days; those before "start" come from a history request. The first session,
# "start", is only observed. On each later session up to "end", at the first traded
# bar of the contract the roll schedule holds:
#   - an open position on another contract is closed there and opened on this one;
#   - from this contract's closes on earlier trade dates (c the latest, H(n) and L(n)
#     the highest and lowest of the n before it): flat buys one when c > H(entry_days)
#     and sells one when c < L(entry_days); long reverses when c < L(entry_days), else
#     goes flat when c < L(exit_days); short mirrors it. An entry needs entry_days + 1
#     closes and an exit exit_days + 1.
# Each contract gets one order, the change in its position. A market order fills at the
# open of the contract's next traded bar after the one it was placed on, plus
# "slippage_ticks" ticks against it, in exact decimals with the tick from LEAN's symbol
# properties (decision 0054). Each contract bought or sold pays "commission" dollars.
#
# engine/donchian_reference.py simulates the same rules from the snapshot; the two must
# agree fill for fill.
from datetime import date, datetime, time, timedelta
from decimal import Decimal as PyDecimal

from AlgorithmImports import *  # noqa: F403
from System import Decimal as CsDecimal
from System.Globalization import CultureInfo

SESSION_END = time(17, 0)
MINUTE = Resolution.MINUTE  # noqa: F405


def trade_date(end: datetime) -> date:
    """The CME trade date of a bar ending at ``end`` (New York, naive)."""
    return (end + timedelta(days=1)).date() if end.time() > SESSION_END else end.date()


class NextOpenFill(FillModel):  # noqa: F405
    """A market order fills at the open of the contract's first traded bar after the
    one it was placed on, plus the slippage against it, in exact decimals."""

    def __init__(self, algorithm, tick: PyDecimal, slippage_ticks: int) -> None:  # type: ignore[no-untyped-def]
        super().__init__()
        self.algorithm = algorithm
        self.tick = tick
        self.slippage_ticks = slippage_ticks

    def market_fill(self, asset, order):  # type: ignore[no-untyped-def]
        fill = OrderEvent(order, self.algorithm.utc_time, OrderFee.ZERO)  # noqa: F405
        bar = asset.get_last_data()
        placed = order.time.replace(tzinfo=None)
        if (
            self.algorithm.utc_time.replace(tzinfo=None) <= placed
            or bar is None
            or bar.end_time != asset.local_time  # the contract did not trade this minute
        ):
            return fill
        side = 1 if order.quantity > 0 else -1
        ticks = round(PyDecimal(str(bar.open)) / self.tick) + side * self.slippage_ticks
        price = format(ticks * self.tick, "f")
        fill.fill_price = CsDecimal.Parse(price, CultureInfo.InvariantCulture)
        fill.fill_quantity = order.quantity
        fill.status = OrderStatus.FILLED  # noqa: F405
        return fill


class PerContractFee(FeeModel):  # noqa: F405
    def __init__(self, fee: str) -> None:
        super().__init__()
        self.fee = CsDecimal.Parse(fee, CultureInfo.InvariantCulture)

    def get_order_fee(self, parameters):  # type: ignore[no-untyped-def]
        amount = self.fee * abs(parameters.order.quantity)
        return OrderFee(CashAmount(amount, "USD"))  # noqa: F405


def _date(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


class Strategy(QCAlgorithm):  # noqa: F405
    def initialize(self) -> None:
        self.start, self.end = _date(self.get_parameter("start")), _date(self.get_parameter("end"))
        self.set_start_date(self.start.year, self.start.month, self.start.day)
        self.set_end_date(self.end.year, self.end.month, self.end.day)
        self.set_cash(int(self.get_parameter("cash")))
        self.set_benchmark(lambda _time: 1)
        self.entry_days = int(self.get_parameter("entry_days"))
        self.exit_days = int(self.get_parameter("exit_days"))
        first_day = self.start - timedelta(days=int(self.get_parameter("warmup_days")))
        slippage_ticks = int(self.get_parameter("slippage_ticks"))
        fee = self.get_parameter("commission")
        ticker = self.get_parameter("lean_future")
        self.rolls = []
        self.closes = {}  # symbol -> {trade date: close}
        for item in self.get_parameter("contracts").split(","):
            first, expiry = item.split(":")
            expires = datetime.combine(_date(expiry), time())
            symbol = Symbol.create_future(ticker, Market.CME, expires)  # noqa: F405
            contract = self.add_future_contract(  # the whole Globex session, not only day hours
                symbol,
                MINUTE,
                extended_market_hours=True,
            )
            tick = PyDecimal(str(contract.symbol_properties.minimum_price_variation))
            contract.set_fill_model(NextOpenFill(self, tick, slippage_ticks))
            contract.set_fee_model(PerContractFee(fee))
            self.rolls.append((_date(first), contract.symbol))
            self.closes[contract.symbol] = {}
        # Closes before the start: from 18:00 New York the evening before the first
        # counted trade date, up to the algorithm's start.
        since = datetime.combine(first_day - timedelta(days=1), time(18, 0))
        until = datetime.combine(self.start, time(0, 0))
        for _, symbol in self.rolls:
            for bar in self.history[TradeBar](  # noqa: F405
                symbol,
                since,
                until,
                MINUTE,
                extended_market_hours=True,
            ):
                self._record(symbol, bar)
        self.position = 0
        self.on = None  # the contract the position is in
        self.day = None

    def _record(self, symbol, bar) -> None:  # type: ignore[no-untyped-def]
        if bar.is_fill_forward:
            return  # a repeated bar: the contract did not trade that minute
        end = bar.end_time.replace(tzinfo=None)
        self.closes[symbol][trade_date(end)] = PyDecimal(str(bar.close))

    def _contract_for(self, day: date):  # type: ignore[no-untyped-def]
        held = None
        for first, symbol in self.rolls:
            if first <= day:
                held = symbol
        return held

    def _target(self, closes) -> int:  # type: ignore[no-untyped-def]
        if not closes:
            return self.position_on_held
        c, prior = closes[-1], closes[:-1]
        n, m = self.entry_days, self.exit_days
        up = len(prior) >= n and c > max(prior[-n:])
        down = len(prior) >= n and c < min(prior[-n:])
        out_long = len(prior) >= m and c < min(prior[-m:])
        out_short = len(prior) >= m and c > max(prior[-m:])
        p = self.position_on_held
        if p == 0:
            return 1 if up else -1 if down else 0
        if p == 1:
            return -1 if down else 0 if out_long else 1
        return 1 if up else 0 if out_short else -1

    def on_data(self, data) -> None:  # type: ignore[no-untyped-def]
        traded = []
        for _, symbol in self.rolls:
            if data.bars.contains_key(symbol) and not data.bars[symbol].is_fill_forward:
                traded.append(symbol)
        today = trade_date(self.time.replace(tzinfo=None))
        if today != self.day and self.start < today <= self.end:
            held = self._contract_for(today)
            if held in traded:
                self.day = today
                self._decide(held, today)
        for symbol in traded:
            self._record(symbol, data.bars[symbol])

    def _decide(self, held, today: date) -> None:  # type: ignore[no-untyped-def]
        self.position_on_held = self.position if self.on == held else 0
        if self.position != 0 and self.on != held:
            self.market_order(self.on, -self.position, asynchronous=True)
        closes = [c for d, c in sorted(self.closes[held].items()) if d < today]
        wanted = self._target(closes)
        if wanted != self.position_on_held:
            self.market_order(held, wanted - self.position_on_held, asynchronous=True)
        self.position, self.on = wanted, held
