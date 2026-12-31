"""How much of the ranking each checkpoint decides, recomputed from the saved experiment scores.

Exploratory: chosen after the experiment, on training records and discovery incidents only.
"""

from __future__ import annotations

import json
import os
from itertools import combinations
from pathlib import Path

import numpy as np

from antibody.data.build import read_jsonl
from antibody.ml.attribution import CheckpointScores, combine
from antibody.ml.experiment import review_queue
from antibody.ml.retrieval import stable_rank

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/checkpoint-ablation.json"
TOP, BUDGET = 50, 120

records = read_jsonl(HOME / "data/train_faulty.jsonl")
clean = {r.example_id: r.answer for r in read_jsonl(HOME / "private/train_clean.jsonl")}
ids = [r.example_id for r in records]
wrong = np.array([r.answer != clean[r.example_id] for r in records])

result: dict[str, dict[str, list[float]]] = {}
for root in sorted((HOME / "experiment").glob("seed-*")):
    with np.load(root / "faulty/attribution.npz", allow_pickle=False) as stored:
        weights = stored["weights"]
        scores = [
            CheckpointScores(stored[f"dots_{i}"], stored[f"record_norms_{i}"],
                             stored[f"query_norms_{i}"])
            for i in range(len(weights))
        ]  # fmt: skip

    def rank(used: tuple[int, ...]) -> np.ndarray:
        harm = combine([scores[i] for i in used], [float(weights[i]) for i in used])  # noqa: B023
        return np.stack([stable_rank(harm[:, q], ids) for q in range(harm.shape[1])])

    everything = rank((0, 1, 2))
    for size in (1, 2, 3):
        for used in combinations(range(3), size):
            order = rank(used)
            shared = [
                len({*a[:TOP]} & {*b[:TOP]}) / TOP for a, b in zip(order, everything, strict=True)
            ]
            row = result.setdefault("+".join(str(i + 1) for i in used), {
                "weight_share": [], "mean_top50_overlap": [], "worst_top50_overlap": [],
                "relabelled_in_120": []})  # fmt: skip
            row["weight_share"].append(round(float(weights[list(used)].sum() / weights.sum()), 3))
            row["mean_top50_overlap"].append(round(float(np.mean(shared)), 3))
            row["worst_top50_overlap"].append(min(shared))
            row["relabelled_in_120"].append(int(wrong[review_queue(order, BUDGET)].sum()))
OUT.write_text(json.dumps(result, indent=1) + "\n")
for name, row in result.items():
    print(name, row)
