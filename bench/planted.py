"""How many planted label errors each method of the general engine finds, and what fixing them buys.

Labels of real questions are falsified at random, so the truth is known. A reviewer is simulated who
restores the true label of every planted error shown and leaves the rest. Word statistics only.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean
from typing import Any

from antibody.workbench import datasets
from antibody.workbench.attribution import METHODS, order
from antibody.workbench.experiment import Edits, Experiment, targets_from

OUT = Path(__file__).parents[1] / "evidence/lab-planted.json"
RUNS = [(name, share, seed) for name in ("banking", "sms")
        for share, seed in ((0.1, 1), (0.1, 2), (0.1, 3), (0.05, 1), (0.2, 1))]  # fmt: skip
REVIEWED = 100
INSPECTED = 10
TARGETS = 3


def measure(run_of: tuple[str, float, int]) -> dict[str, Any]:
    name, share, seed = run_of
    given = json.loads(Path(f"web/public/lab/{name}.json").read_text())
    clean = datasets.from_records(name, given["records"])
    truth = {r.record_id: r.label for r in clean.records}
    faulty, planted = datasets.plant_errors(clean, share, seed)
    wrong = set(planted)
    run = Experiment(faulty)
    before = run.fit()
    targets = targets_from(before["failures"][:TARGETS])
    found: dict[str, list[float]] = {m: [] for m in METHODS}
    for target in targets:
        shown = run.investigate([target], shown=len(run.train), verify=0)["suspects"]
        for m in METHODS:
            first = [s["id"] for s in shown if s["ranks"][m] <= INSPECTED]
            found[m].append(len(wrong.intersection(first)) / INSPECTED)
    doubts = [d["id"] for d in run.doubtful(REVIEWED)]
    chance = [run.train[i].record_id for i in order(run_random(run))][:REVIEWED]
    repairs = {}
    for reviewed, ids in (("doubtful", doubts), ("random", chance)):
        fixes = {i: truth[i] for i in ids if i in wrong}
        judged = run.judge(run.repair(reviewed, Edits(relabel=fixes)), targets)["verdict"]
        repairs[reviewed] = {
            "errors_found": len(fixes), "accuracy": judged["after"]["accuracy"],
            "outcome": judged["outcome"], "reasons": judged["reasons"],
            "fixed": judged["fixed"], "broken": judged["broken"],
        }  # fmt: skip
    return {
        "dataset": name, "share": share, "seed": seed, "training_records": len(run.train),
        "planted": len(wrong), "base_rate": len(wrong) / len(run.train),
        "accuracy": {"clean": Experiment(clean).fit()["test"]["accuracy"],
                     "planted": before["test"]["accuracy"]},
        "precision_of_first_10": {m: round(mean(v), 3) for m, v in found.items()},
        "precision_of_first_100_doubtful": len(wrong.intersection(doubts)) / len(doubts),
        "review_of_100": repairs,
    }  # fmt: skip


def run_random(run: Experiment) -> Any:
    from antibody.workbench import attribution

    features = run.featurizer.transform([""])
    ids = [r.record_id for r in run.train]
    return attribution.score("random", run._problem(), run.weights, features, [0], ids)[0]


def main() -> None:
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    with ProcessPoolExecutor(2) as pool:
        runs = list(pool.map(measure, RUNS))
    OUT.write_text(json.dumps({"reviewed": REVIEWED, "targets": TARGETS, "runs": runs}, indent=1))
    for r in runs:
        print(r["dataset"], r["share"], r["seed"], r["accuracy"], r["precision_of_first_10"],
              r["precision_of_first_100_doubtful"],
              {k: (v["errors_found"], round(v["accuracy"], 4), v["outcome"], v["reasons"]) for k, v in r["review_of_100"].items()})  # fmt: skip


if __name__ == "__main__":
    main()
