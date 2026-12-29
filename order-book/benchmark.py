"""Deterministic, paired order-book replays. All times are batch wall times."""

import argparse
import csv
import gc
import hashlib
import json
import os
import platform
import random
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from verification import ENGINES, apply, state

MID = 100_000
SIDES = ("buy", "sell")


def stream(scenario, depth, count, seed):
    """Use four-field add tuples and one-field cancel tuples. No live book calls."""
    rng = random.Random(seed)
    setup, events = [], []
    ids = iter(map(str, range(2 * depth + count + 1)))
    if scenario == "flow":
        previous = []
        for _ in range(count):
            if previous and rng.random() < 0.2:
                events.append((rng.choice(previous[-100:]),))
            else:
                oid = next(ids)
                previous.append(oid)
                events.append((oid, rng.choice(SIDES), MID + rng.randint(-64, 64),
                               rng.randint(1, 20)))
        return setup, events

    # Rank 0 is the best price. Shuffle insertion to avoid sorted input bias.
    active = {}
    ranks = list(range(depth))
    for side in (("sell",) if scenario == "sweep" else SIDES):
        rng.shuffle(ranks)
        for rank in ranks:
            price = MID + (rank + 1) * (1 if side == "sell" else -1)
            order = (next(ids), side, price, 1)
            active[side, rank] = order
            setup.append(order)

    if scenario == "sweep":
        # Isolate full-book consumption and refill with the opposite side empty.
        for _ in range(max(1, count // (depth + 1))):
            events.append((next(ids), "buy", MID + depth, depth))
            rng.shuffle(ranks)
            events.extend((next(ids), "sell", MID + i + 1, 1) for i in ranks)
        return setup, events

    for _ in range(count // 2):
        action = scenario
        if scenario == "mixed":
            action = rng.choice(("passive", "passive", "take", "take", "churn"))
        side = rng.choice(SIDES)
        rank = 0 if action == "take" else rng.randrange(depth)
        maker, _, price, _ = active[side, rank]
        if action == "passive":
            oid = next(ids)
            events.extend(((oid, side, price, 1), (oid,)))
        else:
            if action == "take":
                opposite = "sell" if side == "buy" else "buy"
                events.append((next(ids), opposite, price, 1))
            else:
                events.append((maker,))
            replacement = (next(ids), side, price, 1)
            events.append(replacement)
            active[side, rank] = replacement
    return setup, events


def replay(book, events):
    add, cancel = book.add, book.cancel
    for event in events:
        if len(event) == 1:
            cancel(event[0])
        else:
            add(*event)


def preflight(engines, setup, events):
    reference = ENGINES["baseline"]()
    replay(reference, setup)
    expected = [apply(reference, e) for e in events]
    final = state(reference)
    for name in engines:
        if name == "baseline":
            continue
        book = ENGINES[name]()
        replay(book, setup)
        for i, (event, want) in enumerate(zip(events, expected)):
            if apply(book, event) != want:
                raise AssertionError(f"{name}: mismatch at {i} on {event}")
        if state(book) != final:
            raise AssertionError(f"{name}: final state differs")
    return {
        "fills": sum(len(r) for r in expected if isinstance(r, tuple)),
        "executed_qty": sum(t[3] for r in expected if isinstance(r, tuple) for t in r),
        "cancel_hits": sum(isinstance(r, int) and r > 0 for r in expected),
        "cancels": sum(len(e) == 1 for e in events),
        "event_sha256": hashlib.sha256(json.dumps([setup, events]).encode()).hexdigest(),
    }


def measure(engine, setup, events):
    book = engine()
    replay(book, setup)
    gc.collect()
    start = perf_counter_ns()
    replay(book, events)
    return perf_counter_ns() - start


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows):
    groups = {}
    for row in rows:
        key = row["scenario"], int(row["depth"]), int(row["events"])
        groups.setdefault(key, {}).setdefault(row["engine"], []).append(int(row["ns"]))
    for (scenario, depth, n), times in groups.items():
        base = median(times["baseline"])
        for name, samples in times.items():
            elapsed = median(samples)
            mad = median(abs(t - elapsed) for t in samples)
            yield dict(scenario=scenario, depth=depth, events=n, engine=name,
                       runs=len(samples), median_ns=elapsed, mad_ns=mad,
                       ns_per_event=round(elapsed / n, 2),
                       events_per_s=round(n * 1e9 / elapsed),
                       speedup=round(base / elapsed, 3))


def environment():
    cpu = platform.processor() or platform.machine()
    info = Path("/proc/cpuinfo")
    if info.exists():
        for line in info.read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    return dict(python=sys.version, implementation=platform.python_implementation(),
                platform=platform.platform(), cpu=cpu, gc_enabled=gc.isenabled(),
                affinity=sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("run"))
    parser.add_argument("--events", type=int, default=12000, help="target batch size")
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--seed", type=int, default=1729)
    parser.add_argument("--stdlib", action="store_true", help="omit SortedDict")
    parser.add_argument("--pin", type=int, help="Linux CPU number")
    args = parser.parse_args()
    if args.events < 1025 or args.repeats < 1:
        parser.error("use at least 1025 events and one repeat")
    if args.pin is not None:
        os.sched_setaffinity(0, {args.pin})
    engines = list(ENGINES)
    metadata = environment()
    if args.stdlib:
        engines.remove("sortedmap")
    else:
        import sortedcontainers
        metadata["sortedcontainers"] = sortedcontainers.__version__
    metadata.update(seed=args.seed, repeats=args.repeats, target_events=args.events,
                    warmups=1, engines=engines, cases=[])
    args.out.mkdir(parents=True, exist_ok=True)
    cases = [("mixed", d) for d in (8, 128, 1024)]
    cases += [("flow", 0), ("passive", 1024), ("churn", 1024), ("sweep", 1024)]
    rows = []
    for i, (scenario, depth) in enumerate(cases):
        seed = args.seed + i
        setup, events = stream(scenario, depth, args.events, seed)
        counts = preflight(engines, setup, events)
        metadata["cases"].append(dict(scenario=scenario, depth=depth, seed=seed,
                                      events=len(events), setup=len(setup), **counts))
        print(f"{scenario:8} {depth:4} | {len(events)} events, {counts['fills']} fills,"
              " parity verified", flush=True)
        for name in engines:
            measure(ENGINES[name], setup, events)
        rng = random.Random(seed + 1000)
        for iteration in range(1, args.repeats + 1):
            for position, name in enumerate(rng.sample(engines, len(engines)), 1):
                elapsed = measure(ENGINES[name], setup, events)
                rows.append(dict(scenario=scenario, depth=depth, events=len(events),
                                 engine=name, repeat=iteration, position=position, ns=elapsed))
        write_csv(args.out / "raw.csv", rows)
    write_csv(args.out / "summary.csv", list(summarize(rows)))
    (args.out / "run.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(f"Results written to {args.out}")


if __name__ == "__main__":
    main()
