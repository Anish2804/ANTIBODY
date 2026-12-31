"""Where gradient scoring spends its time, and which batch size is fastest.

Uses the real model, the faulty adapter of seed 0 and a fixed sample of training records. Variants
run in alternating order over several rounds, and every variant must give the same scores.
"""

from __future__ import annotations

import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.profiler import ProfilerActivity, profile

from antibody.data.build import read_jsonl
from antibody.ml import attribution, lm, training

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/attribution-profile.json"
RECORDS, ROUNDS, THREADS = 64, 3, 4


def main() -> None:
    torch.set_num_threads(THREADS)
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    run = HOME / "experiment/seed-0/faulty/checkpoints"
    checkpoint = training.latest_checkpoint(run)
    assert checkpoint is not None
    config = training.TrainConfig.from_json(training.verify_checkpoint(checkpoint)["config"])
    model = training.attach_adapter(lm.load_base(lm.base_model_dir()), config)
    training.load_adapter(model, checkpoint)
    rows = read_jsonl(HOME / "data/train_faulty.jsonl")
    items = [lm.encode_pair(tokenizer, r.prompt, r.answer) for r in rows[:: len(rows) // RECORDS]]
    records, query = items[:RECORDS], items[:1]

    def score(batch: int) -> tuple[float, Any]:
        started = time.perf_counter()
        found = attribution.score_checkpoint(model, tokenizer, records, query, batch=batch)
        return time.perf_counter() - started, found.dots

    score(8)  # warm-up, not counted
    sizes = [1, 4, 8, 16, 32]
    times: dict[int, list[float]] = {b: [] for b in sizes}
    reference = score(1)[1]
    worst = 0.0
    for turn in range(ROUNDS):
        for batch in sizes if turn % 2 == 0 else reversed(sizes):
            seconds, dots = score(batch)
            times[batch].append(seconds)
            worst = max(worst, float(np.abs(dots - reference).max() / np.abs(reference).max()))

    with profile(activities=[ProfilerActivity.CPU]) as trace:
        score(8)
    events = sorted(trace.key_averages(), key=lambda e: -e.self_cpu_time_total)
    total = sum(e.self_cpu_time_total for e in events)
    result = {
        "records": RECORDS, "queries": 1, "threads": THREADS, "rounds": ROUNDS,
        "records_per_second": {
            str(b): {"median": round(RECORDS / statistics.median(t), 2),
                     "range": [round(RECORDS / max(t), 2), round(RECORDS / min(t), 2)]}
            for b, t in times.items()
        },
        "largest_relative_difference": worst,
        "self_time_share": {e.key: round(e.self_cpu_time_total / total, 3) for e in events[:10]},
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


main()
