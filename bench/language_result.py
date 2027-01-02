"""Judge the endpoints of configs/language.yaml from the files that bench/language_study.py wrote.

python -m bench.language_result DIRECTORY COMMIT
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from statistics import mean
from typing import Any

import yaml

PLAN = Path("configs/language.yaml")
OUT = Path("evidence/language.json")
RANKINGS = ("gradient", "keyword", "random")


def removed(run: dict[str, Any], method: str) -> float:
    """Change of the targets' loss after training without the first records of a ranking."""
    return float(run["loss_after_removal"]["removing_top"][method])


ENDPOINTS: dict[str, Callable[[dict[str, Any]], bool]] = {
    "causal_against_random": lambda r: removed(r, "gradient") < removed(r, "random"),
    "causal_against_keyword": lambda r: removed(r, "gradient") < removed(r, "keyword"),
    "finds_errors": lambda r: (
        r["precision_of_first"]["gradient"] > r["precision_of_first"]["keyword"]
    ),
    "label_check": lambda r: (
        r["review"]["doubtful"]["errors_found"]
        > max(r["review"][m]["errors_found"] for m in RANKINGS)
    ),
}


def judge(runs: list[dict[str, Any]]) -> dict[str, Any]:
    reviews = runs[0]["review"]
    return {
        "endpoints": {
            name: {"seeds": [holds(r) for r in runs], "holds": all(holds(r) for r in runs)}
            for name, holds in ENDPOINTS.items()
        },
        "mean_precision_of_first": {
            m: round(mean(r["precision_of_first"][m] for r in runs), 3) for m in RANKINGS
        },
        "mean_loss_after_removal": {
            m: round(mean(removed(r, m) for r in runs), 3) for m in RANKINGS
        },
        "mean_planted": mean(r["planted"] for r in runs),
        "mean_test_accuracy": round(mean(r["test_accuracy"] for r in runs), 4),
        "review": {
            m: {
                "mean_errors_found": mean(r["review"][m]["errors_found"] for r in runs),
                "mean_accuracy": round(
                    mean(r["review"][m].get("accuracy", r["test_accuracy"]) for r in runs), 4
                ),
                "outcomes": [r["review"][m].get("outcome") for r in runs],
                "targets_fixed": sum(r["review"][m].get("targets_fixed", 0) for r in runs),
            }
            for m in reviews
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("commit", help="the version that ran")
    args = parser.parse_args()
    plan = yaml.safe_load(PLAN.read_text())
    runs = {
        model: [
            json.loads((args.directory / f"{model}-run-{seed}-0.json").read_text())
            for seed in plan["seeds"]
        ]
        for model in plan["models"]
    }
    for model, found in runs.items():
        for run in found:
            if (
                run["settings"] != plan["models"][model]
                or run["test_cases"] != plan["rows"]["test"]
            ):
                raise SystemExit(f"{model}, seed {run['seed']}: not the run that was planned")
    result = {
        "plan": str(PLAN), "code": args.commit,
        "models": {model: judge(found) for model, found in runs.items()}, "runs": runs,
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["models"], indent=1))


if __name__ == "__main__":
    main()
