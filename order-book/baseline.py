"""Limit order matching in integer ticks, with price-time priority."""

from collections import OrderedDict
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Trade:
    maker: str
    taker: str
    price: int
    quantity: int


class OrderBook:
    def __init__(self) -> None:
        self.bids: dict[int, OrderedDict[str, int]] = {}
        self.asks: dict[int, OrderedDict[str, int]] = {}
        self.resting: dict[str, tuple[dict[int, OrderedDict[str, int]], int]] = {}
        self.seen_ids: set[str] = set()

    def add(self, order_id: str, side: Literal['buy', 'sell'], price: int,
            quantity: int) -> list[Trade]:
        if not order_id or order_id in self.seen_ids:
            raise ValueError('Order IDs must be nonempty and unique')
        if side not in ('buy', 'sell') or type(price) is not int or type(quantity) is not int or min(price, quantity) <= 0:
            raise ValueError('Supply a valid side and positive integer ticks and quantity')
        self.seen_ids.add(order_id)
        buying = side == 'buy'
        own, other = (self.bids, self.asks) if buying else (self.asks, self.bids)
        prices = sorted(other, reverse=not buying)
        trades = []
        for resting_price in prices:
            if not quantity or (resting_price > price if buying else resting_price < price):
                break
            level = other[resting_price]
            while quantity and level:
                maker = next(iter(level))
                filled = min(quantity, level[maker])
                trades.append(Trade(maker, order_id, resting_price, filled))
                quantity -= filled
                level[maker] -= filled
                if level[maker] == 0:
                    del level[maker]
                    del self.resting[maker]
            if not level:
                del other[resting_price]
        if quantity:
            own.setdefault(price, OrderedDict())[order_id] = quantity
            self.resting[order_id] = (own, price)
        return trades

    def cancel(self, order_id: str) -> int:
        """Remove the unfilled quantity and return zero if no order is resting."""
        entry = self.resting.pop(order_id, None)
        if entry is None:
            return 0
        book, price = entry
        quantity = book[price].pop(order_id)
        if not book[price]:
            del book[price]
        return quantity
