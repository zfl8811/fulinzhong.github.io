# Limit order book simulator

This Python model matches limit orders at the resting order’s price. Prices are integer ticks. Within a price level, an earlier order fills first and a partially filled order keeps its queue position.

## Run the examples

From this directory, run `python -m unittest -v` with Python 3.9 or later. The three tests use synthetic orders to check price priority, queue position after a partial fill, and the remaining quantity after cancellation. One example sends a buy order through two offers at the same price, then checks which order fills first on the next trade.

## Implementation trade-off

An ordered queue at each price level makes the matching rules easy to inspect. Each incoming order sorts the opposing price levels, which costs O(L log L) for L distinct levels before any fills are processed. The tests verify matching behaviour on the supplied cases. They do not measure exchange latency or execution quality on market data.
