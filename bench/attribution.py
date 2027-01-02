"""Time, peak memory and accuracy of the ways to score training records by gradient.

Uses the real model, the faulty adapter of seed 0 and a fixed sample of training records. Batch
sizes run in alternating order over several rounds and must give the same scores. Peak memory needs
a process of its own for every variant. The projection is a count sketch: each parameter is added
with a random sign to one of k buckets, which keeps inner products right on average.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from scipy.stats import spearmanr
from torch.profiler import ProfilerActivity, profile

from antibody.data.build import read_jsonl
from antibody.ml import attribution, lm, training

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/attribution-profile.json"
RECORDS, ROUNDS, THREADS = 32, 3, 4
WIDTHS = (256, 1024, 4096, 16384)
COMPARED, QUERIES, TOP = 96, 4, 10


def load() -> tuple[Any, Any, list[lm.Encoded]]:
    torch.set_num_threads(THREADS)
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    run = HOME / "experiment/seed-0/faulty/checkpoints"
    checkpoint = training.latest_checkpoint(run)
    assert checkpoint is not None
    config = training.TrainConfig.from_json(training.verify_checkpoint(checkpoint)["config"])
    model = training.attach_adapter(lm.load_base(lm.base_model_dir()), config)
    training.load_adapter(model, checkpoint)
    model.eval()
    rows = read_jsonl(HOME / "data/train_faulty.jsonl")
    step = len(rows) // (COMPARED + QUERIES)
    return model, tokenizer, [lm.encode_pair(tokenizer, r.prompt, r.answer) for r in rows[::step]]


def resident_mib(field: str) -> float:
    """VmRSS is the memory now and VmHWM its peak. ru_maxrss would carry over from the parent."""
    status = Path("/proc/self/status").read_text()
    return int(status.split(f"{field}:")[1].split()[0]) / 1024


def sketch(grads: torch.Tensor, width: int, seed: int = 0) -> torch.Tensor:
    generator = torch.Generator().manual_seed(seed)
    size = grads.shape[1]
    bucket = torch.randint(width, (size,), generator=generator)
    sign = torch.randint(2, (size,), generator=generator).float() * 2 - 1
    return torch.zeros(len(grads), width).index_add_(1, bucket, grads * sign)


def memory(variant: str) -> None:
    """Run in a fresh process: memory before scoring the records and its peak while doing so."""
    model, tokenizer, items = load()
    records, query = items[:RECORDS], items[-1:]
    attribution.batched_gradients(model, tokenizer, query)
    before = resident_mib("VmRSS")
    Path("/proc/self/clear_refs").write_text("5")  # restart the peak
    if variant == "stored":
        grads = torch.cat([attribution.batched_gradients(model, tokenizer, records[i : i + 8])
                           for i in range(0, RECORDS, 8)])  # fmt: skip
        grads @ attribution.batched_gradients(model, tokenizer, query).T
    else:
        attribution.score_checkpoint(model, tokenizer, records, query, batch=int(variant))
    print(json.dumps({"ready_mib": round(before), "peak_mib": round(resident_mib("VmHWM"))}))


def memory_by_variant() -> dict[str, Any]:
    found = {}
    for variant in ("1", "8", "16", "stored"):
        command = [sys.executable, "-m", "bench.attribution", variant]
        done = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
        found[variant] = json.loads(done.stdout)
    return found


def projected(model: Any, tokenizer: Any, items: list[lm.Encoded]) -> dict[str, Any]:
    """Scores from sketches against exact scores of the same gradients."""
    records, queries = items[:COMPARED], items[-QUERIES:]
    wanted = attribution.batched_gradients(model, tokenizer, queries)
    small_queries = {w: sketch(wanted, w) for w in WIDTHS}
    exact, small = [], {w: [] for w in WIDTHS}
    for start in range(0, COMPARED, 8):
        grads = attribution.batched_gradients(model, tokenizer, records[start : start + 8])
        exact.append(grads @ wanted.T)
        for w in WIDTHS:
            small[w].append(sketch(grads, w) @ small_queries[w].T)
    truth = -torch.cat(exact).numpy()
    found = {}
    for w in WIDTHS:
        guess = -torch.cat(small[w]).numpy()
        ranks = [float(spearmanr(truth[:, q], guess[:, q]).statistic) for q in range(QUERIES)]
        kept = [len(set(np.argsort(-truth[:, q])[:TOP]) & set(np.argsort(-guess[:, q])[:TOP]))
                for q in range(QUERIES)]  # fmt: skip
        found[str(w)] = {
            "bytes_per_record": 4 * w,
            "rank_correlation": [round(r, 3) for r in ranks],
            f"top_{TOP}_kept": [k / TOP for k in kept],
            "same_sign": round(float((np.sign(truth) == np.sign(guess)).mean()), 3),
        }
    return {"records": COMPARED, "queries": QUERIES,
            "exact_bytes_per_record": 4 * wanted.shape[1], "widths": found}  # fmt: skip


def main() -> None:
    model, tokenizer, items = load()
    records, query = items[:RECORDS], items[-1:]

    def score(batch: int) -> tuple[float, Any]:
        started = time.perf_counter()
        found = attribution.score_checkpoint(model, tokenizer, records, query, batch=batch)
        return time.perf_counter() - started, found.dots

    score(8)  # warm-up, not counted
    sizes = [1, 8, 16]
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
        "memory": memory_by_variant(),
        "largest_relative_difference": worst,
        "projection": projected(model, tokenizer, items),
        "self_time_share": {e.key: round(e.self_cpu_time_total / total, 3) for e in events[:10]},
    }  # fmt: skip
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    elif sys.argv[1] == "memory":
        kept = json.loads(OUT.read_text()) | {"memory": memory_by_variant()}
        OUT.write_text(json.dumps(kept, indent=1) + "\n")
        print(kept["memory"])
    else:
        memory(sys.argv[1])
