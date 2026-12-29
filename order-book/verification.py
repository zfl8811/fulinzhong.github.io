"""Untimed comparisons, shared by differential tests and benchmark preflights."""

import baseline
from alternatives import IndexedBook, ListBook, SortedMapBook
from order_book import OrderBook

ENGINES = {
    "baseline": baseline.OrderBook,
    "heap": OrderBook,
    "indexed": IndexedBook,
    "bisect": ListBook,
    "sortedmap": SortedMapBook,
}


def apply(book, event):
    """Return a comparable result across modules with separate Trade classes."""
    if len(event) == 1:
        return book.cancel(event[0])
    return tuple((t.maker, t.taker, t.price, t.quantity) for t in book.add(*event))


def state(book):
    """Ignore price dictionary insertion order. Preserve FIFO order at each price."""
    def queues(side):
        return {price: tuple(level.items()) for price, level in side.items()}

    resting = {}
    for oid, (side, price) in book.resting.items():
        if side is not book.bids and side is not book.asks:
            raise AssertionError("Unrecognised side in resting index")
        resting[oid] = (side is book.bids, price)
    return queues(book.bids), queues(book.asks), resting, frozenset(book.seen_ids)
