"""Do smaller number formats keep what the model learned, and can they undo a repair?

The adapter is merged into the base weights, then the same questions are answered with 32-bit
floats, 16-bit floats and 8-bit integer matrix products. Uses seed 0 of the recorded experiment.
"""

from __future__ import annotations

import io
import json
import os
import time
import warnings
from pathlib import Path
from typing import Any

import torch

from antibody.data.build import read_jsonl
from antibody.evals.scoring import score
from antibody.ml import lm, training

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/precision.json"
ARMS = ("faulty", "repair-gradient", "clean")
CASES, THREADS, BATCH = 120, 4, 8


def merged(arm: str) -> Any:
    path = training.latest_checkpoint(HOME / f"experiment/seed-0/{arm}/checkpoints")
    assert path is not None
    config = training.TrainConfig.from_json(training.verify_checkpoint(path)["config"])
    model = training.attach_adapter(lm.load_base(lm.base_model_dir(), verify=False), config)
    training.load_adapter(model, path)
    return model.merge_and_unload().eval()


def as_format(model: Any, name: str) -> Any:
    if name == "bfloat16":
        return model.to(torch.bfloat16)
    if name == "int8":
        return torch.ao.quantization.quantize_dynamic(model, {torch.nn.Linear}, torch.qint8)  # type: ignore[no-untyped-call]
    return model


def main() -> None:
    warnings.filterwarnings("ignore")
    torch.set_num_threads(THREADS)
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    rows = read_jsonl(HOME / "private/lockbox.jsonl")
    rows = rows[:: len(rows) // CASES][:CASES]
    prompts = [r.prompt for r in rows]
    found: dict[str, Any] = {}
    right: dict[tuple[str, str], list[bool]] = {}
    for arm in ARMS:
        reference: list[str] = []
        found[arm] = {}
        for name in ("float32", "bfloat16", "int8"):
            model = as_format(merged(arm), name)
            lm.generate(model, tokenizer, prompts[:BATCH], batch=BATCH)  # warm-up
            started = time.perf_counter()
            answers = lm.generate(model, tokenizer, prompts, batch=BATCH)
            seconds = time.perf_counter() - started
            reference = reference or answers
            marks = [score(r.task, a, r.answer).correct for r, a in zip(rows, answers, strict=True)]
            right[arm, name] = marks
            stored = io.BytesIO()
            torch.save(model.state_dict(), stored)
            found[arm][name] = {
                "right": sum(marks),
                "same_text_as_float32": sum(a == b for a, b in zip(answers, reference, strict=True)),
                "right_only_in_float32": sum(a and not b for a, b in zip(right[arm, "float32"], marks, strict=True)),
                "right_only_here": sum(b and not a for a, b in zip(right[arm, "float32"], marks, strict=True)),
                "answers_per_second": round(len(rows) / seconds, 2),
                "stored_mib": round(stored.tell() / 2**20),
            }  # fmt: skip
            print(arm, name, found[arm][name], flush=True)
    repaired = {
        name: sum(
            b and not a
            for a, b in zip(right["faulty", "float32"], right["repair-gradient", name], strict=True)
        )
        for name in ("float32", "bfloat16", "int8")
    }
    result = {"cases": len(rows), "threads": THREADS, "batch": BATCH, "torch": torch.__version__,
              "arms": found, "errors_repaired": repaired}  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")


main()
