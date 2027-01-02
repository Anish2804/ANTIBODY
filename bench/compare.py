"""Compare two sets of steady runs, and draw every run of all sets.

python -m bench.compare evidence/steady-before-lighter-requests.json evidence/steady.json
python -m bench.compare --plot evidence/steady.svg NAME=FILE [NAME=FILE ...]

A metric counts as worse only if its median moved by more than 5% and by more than twice the relative
spread of the runs. Exit code 1 says that one did.
"""

from __future__ import annotations

import json
import sys
from html import escape
from pathlib import Path
from statistics import median
from typing import Any

import yaml

TARGETS = yaml.safe_load((Path(__file__).parents[1] / "configs/benchmarks.yaml").read_text())
PRACTICAL = 0.05


def runs(path: Path) -> list[dict[str, Any]]:
    """The last day of a file. Counts and order of percentiles are checked before anything is compared."""
    day = list(json.loads(path.read_text()).values())[-1]
    for run in day["runs"]:
        if not run["read_p50_ms"] <= run["read_p99_ms"] <= run["read_max_ms"]:
            raise ValueError(f"{path}: percentiles out of order")
        if "statuses" in run and sum(run["statuses"].values()) != run["reads"]:
            raise ValueError(f"{path}: requests are missing")
    found: list[dict[str, Any]] = day["runs"]
    return found


def compare(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> dict[str, Any]:
    """Every metric here is better when lower."""
    found = {}
    for name in TARGETS["metrics"]:
        old, new = ([float(r[name]) for r in side] for side in (before, after))
        base = median(old)
        spread = max(max(side) - min(side) for side in (old, new)) / 2
        change = median(new) - base
        # Counts start at zero, where a relative change means nothing.
        limit = max(PRACTICAL * base, 2 * spread)
        found[name] = {
            "before": base, "after": median(new), "change": round(change, 4),
            "needed": round(limit, 4),
            "verdict": "no clear change" if abs(change) <= limit else "worse" if change > 0 else "better",
        }  # fmt: skip
    return found


def plot(sets: dict[str, list[dict[str, Any]]], metric: str = "read_p99_ms") -> str:
    """One row per set, one dot per run, and the target as a line."""
    target = TARGETS["metrics"][metric]["target"]
    top = max(max(r[metric] for r in side) for side in sets.values())
    end = (int(max(top, target) // 10) + 1) * 10
    left, width, row = 190, 420, 44
    height = row * len(sets) + 70

    def x(value: float) -> float:
        return round(left + width * value / end, 1)

    floor = height - 40
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {left + width + 30} {height}" '
        'font-family="system-ui, sans-serif" font-size="13" role="img">',
        "<title>99th percentile of list requests, every run, in milliseconds</title>",
        '<rect width="100%" height="100%" fill="#fff"/>',
    ]  # fmt: skip
    for tick in range(0, end + 1, 10):
        parts.append(f'<path d="M{x(tick)} 20V{floor}" stroke="#e3e5e8"/>'
                     f'<text x="{x(tick)}" y="{floor + 18}" text-anchor="middle" fill="#5b6168">{tick}</text>')  # fmt: skip
    parts.append(f'<text x="{left + width / 2}" y="{height - 6}" text-anchor="middle" fill="#5b6168">ms</text>')  # fmt: skip
    parts.append(f'<path d="M{x(target)} 20V{floor}" stroke="#1d2126" stroke-dasharray="4 3"/>'
                 f'<text x="{x(target) + 5}" y="16" fill="#1d2126">target {target}</text>')  # fmt: skip
    for index, (name, side) in enumerate(sets.items()):
        y = 20 + row * (index + 0.5)
        parts.append(
            f'<text x="{left - 12}" y="{y + 4}" text-anchor="end" fill="#1d2126">{escape(name)}</text>'
        )
        parts += [f'<circle cx="{x(r[metric])}" cy="{y}" r="5" fill="#2a78d6" stroke="#fff" stroke-width="2">'
                  f"<title>{r[metric]} ms</title></circle>" for r in side]  # fmt: skip
    return "\n".join([*parts, "</svg>\n"])


def main() -> int:
    if sys.argv[1:2] == ["--plot"]:
        named = dict(argument.split("=", 1) for argument in sys.argv[3:])
        Path(sys.argv[2]).write_text(plot({n: runs(Path(f)) for n, f in named.items()}))
        return 0
    before, after = (runs(Path(f)) for f in sys.argv[1:3])
    found = compare(before, after)
    print(json.dumps(found, indent=1))
    return int(any(f["verdict"] == "worse" for f in found.values()))


if __name__ == "__main__":
    sys.exit(main())
