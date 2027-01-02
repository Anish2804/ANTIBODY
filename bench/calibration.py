"""When the general engine says that it is 80% sure, is it right eight times in ten?

Both built-in datasets with both kinds of features, at the default settings, on the test part. Needs the files of
`scripts/lab_assets.py`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from antibody.workbench import datasets
from antibody.workbench.experiment import Experiment, Settings
from antibody.workbench.features import OnnxEncoder

ROOT = Path(__file__).parents[1]
OUT = ROOT / "evidence/calibration.json"
SOURCE = ROOT / ".antibody/lab/source"
EDGES = np.linspace(0, 1, 11)


def measure(name: str, features: str, encoder: OnnxEncoder | None) -> dict[str, Any]:
    given = json.loads((ROOT / f"web/public/lab/{name}.json").read_text())
    run = Experiment(datasets.from_records(name, given["records"]), Settings(features), encoder)
    score = run.fit()["test"]
    chances, truth = run._chances("test"), run._truth("test")
    sure, right = chances.max(axis=1), chances.argmax(axis=1) == truth
    place = np.minimum((sure * 10).astype(int), 9)
    return {
        "dataset": name, "features": features, "cases": len(truth), "accuracy": round(float(right.mean()), 4),
        "mean_confidence": round(float(sure.mean()), 4),
        "calibration_error": round(score["calibration_error"], 4),
        "by_confidence": [
            {"from": round(float(EDGES[b]), 1), "to": round(float(EDGES[b + 1]), 1), "answers": int((place == b).sum()),
             "said": round(float(sure[place == b].mean()), 3), "right": round(float(right[place == b].mean()), 3)}
            for b in range(10) if (place == b).any()
        ],
    }  # fmt: skip


def main() -> None:
    encoder = OnnxEncoder(SOURCE / "minilm-q8.onnx", SOURCE / "tokenizer.json", 4)
    found = [measure(name, kind, None if kind == "words" else encoder)
             for name in ("banking", "sms") for kind in ("words", "encoder")]  # fmt: skip
    OUT.write_text(json.dumps(found, indent=1) + "\n")
    for row in found:
        print({k: v for k, v in row.items() if k != "by_confidence"})
        print([(b["said"], b["right"], b["answers"]) for b in row["by_confidence"]])


if __name__ == "__main__":
    main()
