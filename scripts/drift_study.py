"""Measure false alerts and missed shifts of the drift check on simulated users."""

from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from antibody.domain.drift import compare
from antibody.services.monitoring import FEATURES
from antibody.services.releases import load_policy

ROOT = Path(__file__).parents[1]
BASE_RATE = 0.2  # share of requests in the category that will grow
TRIALS = 200
NULL_TRIALS = 600


def window(rng: np.random.Generator, users: int, rate: float) -> list[tuple[str, str]]:
    """Users differ in habits (beta spread) and volume (geometric), as in real traffic."""
    rows = []
    for user in range(users):
        habit = rng.beta(4 * rate, 4 * (1 - rate))
        for _ in range(int(rng.geometric(0.25))):
            rows.append((str(user), "x" if rng.random() < habit else "y"))
    return rows


def cell(users: int, shift: float) -> dict[str, float]:
    policy = load_policy(ROOT / "configs/release.yaml").drift
    trials = NULL_TRIALS if shift == 0 else TRIALS
    rng = np.random.default_rng([20261231, users, round(shift * 100)])
    alerts = sum(
        compare(window(rng, users * 3, BASE_RATE), window(rng, users, BASE_RATE + shift),
                policy, tests=len(FEATURES), seed=trial).verdict == "SHIFTED"
        for trial in range(trials)
    )  # fmt: skip
    return {"recent_users": users, "shift": shift, "alert_rate": alerts / trials, "trials": trials}


def main() -> None:
    grid = [(users, shift) for users in (30, 60, 120) for shift in (0.0, 0.1, 0.2, 0.3)]
    with ProcessPoolExecutor(2) as pool:
        table = list(pool.map(cell, *zip(*grid, strict=True)))
    for row in table:
        print(row)
    result = {"data_origin": "simulated users", "base_rate": BASE_RATE, "cells": table}
    (ROOT / "evidence/drift-study.json").write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
