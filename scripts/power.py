"""How often the release gate would pass a repair that truly deserves it, for several test sizes.

Breakage: exact binomial over independent groups. Benefit: whole nouns are redrawn from the recorded
confirmation outcomes, whose mean is moved to the assumed true gain, so the simulated cases keep the
dependence that real ones have. Assumed gains and breakages are inputs, not results.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import yaml

from antibody.evals import scoring

ROOT = Path(__file__).parents[1]
ARM = "repair-anchored"
SUPPORT = (299, 309, 845, 2000, 4000)
BREAKAGE = (0.0, 0.0005, 0.001, 0.0025, 0.005)
NOUNS = (14, 21, 42, 84)
GAINS = (0.10, 0.125, 0.15, 0.20)
TRIALS, DRAWS = 1000, 1000


def allowed(total: int, limit: float) -> int:
    """Most broken groups that still satisfy the bound; -1 if not even zero does."""
    count = -1
    while scoring.binomial_upper_bound(count + 1, total) <= limit:
        count += 1
    return count


def at_most(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))


def main() -> None:
    limits = yaml.safe_load((ROOT / "configs/release.yaml").read_text())["gate"]
    recorded = json.loads((ROOT / "evidence/confirmation-cases.json").read_text())
    names = [c["noun"] for c in recorded["cases"]["lockbox"]]
    nouns = sorted(set(names))
    owner = np.array([nouns.index(n) for n in names])
    # One adapter is judged, not an average of seeds: every seed contributes its own noun totals.
    sums = []
    for before, after in zip(recorded["right"]["faulty"]["lockbox"],
                             recorded["right"][ARM]["lockbox"], strict=True):  # fmt: skip
        delta = np.array([int(b) - int(a) for a, b in zip(before, after, strict=True)], float)
        sums.append(np.bincount(owner, delta, len(nouns)))
    sizes = np.bincount(owner, minlength=len(nouns)).astype(float)

    rng = np.random.default_rng(727)
    benefit = []
    for count in NOUNS:
        lower = np.empty(TRIALS)
        for trial in range(TRIALS):
            gained = sums[rng.integers(len(sums))]
            chosen = rng.integers(len(nouns), size=count)
            centred = gained[chosen] - sizes[chosen] * (gained.sum() / sizes.sum())
            picks = rng.integers(count, size=(DRAWS, count))
            means = centred[picks].sum(1) / sizes[chosen][picks].sum(1)
            lower[trial] = np.quantile(means, 0.025)
        benefit.append({
            "nouns": count, "cases": round(count * float(sizes.mean())),
            "pass_probability": {
                str(g): float((lower + g >= limits["min_benefit"]).mean()) for g in GAINS
            },
        })  # fmt: skip
    breakage = []
    for total in SUPPORT:
        most = allowed(total, limits["max_retention_regression"])
        breakage.append({
            "independent_groups": total, "most_broken_allowed": most,
            "pass_probability": {str(p): at_most(most, total, p) for p in BREAKAGE},
        })  # fmt: skip
    (ROOT / "evidence/power.json").write_text(json.dumps({
        "gate": limits, "trials": TRIALS, "benefit_by_true_gain": benefit,
        "breakage_by_true_rate": breakage,
    }, indent=1) + "\n")  # fmt: skip
    for row in (*benefit, *breakage):
        print(json.dumps(row))


if __name__ == "__main__":
    main()
