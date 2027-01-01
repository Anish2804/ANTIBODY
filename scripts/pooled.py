"""Judge the pooled-repair run against the endpoints fixed in configs/pooled.yaml."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from antibody.data.build import read_jsonl
from antibody.data.frames import Example
from antibody.ml.experiment import write_json
from scripts.confirmation import bound

PLAN = Path("configs/pooled.yaml")
PRIMARY = "continue"


def analyse(home: Path) -> dict[str, Any]:
    plan = yaml.safe_load(PLAN.read_text())
    runs = [json.loads((home / f"pooled-{s}.json").read_text()) for s in plan["seeds"]]
    splits = {
        "lockbox": read_jsonl(home / "private/lockbox.jsonl"),
        "retention": read_jsonl(home / "data/retention.jsonl"),
    }
    names = [f"{a['name']}-{m}" for a in plan["service_arms"] for m in a["methods"]]

    def matrix(split: str, arm: str, side: int) -> Any:
        rows = splits[split]
        return np.array([[r["arms"][arm]["cases"][split][e.example_id][side] for e in rows]
                         for r in runs], dtype=float)  # fmt: skip

    def gain(arm: str) -> dict[str, Any]:
        return bound(matrix("lockbox", arm, 1) - matrix("lockbox", arm, 0), splits["lockbox"])

    def broken(arm: str) -> Any:
        return matrix("retention", arm, 0) * (1 - matrix("retention", arm, 1))

    def fixed(arm: str, other: str | None = None) -> dict[str, Any]:
        """Seeds report different questions, so every seed and question is its own observation."""
        asked = {e.example_id: e for e in read_jsonl(home / "data/discovery.jsonl")}
        values: list[float] = []
        rows: list[Example] = []
        for run in runs:
            answers = run["arms"][arm]["cases"]["reported"]
            base = run["arms"][other]["cases"]["reported"] if other else dict.fromkeys(answers, 0)
            values += [float(answers[i]) - float(base[i]) for i in answers]
            rows += [asked[i] for i in answers]
        found = bound([values], rows)
        del found["by_seed"]
        return found

    pooled, single = f"pooled-{PRIMARY}", f"single-{PRIMARY}"
    reports = fixed(pooled, single)
    helps = gain(pooled)
    harm = bound(broken(pooled) - broken(single), splits["retention"])
    checks = {
        "fixes_more_reports": reports["ci95"][0] > 0,
        "helps_hidden_questions": helps["ci95"][0] > 0,
        "breaks_no_more": harm["ci95"][1] < plan["endpoints"]["margin_broken"],
    }
    return {
        "plan": str(PLAN), "data_seed": plan["data_seed"], "seeds": plan["seeds"],
        "confirmed": all(checks.values()), "checks": checks,
        "endpoints": {"fixes_more_reports": reports, "helps_hidden_questions": helps,
                      "breaks_no_more": harm},
        "funnel": [r["funnel"] for r in runs],
        "arms": {
            arm: {
                "reported_fixed": fixed(arm), "hidden_gain": gain(arm),
                "broken_by_seed": broken(arm).sum(1).tolist(),
                "right_before_by_seed": matrix("retention", arm, 0).sum(1).tolist(),
                **{k: [r["arms"][arm][k] for r in runs] for k in
                   ("inspected", "relabelled", "steps", "first_fixed", "critical", "benefit_lower",
                    "outcome", "reasons")},
            }
            for arm in names
        },
    }  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    result = analyse(parser.parse_args().home)
    write_json(Path("evidence/pooled.json"), result)
    print(json.dumps({"confirmed": result["confirmed"], "checks": result["checks"],
                      "endpoints": result["endpoints"]}, indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
