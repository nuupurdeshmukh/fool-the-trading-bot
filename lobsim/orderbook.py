"""
A tiny limit order book (LOB).

What is a limit order book?
---------------------------
An exchange keeps two lists of waiting orders for one stock:

* BIDS: people who want to BUY,  each at a maximum price they will pay.
* ASKS: people who want to SELL, each at a minimum price they will accept.

The highest bid is the "best bid". The lowest ask is the "best ask".
The gap between them is the "spread". Halfway between them is the "mid price".

When a new order can trade with a waiting order on the other side, the
exchange matches them immediately and a trade happens. Otherwise the new
order waits in the book until someone trades with it or its owner cancels it.

Matching rule used here (the same one most real exchanges use):
"price-time priority". Better prices trade first. At the same price, the
order that arrived first trades first.

Prices are stored as whole numbers of "ticks" (for example 1 tick = 1 cent)
so we never get floating point surprises like 0.1 + 0.2 != 0.3.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from itertools import count

BUY = "buy"
SELL = "sell"


@dataclass
class Order:
    """One limit order waiting in the book."""

    order_id: int
    side: str  # BUY or SELL
    price: int  # in ticks
    qty: int  # shares still waiting to trade
    owner: str  # name of the agent who placed it
    time: int  # simulation step when it was placed


@dataclass
class Trade:
    """One trade: `qty` shares changed hands at `price`."""

    time: int
    price: int
    qty: int
    buyer: str
    seller: str
    aggressor_side: str  # side of the incoming order that caused the trade


@dataclass
class OrderBook:
    """A limit order book for a single stock."""

    # price -> queue of orders at that price (oldest first)
    bids: dict[int, deque[Order]] = field(default_factory=dict)
    asks: dict[int, deque[Order]] = field(default_factory=dict)
    # order_id -> Order, so we can find and cancel orders quickly
    orders: dict[int, Order] = field(default_factory=dict)
    # a log of everything that happened, useful later for detecting manipulation
    events: list[dict] = field(default_factory=list)
    _ids: count = field(default_factory=lambda: count(1), repr=False)

    # ------------------------------------------------------------------
    # Looking at the book
    # ------------------------------------------------------------------
    def best_bid(self) -> int | None:
        """Highest price someone is willing to pay, or None if no bids."""
        return max(self.bids) if self.bids else None

    def best_ask(self) -> int | None:
        """Lowest price someone is willing to sell at, or None if no asks."""
        return min(self.asks) if self.asks else None

    def mid_price(self) -> float | None:
        """Halfway between best bid and best ask."""
        bid, ask = self.best_bid(), self.best_ask()
        if bid is None or ask is None:
            return None
        return (bid + ask) / 2

    def spread(self) -> int | None:
        bid, ask = self.best_bid(), self.best_ask()
        if bid is None or ask is None:
            return None
        return ask - bid

    def depth(self, levels: int = 5) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        """
        Total waiting quantity at the best `levels` prices on each side.

        Returns (bid_levels, ask_levels), each a list of (price, total_qty),
        best price first.
        """
        bid_prices = sorted(self.bids, reverse=True)[:levels]
        ask_prices = sorted(self.asks)[:levels]
        bid_levels = [(p, sum(o.qty for o in self.bids[p])) for p in bid_prices]
        ask_levels = [(p, sum(o.qty for o in self.asks[p])) for p in ask_prices]
        return bid_levels, ask_levels

    def orders_of(self, owner: str) -> list[Order]:
        """All orders an agent currently has waiting in the book."""
        return [o for o in self.orders.values() if o.owner == owner]

    # ------------------------------------------------------------------
    # Changing the book
    # ------------------------------------------------------------------
    def limit_order(self, side: str, price: int, qty: int, owner: str, time: int = 0):
        """
        Place a limit order.

        Whatever can trade right away does. Any leftover quantity waits in
        the book. Returns (order_id or None, list_of_trades). The order_id
        is None if the whole order traded immediately.
        """
        self._check(side, qty)
        order = Order(next(self._ids), side, int(price), int(qty), owner, time)
        self.events.append(
            {"time": time, "type": "add", "order_id": order.order_id, "side": side,
             "price": order.price, "qty": order.qty, "owner": owner}
        )
        trades = self._match(order, limit_price=order.price)
        if order.qty > 0:  # leftover waits in the book
            book_side = self.bids if side == BUY else self.asks
            book_side.setdefault(order.price, deque()).append(order)
            self.orders[order.order_id] = order
            return order.order_id, trades
        return None, trades

    def market_order(self, side: str, qty: int, owner: str, time: int = 0) -> list[Trade]:
        """
        Buy or sell `qty` shares right now at the best available prices.
        Any quantity that cannot be filled (empty book) is simply dropped.
        """
        self._check(side, qty)
        order = Order(next(self._ids), side, 0, int(qty), owner, time)
        self.events.append(
            {"time": time, "type": "market", "order_id": order.order_id, "side": side,
             "price": None, "qty": order.qty, "owner": owner}
        )
        return self._match(order, limit_price=None)

    def cancel(self, order_id: int, time: int = 0) -> bool:
        """Remove a waiting order. Returns False if it no longer exists."""
        order = self.orders.pop(order_id, None)
        if order is None:
            return False
        book_side = self.bids if order.side == BUY else self.asks
        queue = book_side[order.price]
        queue.remove(order)
        if not queue:
            del book_side[order.price]
        self.events.append(
            {"time": time, "type": "cancel", "order_id": order_id, "side": order.side,
             "price": order.price, "qty": order.qty, "owner": order.owner}
        )
        return True

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _check(side: str, qty: int) -> None:
        if side not in (BUY, SELL):
            raise ValueError(f"side must be '{BUY}' or '{SELL}', got {side!r}")
        if qty <= 0:
            raise ValueError("qty must be positive")

    def _match(self, incoming: Order, limit_price: int | None) -> list[Trade]:
        """Trade `incoming` against the opposite side while prices cross."""
        trades: list[Trade] = []
        opposite = self.asks if incoming.side == BUY else self.bids

        while incoming.qty > 0 and opposite:
            # best price on the other side
            best = min(opposite) if incoming.side == BUY else max(opposite)
            # stop if the price is worse than the incoming order allows
            if limit_price is not None:
                if incoming.side == BUY and best > limit_price:
                    break
                if incoming.side == SELL and best < limit_price:
                    break

            queue = opposite[best]
            resting = queue[0]  # oldest order at this price trades first
            qty = min(incoming.qty, resting.qty)
            incoming.qty -= qty
            resting.qty -= qty

            buyer, seller = (
                (incoming.owner, resting.owner) if incoming.side == BUY
                else (resting.owner, incoming.owner)
            )
            trades.append(Trade(incoming.time, best, qty, buyer, seller, incoming.side))

            if resting.qty == 0:  # fully filled, remove it
                queue.popleft()
                del self.orders[resting.order_id]
                if not queue:
                    del opposite[best]
        return trades
