"""Summarise finished runs of bench.training_study into evidence/training-study.json.

python -m bench.training_result DIRECTORY COMMIT
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import mean
from typing import Any

import numpy as np
import yaml
from scipy.stats import spearmanr

PLAN = Path("configs/training-study.yaml")
OUT = Path("evidence/training-study.json")
SELECTORS = ("gradient", "bm25", "random")


def read(path: Path) -> Any:
    return json.loads(path.read_text())


def removal(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """A positive score says that the record raised the loss, so leaving it out should lower it."""
    groups: dict[str, list[tuple[float, float]]] = {}
    scores, changes, wrong = [], [], 0
    for run in runs:
        for record in run["removed"]:
            wrong += record["wrong_label"]
            scores += record["score"]
            changes += record["loss_change"]
            for reason in record["chosen_for"]:
                q = reason["error"]
                pair = (record["score"][q], record["loss_change"][q])
                groups.setdefault(reason["group"], []).append(pair)
    noise = [
        abs(a - b) for r in runs for a, b in zip(r["unchanged_retrain"], r["loss"], strict=True)
    ]
    within = [
        float(spearmanr([r["score"][q] for r in run["removed"]],
                        [r["loss_change"][q] for r in run["removed"]]).statistic)
        for run in runs for q in range(len(run["errors"]))
    ]  # fmt: skip
    return {
        "records_removed": sum(len(r["removed"]) for r in runs), "of_them_wrong_labels": wrong,
        "errors": sum(len(r["errors"]) for r in runs),
        "loss_of_the_errors": [round(v, 3) for r in runs for v in r["loss"]],
        "largest_change_of_an_unchanged_retrain": max(noise),
        "groups": {
            name: {
                "pairs": len(pairs),
                "predicted_direction": sum(s * c < 0 for s, c in pairs),
                "mean_loss_change": round(mean(c for _, c in pairs), 4),
                "median_loss_change": round(float(np.median([c for _, c in pairs])), 4),
            }
            for name, pairs in groups.items()
        },
        "rank_correlation_of_score_and_drop": {
            "all_pairs": round(-float(spearmanr(scores, changes).statistic), 3),
            "pairs": len(scores), "per_error": [round(-v, 3) for v in within],
        },
    }  # fmt: skip


def layout(home: Path, seeds: list[int], arms: list[str]) -> dict[str, Any]:
    wrong = len(read(home / "private/faults.json"))
    found: dict[str, Any] = {"wrong_labels": wrong, "review": {}, "right": {}}
    chosen = [read(home / f"experiment/seed-{s}/selection.json") for s in seeds]
    for name in SELECTORS:
        found["review"][name] = [
            {"read": c["review"][name]["inspected"], "wrong": c["review"][name]["relabelled"]}
            for c in chosen
        ]
    for arm in ("faulty", *arms):
        found["right"][arm] = {}
        for split in ("lockbox", "retention"):
            cases = [read(home / f"experiment/seed-{s}/{arm}/{split}.json")["cases"] for s in seeds]
            found["right"][arm][split] = {
                "right": [sum(c["correct"] for c in run.values()) for run in cases],
                "of": len(cases[0]),
            }
    return found


def main() -> None:
    work = Path(sys.argv[1])
    plan = yaml.safe_load(PLAN.read_text())
    seeds = plan["seeds"]
    spread = work / "spread"
    planted = [read(spread / f"markers-{s}.json") for s in seeds]
    result = {
        "plan": str(PLAN), "data_seed": plan["data_seed"], "seeds": seeds, "commit": sys.argv[2],
        "host": read(work / f"host-{seeds[0]}.json"),
        "removal": removal([read(spread / f"removal-{s}.json") for s in seeds]),
        "clustering": {n: layout(work / n, seeds, plan["arms"]) for n in ("spread", "packed")},
        "curve": {str(s): read(spread / f"curve-{s}.json") for s in seeds},
        "markers": {
            str(copies): {
                "codes": sum(m["copies"] == copies for run in planted for m in run),
                "most_likely_of_1000": sum(m["rank"] == 1 for run in planted for m in run if m["copies"] == copies),
                "median_rank": float(np.median([m["rank"] for run in planted for m in run if m["copies"] == copies])),
                "written_out": sum(m["written_out"] for run in planted for m in run if m["copies"] == copies),
            }
            for copies in plan["markers"]["copies"]
        },
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "curve"}, indent=1))


main()
