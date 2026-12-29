"""Single-instrument limit order book with integer ticks and price-time priority."""

from collections import OrderedDict
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
from typing import Literal

Queue = OrderedDict[str, int]
Levels = dict[int, Queue]


@dataclass(frozen=True)
class Trade:
    maker: str
    taker: str
    price: int
    quantity: int


class BookSide:
    """Store positive prices externally. A smaller signed key is always better."""

    def __init__(self, *, bids: bool) -> None:
        self.sign = -1 if bids else 1
        self.levels: Levels = {}

    def best(self) -> int:
        """Return the best price on a nonempty side."""
        raise NotImplementedError

    def open(self, price: int) -> Queue:
        """Create a queue for an absent price."""
        raise NotImplementedError

    def close(self, price: int) -> None:
        """Remove a price after its last order leaves."""
        raise NotImplementedError


class HeapSide(BookSide):
    """Keep one heap entry per indexed price, including buried stale prices."""

    def __init__(self, *, bids: bool) -> None:
        super().__init__(bids=bids)
        self.heap: list[int] = []
        self.indexed: set[int] = set()

    def best(self) -> int:
        return self.sign * self.heap[0]

    def open(self, price: int) -> Queue:
        # Reactivating a buried price reuses its key, never its old FIFO.
        if price not in self.indexed:
            heappush(self.heap, self.sign * price)
            self.indexed.add(price)
        queue = self.levels[price] = OrderedDict()
        return queue

    def close(self, price: int) -> None:
        del self.levels[price]
        # Avoid retaining an arbitrarily large heap after mass cancellation.
        if len(self.heap) > 2 * len(self.levels):
            self.heap = [self.sign * p for p in self.levels]
            heapify(self.heap)
            self.indexed = set(self.levels)
            return

        # Only the root has to be live between events. Each stale key leaves once.
        while self.heap and self.sign * self.heap[0] not in self.levels:
            self.indexed.remove(self.sign * heappop(self.heap))


class OrderBook:
    """One stream of adds and cancels. Treat the public state as read-only."""

    side_type = HeapSide

    def __init__(self) -> None:
        self._bid_side = self.side_type(bids=True)
        self._ask_side = self.side_type(bids=False)
        self.bids = self._bid_side.levels
        self.asks = self._ask_side.levels
        self.resting: dict[str, tuple[Levels, int]] = {}
        self.seen_ids: set[str] = set()

    def add(self, order_id: str, side: Literal["buy", "sell"], price: int,
            quantity: int) -> list[Trade]:
        """Match immediately at maker prices and queue any unfilled remainder."""
        if not order_id or order_id in self.seen_ids:
            raise ValueError("Order IDs must be nonempty and unique")
        if (side not in ("buy", "sell") or type(price) is not int
                or type(quantity) is not int or min(price, quantity) <= 0):
            raise ValueError("Supply a valid side and positive integer ticks and quantity")
        self.seen_ids.add(order_id)

        buying = side == "buy"
        if buying:
            own, other = self._bid_side, self._ask_side
        else:
            own, other = self._ask_side, self._bid_side

        trades = []
        while quantity and other.levels:
            maker_price = other.best()
            if (buying and maker_price > price) or (not buying and maker_price < price):
                break
            queue = other.levels[maker_price]
            while quantity and queue:
                maker = next(iter(queue))
                available = queue[maker]
                filled = min(quantity, available)
                trades.append(Trade(maker, order_id, maker_price, filled))
                quantity -= filled
                if filled == available:
                    del queue[maker]
                    del self.resting[maker]
                else:
                    queue[maker] = available - filled  # Updating preserves FIFO.
            if not queue:
                other.close(maker_price)

        if quantity:
            queue = own.levels.get(price)
            if queue is None:
                queue = own.open(price)
            queue[order_id] = quantity
            self.resting[order_id] = (own.levels, price)
        return trades

    def cancel(self, order_id: str) -> int:
        """Cancel the unfilled quantity, returning zero for an inactive ID."""
        entry = self.resting.pop(order_id, None)
        if entry is None:
            return 0
        levels, price = entry
        queue = levels[price]
        quantity = queue.pop(order_id)
        if not queue:
            side = self._bid_side if levels is self.bids else self._ask_side
            side.close(price)
        return quantity
