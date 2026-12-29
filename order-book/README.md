# A price–time priority limit order book in Python

How much work should a matching engine do when an order never crosses the spread? The [original implementation](baseline.py) sorts every opposing price before checking the best one. This project compares four ways to maintain that price incrementally, with the original engine as a behavioural reference.

On a synthetic mixed stream with **1,024 levels per side**, the default heap processed **747,582 events/s** against **11,485** for the original. At eight levels the difference was small. When each buy consumed the entire ask book and the book was then rebuilt, the original won.

![Throughput multipliers for four price indexes and seven synthetic workloads](results/speedup.svg)

## Try a trade

Run the following from the directory containing [order_book.py](order_book.py). The default engine uses only the Python standard library.

```python
from order_book import OrderBook, Trade

book = OrderBook()
book.add("A", "sell", 101, 3)
book.add("B", "sell", 101, 5)
book.add("C", "sell", 102, 2)

assert book.add("X", "buy", 102, 6) == [
    Trade("A", "X", 101, 3),
    Trade("B", "X", 101, 3),
]
assert book.cancel("B") == 2
assert book.add("Y", "buy", 102, 1) == [Trade("C", "Y", 102, 1)]
```

A buyer willing to pay 102 trades at the resting price of 101. A arrives first. B retains its position after a partial fill until its remaining two units are cancelled.

- `add(order_id, side, price, quantity)` returns trades in execution order. Supply a nonempty string ID, `"buy"` or `"sell"`, and positive integer ticks and units. An unfilled remainder rests at the submitted limit.
- `cancel(order_id)` returns the unfilled quantity removed, or zero for an inactive ID. An accepted ID stays reserved after a fill or cancellation. A failed validation leaves the book unchanged.
- Arrival order is the order of method calls. Treat `bids`, `asks`, `resting` and `seen_ids` as read-only. Use a new instance for each instrument and session.

## Reproduce the experiment

The recorded run used CPython 3.13.5 on Linux x86-64. From this directory, run the following commands in a Python environment.

```bash
python -m pip install -r requirements-benchmark.txt
python -m unittest -v
python benchmark.py --out run --seed 1729 --events 12000 --repeats 7
python report.py run --svg
```

The reference run added `--pin 2` to the benchmark command to restrict execution to logical CPU 2. Use this option on Linux if that CPU is available. To run offline without SortedContainers, use `python benchmark.py --stdlib`. The optional mapping test is skipped when the package is absent. Run `python report.py results` to check the published timings and recompute every summary row without running a new benchmark.

## What changed

Each price owns an `OrderedDict` of order IDs and remaining quantities. Updating the first order in place preserves FIFO. A second dictionary points each live ID to its side and price, so cancelling a middle order requires no queue scan. All four alternatives share one matching loop.

| Price index | Best price | Add a new level | Remove a level | When to use it |
|---|---|---|---|---|
| Original dictionary | Sort all L keys on each add, worst case O(L log L) | Expected O(1) | Expected O(1) | Small books or frequent full sweeps |
| **Bounded lazy heap** | O(1) | O(log L) or reuse an indexed key | Amortised O(log L) | Best-price matching with frequent price reuse |
| Indexed binary heap | O(1) | O(log L) | O(log L) heap repair | Eager removal without deferred cleanup |
| Bisected list | O(1) at the end | O(L) shifts | O(L) arbitrary, amortised O(1) at the best | Modest depth and cheap end pops |
| SortedDict 2.4.0 | Endpoint lookup via `peekitem` | Approximately O(log L) | Approximately O(log L) | Ordered iteration and price-range queries |

Here L is the number of live prices on the relevant side. Costs describe index operations under usual average-case hashing assumptions. Python sorting can exploit partially sorted input. SortedDict uses a segmented sorted list with a hash table. Its update estimates are approximate, unlike the logarithmic worst-case bound of a balanced search tree. The experiment uses the actual SortedDict implementation.

### Why the default heap stays bounded

Asks use positive keys and bids use negative keys. Each side keeps a set of indexed prices. Closing a buried price removes its queue immediately. Reopening it creates a fresh queue and reuses its heap key. A close removes any inactive roots before the next best-price lookup. If the heap grows beyond twice the live price count, the engine rebuilds it from live prices.

After each event, a nonempty heap has a live root, each indexed price appears once, and there are at most **2L heap entries**. An individual close can expose many stale roots or trigger a rebuild. The indexed heap avoids that burst by recording each key's array position and repairing the heap on deletion.

With F fills, D depleted levels and I equal to one if a new resting level opens, the default matching cost is amortised **O(1 + F + (D + I) log(L + 2))** using the maximum side depth over the sequence. Appending to an existing queue without a fill is expected O(1). The book retains O(N + L + U) logical entries for N live orders and U accepted IDs. The session-wide ID policy can dominate memory even when the book is empty.

## Measurements

An event is one add or one cancel, regardless of how many fills it generates. Rates use the median batch wall time across seven measured replays of the same stream. Speedup divides original median time by heap median time before rounding.

| Synthetic workload | Initial levels per side | Events | Original events/s | Heap events/s | Heap speedup |
|---|---:|---:|---:|---:|---:|
| Mixed | 8 | 12,000 | 804,695 | 841,864 | 1.05× |
| Mixed | 128 | 12,000 | 183,719 | 859,002 | 4.68× |
| Mixed | 1,024 | 12,000 | 11,485 | 747,582 | 65.09× |
| Random flow | Empty | 12,000 | 378,074 | 581,032 | 1.54× |
| Passive | 1,024 | 12,000 | 18,319 | 1,991,188 | 108.69× |
| Level churn | 1,024 | 12,000 | 15,007 | 1,021,216 | 68.05× |
| Sweep + refill | 1,024 asks only | 11,275 | 464,183 | 325,645 | 0.70× |

**Interpretation.** In the deep mixed case, 2,421 fills occurred across 12,000 calls. Most calls had little matching work, so repeatedly sorting 1,024 prices was expensive. The passive case had zero fills. It isolates that cost and gives the largest ratio. The bisected list narrowly led the random-flow case. In the sweep case, a single sort serves 1,024 fills and the original can refill against an empty bid book. Every maintained index pays for deletions and reinsertion. At eight levels the heap's small advantage is comparable to run-to-run variation.

### Replay design

- **Mixed** starts with one unit at each price on both sides. Each pair of calls is sampled from passive add/cancel (40%), a one-unit trade at the best price followed by replenishment (40%), or cancellation and replacement at a random rank (20%). The passive and churn cases isolate the first and third patterns.
- **Random flow** starts empty. Adds have equally likely sides, prices within 64 ticks of 100,000 and quantities from 1 to 20. Roughly 20% of events attempt to cancel one of the last 100 submissions, including inactive IDs. This stream produced 7,063 fills and 694 successful cancels.
- **Sweep + refill** runs 11 complete cycles. Each buys 1,024 units across 1,024 asks and refills those levels in shuffled order. Counts include refill calls. The benchmark rounds down to whole cycles.
- **Controls** use a fixed seed per case and identical event tuples across engines. Each measured replay starts with a fresh book. One warm-up per engine precedes seven rounds with shuffled engine order. The timer uses `perf_counter_ns` around replay only, including dispatch and trade creation. Data generation, setup, explicit garbage collection, result validation and file writes occur outside the timer. Automatic garbage collection stays enabled.

These are single-threaded, in-memory measurements from one environment reporting an Intel Xeon Platinum 8573C. Each workload uses one synthetic stream. Repetitions measure timing variation on that stream. Results do not estimate exchange latency, tail latency, fill probabilities or strategy returns. No market feed, network, persistence, risk checks, order amendments or concurrent access are modelled.

## Correctness and evidence

The [original engine](https://github.com/zfl8811/fulinzhong.github.io/blob/c196925bfae73bf59ec3c585396a3b5721f786d3/order-book/order_book.py) is preserved byte-for-byte as [baseline.py](baseline.py). The [three original tests](test_order_book.py) are unchanged. The [expanded suite](test_correctness.py) covers both sides, partial fills, cancellation, invalid inputs, large integer ticks, stale roots, repeated price reuse and heap compaction.

Each alternative replays four seeded 1,000-event streams. After **every event**, the tests compare the exact sequence of trades or cancellation result, queues, remaining quantities, live lookup entries and reserved IDs with the original. Independent checks verify uncrossed quotes, index consistency and quantity conservation. Each executed unit consumes one unit on each side.

```text
submitted units = 2 × executed units + cancelled units + resting units
```

Before timing each workload, the benchmark checks every event result and the complete final state against the reference. The saved full run passed **17 tests with no skips**.

| Evidence | Files |
|---|---|
| Matching and price indexes | [Default engine](order_book.py) · [Alternatives](alternatives.py) |
| Workload generator and checks | [Benchmark](benchmark.py) · [Comparison helpers](verification.py) · [Results audit](report.py) |
| Measured data | [245 raw times](results/raw.csv) · [Medians and median absolute deviations](results/summary.csv) · [Environment, seeds and input hashes](results/run.json) |
| Execution logs | [Original tests](results/original-tests.txt) · [Full tests](results/tests.txt) · [Benchmark preflight](results/benchmark.log) |
