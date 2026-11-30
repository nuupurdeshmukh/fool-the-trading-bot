"""Basic checks that the order book and simulator behave correctly. Run: pytest"""

import numpy as np

from lobsim import BUY, SELL, OrderBook, simulate


def test_resting_orders_and_best_prices():
    book = OrderBook()
    book.limit_order(BUY, 99, 10, "a")
    book.limit_order(BUY, 98, 5, "a")
    book.limit_order(SELL, 101, 7, "b")
    assert book.best_bid() == 99
    assert book.best_ask() == 101
    assert book.spread() == 2
    assert book.mid_price() == 100
    bids, asks = book.depth(5)
    assert bids == [(99, 10), (98, 5)]
    assert asks == [(101, 7)]


def test_crossing_limit_order_trades_at_resting_price():
    book = OrderBook()
    book.limit_order(SELL, 101, 5, "seller")
    order_id, trades = book.limit_order(BUY, 103, 8, "buyer")
    assert [(t.price, t.qty) for t in trades] == [(101, 5)]
    # 3 shares left over rest as a bid at 103
    assert order_id is not None
    assert book.best_bid() == 103 and book.best_ask() is None


def test_price_time_priority():
    book = OrderBook()
    book.limit_order(SELL, 100, 5, "first")
    book.limit_order(SELL, 100, 5, "second")
    book.limit_order(SELL, 99, 5, "cheapest")
    trades = book.market_order(BUY, 8, "buyer")
    assert [(t.seller, t.qty) for t in trades] == [("cheapest", 5), ("first", 3)]


def test_cancel_removes_order():
    book = OrderBook()
    oid, _ = book.limit_order(BUY, 99, 10, "a")
    assert book.cancel(oid)
    assert book.best_bid() is None
    assert not book.cancel(oid)  # already gone
    assert [e["type"] for e in book.events] == ["add", "cancel"]


def test_simulation_runs_and_conserves_shares():
    market = simulate(steps=300, seed=1)
    df = market.snapshots
    assert len(df) == 300
    assert df["mid"].notna().all()
    assert (df["spread"] > 0).all()  # book never crossed
    # every share bought was sold by someone
    assert sum(a.position for a in market.agents) == 0
    assert np.isclose(sum(a.cash for a in market.agents), 0)


def test_same_seed_same_result():
    a = simulate(steps=200, seed=7).snapshots
    b = simulate(steps=200, seed=7).snapshots
    assert a.equals(b)
