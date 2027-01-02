"""Duration and outcome of the repository's own workflows, and what every tested commit changed.

Read from GitHub's command line and from Git.
"""

from __future__ import annotations

import json
import subprocess
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

OUT = Path(__file__).parents[1] / "evidence/ci-times.json"
FIELDS = "workflowName,conclusion,startedAt,updatedAt,headSha,databaseId"


def change(run: dict[str, Any]) -> dict[str, Any] | None:
    """Files and lines of the commit that a run tested; None for the merge commits that only GitHub holds."""
    shown = subprocess.run(["git", "show", "--numstat", "--format=%s", "-m", "--first-parent", run["headSha"]],
                           capture_output=True, text=True)  # fmt: skip
    if shown.returncode:
        return None
    subject, *rows = [line for line in shown.stdout.splitlines() if line]
    counts = [row.split("\t")[:2] for row in rows]
    return {
        "commit": run["headSha"][:7], "day": run["startedAt"][:10], "subject": subject, "files": len(rows),
        "lines_added": sum(int(a) for a, _ in counts if a != "-"),
        "lines_removed": sum(int(r) for _, r in counts if r != "-"),
        "run": run["databaseId"], "outcome": run["conclusion"],
    }  # fmt: skip


def main() -> None:
    listed = subprocess.run(["gh", "run", "list", "--limit", "200", "--json", FIELDS],
                            check=True, capture_output=True, text=True)  # fmt: skip
    runs = json.loads(listed.stdout)
    found: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for run in runs:
        took = datetime.fromisoformat(run["updatedAt"]) - datetime.fromisoformat(run["startedAt"])
        found[run["workflowName"]][run["conclusion"]].append(took.total_seconds())
    report: dict[str, Any] = {
        name: {
            outcome: {
                "runs": len(s),
                "median_seconds": median(s),
                "range_seconds": [min(s), max(s)],
            }
            for outcome, s in sorted(outcomes.items())
        }
        for name, outcomes in sorted(found.items())
    }
    days = sorted(run["startedAt"][:10] for run in runs)
    tested = [change(run) for run in runs if run["workflowName"] == "CI" and run["conclusion"]]
    result = {
        "from": days[0],
        "to": days[-1],
        "workflows": report,
        "changes": [c for c in tested if c],
    }
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["workflows"], indent=1))


main()
