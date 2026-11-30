"""
Trading agents ("bots") that live in the simulated market.

Every agent has an `act(market)` method. The simulator calls it once per
time step, in a random order. Inside `act` an agent can look at the order
book (`market.book`) and place or cancel orders.

The background agents here make the market feel alive:

* MarketMaker       keeps buy and sell orders on both sides of the price
                    so there is always someone to trade with.
* NoiseTrader       trades at random. Real markets have lots of this.
* FundamentalTrader knows (roughly) what the stock is "really" worth and
                    trades when the price looks too cheap or too expensive.
                    This slowly pulls the price towards the true value.

In later weeks you will write your own agents (a trading bot, an attacker
and a defended bot) by subclassing `Agent`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .orderbook import BUY, SELL, Trade

if TYPE_CHECKING:  # only for type hints, avoids a circular import
    from .simulator import Market


class Agent:
    """Base class. Keeps track of cash and shares held (the "position")."""

    def __init__(self, name: str):
        self.name = name
        self.cash = 0.0  # in ticks; can go negative (we allow borrowing)
        self.position = 0  # shares held; negative means short

    def act(self, market: "Market") -> None:
        """Called once per time step. Override this in your own agent."""

    def on_trade(self, trade: Trade) -> None:
        """Called by the simulator whenever one of our orders trades."""
        if trade.buyer == self.name:
            self.position += trade.qty
            self.cash -= trade.qty * trade.price
        if trade.seller == self.name:
            self.position -= trade.qty
            self.cash += trade.qty * trade.price

    def pnl(self, mark_price: float) -> float:
        """Profit and loss in ticks if we valued our shares at `mark_price`."""
        return self.cash + self.position * mark_price


class MarketMaker(Agent):
    """
    Posts `levels` buy orders below the price and `levels` sell orders above it,
    then replaces them every step. It leans its prices against its inventory:
    if it has bought too much, it lowers its prices to encourage selling.
    """

    def __init__(self, name="market_maker", half_spread=2, levels=5, qty=20, skew=0.05):
        super().__init__(name)
        self.half_spread = half_spread
        self.levels = levels
        self.qty = qty
        self.skew = skew

    def act(self, market):
        book = market.book
        # 1. remove our old quotes
        for order in book.orders_of(self.name):
            book.cancel(order.order_id, market.t)
        # 2. decide where the centre of our quotes should be
        centre = book.mid_price() or market.last_price
        centre -= self.skew * self.position  # inventory lean
        centre = round(centre)
        # 3. post fresh quotes, one tick apart, on both sides
        for i in range(self.levels):
            market.place_limit(self, BUY, centre - self.half_spread - i, self.qty)
            market.place_limit(self, SELL, centre + self.half_spread + i, self.qty)


class NoiseTrader(Agent):
    """
    Each step, with some probability, does one random thing:
    a small market order, a limit order near the price, or cancels an old order.
    """

    def __init__(self, name, p_act=0.5, p_market=0.3, max_qty=10, max_offset=8, max_age=50):
        super().__init__(name)
        self.p_act = p_act
        self.p_market = p_market
        self.max_qty = max_qty
        self.max_offset = max_offset
        self.max_age = max_age

    def act(self, market):
        rng, book = market.rng, market.book

        # tidy up: cancel orders that have waited too long
        for order in book.orders_of(self.name):
            if market.t - order.time > self.max_age:
                book.cancel(order.order_id, market.t)

        if rng.random() > self.p_act:
            return  # do nothing this step

        side = BUY if rng.random() < 0.5 else SELL
        qty = int(rng.integers(1, self.max_qty + 1))

        if rng.random() < self.p_market:
            market.place_market(self, side, qty)
        else:
            mid = book.mid_price() or market.last_price
            offset = int(rng.integers(1, self.max_offset + 1))
            price = round(mid - offset) if side == BUY else round(mid + offset)
            market.place_limit(self, side, price, qty)


class FundamentalTrader(Agent):
    """
    Sees a noisy version of the hidden "true value" of the stock.
    Buys if the stock looks cheap, sells if it looks expensive.
    """

    def __init__(self, name, p_act=0.5, noise=3.0, threshold=2, qty=10):
        super().__init__(name)
        self.p_act = p_act
        self.noise = noise
        self.threshold = threshold
        self.qty = qty

    def act(self, market):
        rng, book = market.rng, market.book
        if rng.random() > self.p_act:
            return
        estimate = market.fundamental + rng.normal(0, self.noise)
        bid, ask = book.best_bid(), book.best_ask()
        if ask is not None and estimate > ask + self.threshold:
            market.place_market(self, BUY, self.qty)
        elif bid is not None and estimate < bid - self.threshold:
            market.place_market(self, SELL, self.qty)
