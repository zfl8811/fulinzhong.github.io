"""Interchangeable price indexes for the same matching loop."""

from bisect import bisect_left, insort
from collections import OrderedDict

from order_book import BookSide, OrderBook, Queue


class ListSide(BookSide):
    """Keep the best key at the end for cheap sweeps."""

    def __init__(self, *, bids: bool) -> None:
        super().__init__(bids=bids)
        self.keys: list[int] = []

    def best(self) -> int:
        return -self.sign * self.keys[-1]

    def open(self, price: int) -> Queue:
        insort(self.keys, -self.sign * price)
        queue = self.levels[price] = OrderedDict()
        return queue

    def close(self, price: int) -> None:
        del self.levels[price]
        key = -self.sign * price
        if self.keys[-1] == key:
            self.keys.pop()
        else:
            self.keys.pop(bisect_left(self.keys, key))


class ListBook(OrderBook):
    side_type = ListSide


class SortedMapSide(BookSide):
    """Use an ordered mapping directly, without a second price index."""

    def __init__(self, *, bids: bool) -> None:
        from sortedcontainers import SortedDict

        super().__init__(bids=bids)
        self.levels = SortedDict()
        self.endpoint = -1 if bids else 0

    def best(self) -> int:
        return self.levels.peekitem(self.endpoint)[0]

    def open(self, price: int) -> Queue:
        queue = self.levels[price] = OrderedDict()
        return queue

    def close(self, price: int) -> None:
        del self.levels[price]


class SortedMapBook(OrderBook):
    side_type = SortedMapSide


class IndexedSide(BookSide):
    """Binary heap with a reverse index for eager arbitrary deletion."""

    def __init__(self, *, bids: bool) -> None:
        super().__init__(bids=bids)
        self.heap: list[int] = []
        self.positions: dict[int, int] = {}

    def best(self) -> int:
        return self.sign * self.heap[0]

    def _swap(self, i: int, j: int) -> None:
        h = self.heap
        h[i], h[j] = h[j], h[i]
        self.positions[h[i]], self.positions[h[j]] = i, j

    def _repair(self, i: int) -> None:
        # A replacement key can violate the invariant in only one direction.
        h = self.heap
        if i and h[i] < h[(i - 1) // 2]:
            while i and h[i] < h[(i - 1) // 2]:
                parent = (i - 1) // 2
                self._swap(i, parent)
                i = parent
            return
        while 2 * i + 1 < len(h):
            child = 2 * i + 1
            if child + 1 < len(h) and h[child + 1] < h[child]:
                child += 1
            if h[i] <= h[child]:
                break
            self._swap(i, child)
            i = child

    def open(self, price: int) -> Queue:
        key = self.sign * price
        self.positions[key] = len(self.heap)
        self.heap.append(key)
        self._repair(len(self.heap) - 1)
        queue = self.levels[price] = OrderedDict()
        return queue

    def close(self, price: int) -> None:
        del self.levels[price]
        i = self.positions.pop(self.sign * price)
        last = self.heap.pop()
        if i < len(self.heap):
            self.heap[i] = last
            self.positions[last] = i
            self._repair(i)


class IndexedBook(OrderBook):
    side_type = IndexedSide
