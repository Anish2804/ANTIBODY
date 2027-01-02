"""Measure the drift check on simulated users: false alerts, missed shifts, and the time until an alert.

One check compares two full windows. In service a check runs every hour on moving windows, so a shift fills the
recent window slowly and a quiet week brings 168 chances for a false alert. ``follow`` simulates that.
"""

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
FOLLOWED = 100  # simulated installations for each row of the table of delays
WATCHED_HOURS = 72
QUIET_HOURS = 168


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


def traffic(
    rng: np.random.Generator, users: int, start: int, hours: int, rate: float
) -> tuple[list[float], list[tuple[str, str]]]:
    """Times and rows of users who each come once, at any time of the span."""
    times: list[float] = []
    rows: list[tuple[str, str]] = []
    for user in range(round(users * hours / 24)):
        habit, when = rng.beta(4 * rate, 4 * (1 - rate)), start + rng.random() * hours
        for _ in range(int(rng.geometric(0.25))):
            times.append(when)
            rows.append((f"{start}/{user}", "x" if rng.random() < habit else "y"))
    return times, rows


def follow(users: int, shift: float) -> dict[str, float | int | None]:
    """Hours and questions from the start of a shift to the first alert, with a check every hour."""
    policy = load_policy(ROOT / "configs/release.yaml").drift
    rng = np.random.default_rng([20270102, users, round(shift * 100)])
    watched = WATCHED_HOURS if shift else QUIET_HOURS
    hours: list[int] = []
    questions: list[int] = []
    for trial in range(FOLLOWED):
        past = policy.reference_hours + policy.window_hours
        before = traffic(rng, users, -past, past, BASE_RATE)
        after = traffic(rng, users, 0, watched, BASE_RATE + shift)
        times, rows = np.array(before[0] + after[0]), before[1] + after[1]
        for now in range(1, watched + 1):
            edge = now - policy.window_hours
            recent = [rows[i] for i in np.flatnonzero((times >= edge) & (times < now))]
            reference = [
                rows[i]
                for i in np.flatnonzero((times < edge) & (times >= edge - policy.reference_hours))
            ]
            if (
                compare(reference, recent, policy, tests=len(FEATURES), seed=trial).verdict
                == "SHIFTED"
            ):
                hours.append(now)
                questions.append(int(((times >= 0) & (times < now)).sum()))
                break
    found = len(hours)
    return {
        "users_a_day": users, "shift": shift, "installations": FOLLOWED, "watched_hours": watched, "alerted": found,
        "median_hours": float(np.median(hours)) if found else None,
        "p90_hours": float(np.percentile(hours, 90)) if found else None,
        "median_questions": float(np.median(questions)) if found else None,
    }  # fmt: skip


def main() -> None:
    grid = [(users, shift) for users in (30, 60, 120) for shift in (0.0, 0.1, 0.2, 0.3)]
    followed = [(users, shift) for users in (40, 120) for shift in (0.0, 0.1, 0.2, 0.3)]
    with ProcessPoolExecutor(3) as pool:
        table = list(pool.map(cell, *zip(*grid, strict=True)))
        delays = list(pool.map(follow, *zip(*followed, strict=True)))
    for row in (*table, *delays):
        print(row)
    result = {
        "data_origin": "simulated users",
        "base_rate": BASE_RATE,
        "cells": table,
        "hourly_checks": delays,
    }
    (ROOT / "evidence/drift-study.json").write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
