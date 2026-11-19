import unittest

from order_book import OrderBook, Trade


class MatchingTests(unittest.TestCase):
    def test_buy_sweeps_best_price_then_fifo_and_preserves_partial_order(self):
        book = OrderBook()
        book.add('worse', 'sell', 102, 4)
        book.add('first', 'sell', 101, 3)
        book.add('second', 'sell', 101, 5)
        self.assertEqual(book.add('buyer', 'buy', 102, 6), [
            Trade('first', 'buyer', 101, 3), Trade('second', 'buyer', 101, 3),
        ])
        self.assertEqual(book.add('another', 'buy', 102, 3), [
            Trade('second', 'another', 101, 2), Trade('worse', 'another', 102, 1),
        ])
        self.assertEqual(book.cancel('worse'), 3)

    def test_sell_sweeps_highest_bid_and_rests_remaining_quantity(self):
        book = OrderBook()
        book.add('low', 'buy', 99, 4)
        book.add('high', 'buy', 101, 4)
        self.assertEqual(book.add('seller', 'sell', 100, 6), [Trade('high', 'seller', 101, 4)])
        self.assertEqual(book.cancel('seller'), 2)
        self.assertEqual(book.cancel('low'), 4)

    def test_cancelled_order_cannot_match_or_be_reused(self):
        book = OrderBook()
        book.add('ask', 'sell', 100, 1)
        self.assertEqual(book.cancel('ask'), 1)
        self.assertEqual(book.cancel('ask'), 0)
        self.assertEqual(book.add('bid', 'buy', 100, 1), [])
        with self.assertRaises(ValueError):
            book.add('ask', 'sell', 100, 1)


if __name__ == '__main__':
    unittest.main()
