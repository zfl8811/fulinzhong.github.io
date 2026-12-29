"""Audit saved samples and render a dependency-free SVG for the README."""

import argparse
import csv
import json
import math
from pathlib import Path
from xml.sax.saxutils import escape

from benchmark import summarize


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as src:
        return list(csv.DictReader(src))


def audit(directory):
    meta = json.loads((directory / "run.json").read_text())
    rows = read_csv(directory / "raw.csv")
    names = meta["engines"]
    rounds = meta["repeats"]
    cases = [(c["scenario"], c["depth"], c["events"]) for c in meta["cases"]]
    expected = {(s, d, n, r, engine) for s, d, n in cases
                for r in range(1, rounds + 1) for engine in names}
    positions = set()
    for row in rows:
        key = (row["scenario"], int(row["depth"]), int(row["events"]), int(row["repeat"]))
        position = int(row["position"])
        sample = (*key, row["engine"])
        if sample not in expected or int(row["ns"]) <= 0:
            raise ValueError(f"Invalid or repeated sample {row}")
        if not 1 <= position <= len(names) or (*key, position) in positions:
            raise ValueError(f"Invalid run order {row}")
        positions.add((*key, position))
        expected.remove(sample)
    if expected:
        raise ValueError("Missing samples")
    summary = list(summarize(rows))
    if [{k: str(v) for k, v in row.items()} for row in summary] != read_csv(directory / "summary.csv"):
        raise ValueError("Summary disagrees with raw measurements")
    print(f"Verified {len(rows)} timings and {len(summary)} summary rows.")
    return cases, names, summary


def render(cases, names, summary):
    labels = {"heap": "Heap", "indexed": "Indexed heap", "bisect": "Bisect list",
              "sortedmap": "SortedDict"}
    columns = [name for name in names if name != "baseline"]
    times = {(row["scenario"], row["depth"], row["engine"]): row["median_ns"]
             for row in summary}
    width, height = 322 + 160 * len(columns), 190 + 54 * len(cases)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
           f'width="{width}" height="{height}" role="img">',
           '<title>Throughput relative to the original sorting implementation</title>',
           '<rect width="100%" height="100%" fill="#f7fafc"/>',
           '<g font-family="Arial, sans-serif" fill="#163047">']

    def label(x, y, value, size=18, anchor="start", color="#163047", weight=400):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
                   f'font-weight="{weight}" fill="{color}">{escape(value)}</text>')

    label(26, 40, "Throughput relative to per-order sorting", 27, weight=700)
    label(26, 70, "Median batch times   /   1.00× = original   /   Higher is faster", 17,
          color="#455c70")
    label(26, 112, "Workload", 17, weight=700)
    label(268, 112, "Levels", 17, "end", weight=700)
    for j, name in enumerate(columns):
        label(366 + 160 * j, 112, labels[name], 17, "middle", weight=700)
    for i, (scenario, depth, _) in enumerate(cases):
        y = 126 + i * 54
        label(26, y + 31, {"sweep": "Sweep + refill", "flow": "Random flow"}.get(
            scenario, scenario.capitalize()))
        label(268, y + 31, f"{depth:,}" if depth else "Variable", 17, "end")
        for j, name in enumerate(columns):
            ratio = times[scenario, depth, "baseline"] / times[scenario, depth, name]
            strength = min(1.0, abs(math.log(max(ratio, 0.0001))) /
                           (math.log(100) if ratio >= 1 else math.log(3)))
            target = (8, 99, 95) if ratio >= 1 else (164, 58, 29)
            rgb = tuple(round(a + (b - a) * strength) for a, b in zip((235, 240, 244), target))
            color = "#ffffff" if sum(rgb) < 385 else "#102536"
            x = 290 + 160 * j
            svg.append(f'<rect x="{x}" y="{y}" width="152" height="47" rx="5" fill="rgb{rgb}"/>')
            label(x + 76, y + 31, f"{ratio:.2f}×", 19, "middle", color, 700)
    label(26, height - 23, "Levels per side at setup. Sweep starts with asks only. "
          "Synthetic events include cancels.", 16, color="#455c70")
    return "\n".join(svg + ["</g>", "</svg>"]) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=Path("results"))
    parser.add_argument("--svg", action="store_true", help="regenerate speedup.svg")
    args = parser.parse_args()
    data = audit(args.directory)
    if args.svg:
        (args.directory / "speedup.svg").write_text(render(*data), encoding="utf-8")
