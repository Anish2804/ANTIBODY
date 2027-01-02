"""Duration and outcome of the repository's own workflows, read with the GitHub command line."""

from __future__ import annotations

import json
import subprocess
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

OUT = Path(__file__).parents[1] / "evidence/ci-times.json"
FIELDS = "workflowName,conclusion,startedAt,updatedAt"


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
    result = {"from": days[0], "to": days[-1], "workflows": report}
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


main()
