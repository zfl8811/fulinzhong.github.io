"""Behavioural regression, adversarial index tests and seeded differential replay."""

import importlib.util
import random
import unittest

import baseline
from alternatives import IndexedSide, ListSide
from order_book import HeapSide, OrderBook, Trade
from verification import ENGINES, apply, state


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.book = OrderBook()

    def test_bid_fifo_after_middle_cancel_and_partial_fill(self):
        for oid in ("a", "b", "c"):
            self.book.add(oid, "buy", 100, 4)
        self.assertEqual(self.book.cancel("b"), 4)
        self.assertEqual(self.book.add("x", "sell", 99, 3), [Trade("a", "x", 100, 3)])
        self.book.add("d", "buy", 100, 1)
        self.assertEqual(self.book.add("y", "sell", 99, 6), [
            Trade("a", "y", 100, 1), Trade("c", "y", 100, 4), Trade("d", "y", 100, 1)
        ])
        self.assertFalse(self.book.bids)

    def test_price_improvement_limit_and_residual(self):
        for p in (102, 99, 100, 101):
            self.book.add(str(p), "sell", p, 2)
        self.assertEqual(self.book.add("x", "buy", 101, 8),
                         [Trade(str(p), "x", p, 2) for p in (99, 100, 101)])
        self.assertEqual(self.book.cancel("x"), 2)
        self.assertEqual(self.book.cancel("102"), 2)

    def test_no_cross_then_exact_touch(self):
        self.book.add("b", "buy", 99, 2)
        self.assertEqual(self.book.add("a", "sell", 100, 3), [])
        self.assertEqual(self.book.add("s", "sell", 99, 2), [Trade("b", "s", 99, 2)])
        self.assertEqual(self.book.cancel("a"), 3)

    def test_cancel_unknown_partial_and_inactive(self):
        self.assertEqual(self.book.cancel("a"), 0)
        self.book.add("a", "sell", 8, 7)
        self.book.add("x", "buy", 9, 3)
        self.assertEqual(self.book.cancel("a"), 4)
        self.assertEqual(self.book.cancel("a"), 0)
        self.assertEqual(self.book.cancel("x"), 0)
        self.assertFalse(self.book.resting)

    def test_duplicate_ids_at_all_lifecycle_stages(self):
        self.book.add("a", "sell", 100, 1)
        self.book.add("b", "buy", 100, 1)
        self.book.add("c", "buy", 99, 1)
        self.book.add("d", "sell", 102, 1)
        self.book.cancel("d")
        before = state(self.book)
        for oid in ("a", "b", "c", "d"):
            with self.assertRaises(ValueError):
                self.book.add(oid, "sell", 99, 1)
            self.assertEqual(state(self.book), before)

    def test_invalid_inputs_are_atomic_and_do_not_reserve_id(self):
        self.book.add("maker", "sell", 1, 10)
        before = state(self.book)
        cases = [("", "buy", 1, 1), ("x", "bid", 1, 1)]
        for bad in (0, -1, 1.0, True, False, "1", None):
            cases.extend([("x", "buy", bad, 1), ("x", "buy", 1, bad)])
        for args in cases:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.book.add(*args)
            self.assertEqual(state(self.book), before)
        self.assertEqual(self.book.add("x", "buy", 1, 1), [Trade("maker", "x", 1, 1)])

    def test_large_integer_ticks_are_exact(self):
        p = 2**60
        self.book.add("a", "sell", p + 1, 1)
        self.assertEqual(self.book.add("b", "buy", p, 1), [])
        self.assertEqual(self.book.add("c", "sell", p, 1), [Trade("b", "c", p, 1)])


class HeapTests(unittest.TestCase):
    def test_buried_price_reopens_without_duplicate_or_revived_order(self):
        book = OrderBook()
        book.add("top", "sell", 1, 1)
        for i in range(500):
            book.add(str(i), "sell", 2, 1)
            self.assertEqual(book.cancel(str(i)), 1)
        book.add("fresh", "sell", 2, 3)
        self.assertEqual(len(book._ask_side.heap), 2)
        self.assertEqual(book.add("t", "buy", 2, 4),
                         [Trade("top", "t", 1, 1), Trade("fresh", "t", 2, 3)])
        self.assertFalse(book._ask_side.heap)

    def test_mass_cancellation_bounds_index_on_both_sides(self):
        for side, sign in (("buy", -1), ("sell", 1)):
            book = OrderBook()
            index = book._bid_side if side == "buy" else book._ask_side
            for i in range(256):
                book.add(str(i), side, 1000 + sign * i, 1)
            for i in reversed(range(256)):
                self.assertEqual(book.cancel(str(i)), 1)
                self.assertLessEqual(len(index.heap), 2 * i)
                if i:
                    self.assertEqual(index.best(), 1000)
            self.assertFalse(index.indexed)

    def test_one_fill_exposes_many_stale_prices(self):
        book = OrderBook()
        for p in range(1, 101):
            book.add(str(p), "buy", p, 1)
        for p in range(51, 100):
            book.cancel(str(p))
        self.assertEqual(book.add("x", "sell", 1, 2),
                         [Trade("100", "x", 100, 1), Trade("50", "x", 50, 1)])
        self.assertEqual(book._bid_side.best(), 49)


class DifferentialTests(unittest.TestCase):
    def check_invariants(self, book):
        if book.bids and book.asks:
            self.assertLess(max(book.bids), min(book.asks))
        live = set()
        for side in (book._bid_side, book._ask_side):
            levels = side.levels
            if levels:
                self.assertEqual(side.best(), (max if side.sign < 0 else min)(levels))
            if isinstance(side, (HeapSide, IndexedSide)):
                h = side.heap
                self.assertTrue(all(h[(i - 1) // 2] <= h[i] for i in range(1, len(h))))
                self.assertEqual(len(h), len(set(h)))
                if isinstance(side, HeapSide):
                    self.assertLessEqual(len(h), 2 * len(levels))
                    self.assertEqual({side.sign * p for p in h}, side.indexed)
                    self.assertTrue(levels.keys() <= side.indexed)
                else:
                    self.assertEqual(side.positions, {p: i for i, p in enumerate(h)})
                    self.assertEqual(set(h), {side.sign * p for p in levels})
            elif isinstance(side, ListSide):
                self.assertEqual(side.keys, sorted(-side.sign * p for p in levels))
            for p, queue in levels.items():
                self.assertTrue(queue)
                for oid, qty in queue.items():
                    self.assertGreater(qty, 0)
                    self.assertNotIn(oid, live)
                    live.add(oid)
                    self.assertIs(book.resting[oid][0], levels)
                    self.assertEqual(book.resting[oid][1], p)
        self.assertEqual(live, book.resting.keys())
        self.assertTrue(live <= book.seen_ids)

    def differential(self, engine):
        for seed in (7, 42, 1729, 9001):
            rng = random.Random(seed)
            ref, book = baseline.OrderBook(), engine()
            submitted = executed = cancelled = 0
            for i in range(1000):
                if ref.resting and rng.random() < 0.30:
                    oid = rng.choice(list(ref.resting)) if rng.random() < 0.9 else "missing"
                    event = (oid,)
                else:
                    event = (str(i), rng.choice(("buy", "sell")),
                             rng.randint(75, 125), rng.randint(1, 25))
                    submitted += event[3]
                result = apply(book, event)
                context = (seed, i, event)
                self.assertEqual(result, apply(ref, event), context)
                self.assertEqual(state(book), state(ref), context)
                self.check_invariants(book)
                if isinstance(result, int):
                    cancelled += result
                else:
                    executed += sum(t[3] for t in result)
                outstanding = sum(sum(q.values()) for s in (book.bids, book.asks)
                                  for q in s.values())
                self.assertEqual(submitted, 2 * executed + cancelled + outstanding, context)

    def test_heap(self):
        self.differential(ENGINES["heap"])

    def test_indexed(self):
        self.differential(ENGINES["indexed"])

    def test_bisect(self):
        self.differential(ENGINES["bisect"])

    @unittest.skipUnless(importlib.util.find_spec("sortedcontainers"), "optional SortedDict")
    def test_sortedmap(self):
        self.differential(ENGINES["sortedmap"])


if __name__ == "__main__":
    unittest.main()
