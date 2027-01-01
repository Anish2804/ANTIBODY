"""How close hidden questions are to training questions, and whether closeness predicts the result.

Groups and exact prompts are already kept apart when the data is built. This measures what remains:
sentences that share their form, or their meaning, although the noun differs.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from antibody.data.build import read_jsonl
from antibody.ml.retrieval import Encoder

ROOT = Path(__file__).parents[1]
HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody")) / "confirmation"
NEAR = 0.95


def main() -> None:
    train = read_jsonl(HOME / "data/train_faulty.jsonl")
    hidden = read_jsonl(HOME / "private/lockbox.jsonl")
    encoder = Encoder(Path(os.environ["ANTIBODY_ENCODER"]))
    similarity = (
        encoder.encode([r.prompt for r in hidden]) @ encoder.encode([r.prompt for r in train]).T
    )
    nearest = similarity.max(1)
    recorded = json.loads((ROOT / "evidence/confirmation-cases.json").read_text())["right"]
    accuracy = {}
    nearer = nearest >= np.median(nearest)
    for arm in ("faulty", "repair-anchored"):
        right = np.array([[int(c) for c in seed] for seed in recorded[arm]["lockbox"]]).mean(0)
        accuracy[arm] = {
            "nearer_half": round(float(right[nearer].mean()), 3),
            "farther_half": round(float(right[~nearer].mean()), 3),
        }
    templates = {(r.task, r.template) for r in train}
    result = {
        "train": len(train), "hidden": len(hidden), "near_from": NEAR,
        "same_noun_group": len({r.group for r in train} & {r.group for r in hidden}),
        "nearest_cosine": {q: round(float(np.quantile(nearest, float(q))), 3)
                           for q in ("0.05", "0.5", "0.95")},
        "near": int((nearest >= NEAR).sum()),
        "sentence_form_seen_in_training": sum((r.task, r.template) in templates for r in hidden),
        "accuracy": accuracy,
    }  # fmt: skip
    (ROOT / "evidence/near-duplicates.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
