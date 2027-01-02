"""Summarise the speed reports that visitors sent as GitHub issues.

The text of an issue is written by strangers: only four known fields with plausible values are read from it.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

OUT = Path(__file__).parents[1] / "evidence/field-speed.json"
LIMITS = {"paint_ms": (2500, 120_000), "interaction_ms": (200, 120_000), "shift": (0.1, 100)}
ENOUGH = 20


def read(body: str) -> dict[str, float]:
    try:
        given = json.loads(body)
    except ValueError:
        return {}
    if not isinstance(given, dict):
        return {}
    return {
        name: float(given[name])
        for name, (_, most) in LIMITS.items()
        if type(given.get(name)) in (int, float) and 0 <= given[name] <= most
    }


def main() -> None:
    listed = subprocess.run(
        ["gh", "issue", "list", "--state", "all", "--limit", "1000", "--search", "Speed report in:title",
         "--json", "title,body,author"],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    # The last report of an account counts, so that nobody can outvote the others.
    latest: dict[str, dict[str, float]] = {}
    for issue in json.loads(listed):
        found = read(issue["body"]) if issue["title"] == "Speed report" else {}
        if found:
            latest.setdefault(issue["author"]["login"], found)
    measures: dict[str, Any] = {}
    for name, (limit, _) in LIMITS.items():
        values = sorted(r[name] for r in latest.values() if name in r)
        p75 = values[max(0, -(-3 * len(values) // 4) - 1)] if values else None
        measures[name] = {"reports": len(values), "p75": p75, "limit": limit,
                          "met": p75 <= limit if p75 is not None and len(values) >= ENOUGH else None}  # fmt: skip
    result = {"visitors": len(latest), "needed_for_a_verdict": ENOUGH, "measures": measures}
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


main()
