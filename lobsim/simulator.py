"""
The market simulator: runs agents step by step and records what happens.

How one time step works
-----------------------
1. The hidden "true value" of the stock (the fundamental) takes a small
   random step. Nobody sees it exactly; FundamentalTraders see a noisy version.
2. Every agent gets one turn, in a random order, to place or cancel orders.
3. We take a snapshot of the order book (best prices, sizes, volume, ...).

After `run()` you get three pandas DataFrames:

* `snapshots`  one row per time step (this is what you will plot and model)
* `trades`     one row per trade
* `events`     one row per order added, cancelled or sent to market
               (useful later for spotting manipulation such as spoofing)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .agents import Agent, FundamentalTrader, MarketMaker, NoiseTrader
from .orderbook import OrderBook, Trade

TICK = 0.01  # 1 tick = 1 cent. Prices inside the book are whole numbers of ticks.


class Market:
    def __init__(
        self,
        agents: list[Agent],
        start_price: int = 10_000,  # 10,000 ticks = $100.00
        fundamental_vol: float = 1.0,  # how much the true value moves per step, in ticks
        depth_levels: int = 5,
        seed: int | None = 0,
    ):
        names = [a.name for a in agents]
        if len(set(names)) != len(names):
            raise ValueError("every agent needs a unique name")

        self.agents = agents
        self._by_name = {a.name: a for a in agents}
        self.book = OrderBook()
        self.rng = np.random.default_rng(seed)
        self.t = 0
        self.fundamental = float(start_price)
        self.fundamental_vol = fundamental_vol
        self.last_price = float(start_price)
        self.depth_levels = depth_levels

        self._snapshots: list[dict] = []
        self._trades: list[Trade] = []
        self._step_volume = 0

    # ------------------------------------------------------------------
    # Agents call these instead of touching the book directly, so that
    # trades are recorded and everyone's cash and position stay correct.
    # ------------------------------------------------------------------
    def place_limit(self, agent: Agent, side: str, price: int, qty: int):
        order_id, trades = self.book.limit_order(side, price, qty, agent.name, self.t)
        self._settle(trades)
        return order_id

    def place_market(self, agent: Agent, side: str, qty: int):
        trades = self.book.market_order(side, qty, agent.name, self.t)
        self._settle(trades)
        return trades

    def cancel(self, order_id: int) -> bool:
        return self.book.cancel(order_id, self.t)

    def _settle(self, trades: list[Trade]) -> None:
        for tr in trades:
            self._trades.append(tr)
            self._step_volume += tr.qty
            self.last_price = float(tr.price)
            self._by_name[tr.buyer].on_trade(tr)
            if tr.seller != tr.buyer:
                self._by_name[tr.seller].on_trade(tr)

    # ------------------------------------------------------------------
    # Running the simulation
    # ------------------------------------------------------------------
    def step(self) -> None:
        self.t += 1
        self._step_volume = 0
        self.fundamental += self.rng.normal(0, self.fundamental_vol)
        for i in self.rng.permutation(len(self.agents)):
            self.agents[i].act(self)
        self._record()

    def run(self, steps: int) -> pd.DataFrame:
        for _ in range(steps):
            self.step()
        return self.snapshots

    def _record(self) -> None:
        bids, asks = self.book.depth(self.depth_levels)
        row = {
            "time": self.t,
            "fundamental": self.fundamental * TICK,
            "best_bid": _px(self.book.best_bid()),
            "best_ask": _px(self.book.best_ask()),
            "mid": _px(self.book.mid_price()),
            "spread": _px(self.book.spread()),
            "last_price": self.last_price * TICK,
            "volume": self._step_volume,
        }
        # level 1 = best price, level 2 = next best, and so on
        for i in range(self.depth_levels):
            row[f"bid_px_{i+1}"] = _px(bids[i][0]) if i < len(bids) else np.nan
            row[f"bid_qty_{i+1}"] = bids[i][1] if i < len(bids) else 0
            row[f"ask_px_{i+1}"] = _px(asks[i][0]) if i < len(asks) else np.nan
            row[f"ask_qty_{i+1}"] = asks[i][1] if i < len(asks) else 0
        self._snapshots.append(row)

    # ------------------------------------------------------------------
    # Results as DataFrames
    # ------------------------------------------------------------------
    @property
    def snapshots(self) -> pd.DataFrame:
        return pd.DataFrame(self._snapshots)

    @property
    def trades(self) -> pd.DataFrame:
        df = pd.DataFrame([t.__dict__ for t in self._trades])
        if not df.empty:
            df["price"] = df["price"] * TICK
        return df

    @property
    def events(self) -> pd.DataFrame:
        df = pd.DataFrame(self.book.events)
        if not df.empty:
            df["price"] = df["price"] * TICK
        return df


def _px(ticks):
    """Convert a price in ticks to dollars (None stays as NaN)."""
    return np.nan if ticks is None else ticks * TICK


def default_agents(n_noise: int = 20, n_fundamental: int = 8) -> list[Agent]:
    """A ready-made crowd of background traders."""
    agents: list[Agent] = [MarketMaker()]
    agents += [NoiseTrader(f"noise_{i}") for i in range(n_noise)]
    agents += [FundamentalTrader(f"fundamental_{i}") for i in range(n_fundamental)]
    return agents


def simulate(steps: int = 2000, seed: int | None = 0, extra_agents: list[Agent] | None = None,
             **market_kwargs) -> Market:
    """
    One-line way to run a market.

        market = simulate(steps=2000, seed=42)
        df = market.snapshots

    `extra_agents` lets you drop your own bots into the default crowd.
    """
    agents = default_agents() + list(extra_agents or [])
    market = Market(agents, seed=seed, **market_kwargs)
    market.run(steps)
    return market
