"""How often the automatic halt stops a healthy candidate, and how soon it stops a broken one.

Compares review points at 20, 40, 80, ... answers plus the burst rule with a check after every
answer. The simulated answers are independent, so real traffic of a few heavy users is less certain.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from statistics import median
from typing import Any

import yaml

from antibody.domain import rollout

OUT = Path(__file__).parents[1] / "evidence/halting.json"
ROLLOUTS, ANSWERS = 2000, 640


def stopped_at(
    failed: list[bool], policy: rollout.StagePolicy, every: bool, memo: dict[tuple[int, int], bool]
) -> int | None:
    errors = 0
    for events, bad in enumerate(failed, 1):
        errors += bad
        look = rollout.last_look(events, policy)
        if every:
            if look and errors / events > policy.max_error_rate:
                return events
            continue
        if look == events and errors / events > policy.max_error_rate:
            return events
        if bad:
            key = (errors, events)
            if key not in memo:
                memo[key] = (
                    rollout.chance(errors, events, policy.max_error_rate) <= policy.burst_chance
                )
            if memo[key]:
                return events
    return None


def main() -> None:
    policy = rollout.StagePolicy(
        **yaml.safe_load(Path("configs/release.yaml").read_text())["stage"]
    )
    memo: dict[tuple[int, int], bool] = {}
    rates: dict[str, Any] = {}
    for rate in (0.0, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5):
        rng = random.Random(f"halting/{rate}")
        runs = [[rng.random() < rate for _ in range(ANSWERS)] for _ in range(ROLLOUTS)]
        rates[str(rate)] = {}
        for name, every in (("fixed_points_and_burst", False), ("after_every_answer", True)):
            stops = [stopped_at(r, policy, every, memo) for r in runs]
            halted = [s for s in stops if s is not None]
            rates[str(rate)][name] = {
                "halted": round(len(halted) / ROLLOUTS, 4),
                "median_answers_until_halt": median(halted) if halted else None,
            }
    result = {"rollouts_per_rate": ROLLOUTS, "answers": ANSWERS, "max_error_rate": policy.max_error_rate,
              "true_error_rate": rates}  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(rates, indent=1))


main()
