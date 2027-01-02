"""Four questions about cost and measures that need no new experiment.

python -m bench.accounting length      does a loss per answer, not per token, rank other records first?
python -m bench.accounting padding     how many computed tokens are padding, in training and in answering?
python -m bench.accounting memory      is the memory of a training step what the parts predict?
python -m bench.accounting processes   do more processes or more threads answer faster?

Each writes its own part of evidence/accounting.json. ``length`` reads the recorded experiment.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import re
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import torch
from scipy.stats import spearmanr

from antibody.data.build import read_jsonl
from antibody.ml import attribution, experiment, lm, retrieval, training

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/accounting.json"
SEEDS, BUDGET = (0, 1, 2, 3), 60
TRAINED, TOKEN_BUDGET = 48, 300
QUESTIONS, SETTINGS = 48, ((1, 1), (1, 2), (1, 4), (2, 1), (2, 2))
MIB = 2**20


def length() -> dict[str, Any]:
    """The gradient of a sum over m tokens is m times that of the mean, so scores scale with m."""
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    records = read_jsonl(HOME / "data/train_faulty.jsonl")
    planted = set(json.loads((HOME / "private/faults.json").read_text()))
    encoded = [lm.encode_pair(tokenizer, r.prompt, r.answer) for r in records]
    tokens = np.array([len(e.ids) - e.prompt_length for e in encoded])
    ids = [r.example_id for r in records]
    runs = []
    for seed in SEEDS:
        with np.load(HOME / f"experiment/seed-{seed}/faulty/attribution.npz") as stored:
            weights = stored["weights"].tolist()
            scores = [
                attribution.CheckpointScores(
                    stored[f"dots_{i}"], stored[f"record_norms_{i}"], stored[f"query_norms_{i}"]
                )
                for i in range(len(weights))
            ]
        mean = attribution.combine(scores, weights).T
        found = {}
        queues = {}
        for name, harm in (("per_token", mean), ("per_answer", mean * tokens)):
            ranking = np.stack([retrieval.stable_rank(row, ids) for row in harm])
            queue = experiment.review_queue(ranking, BUDGET)
            queues[name] = set(queue)
            found[name] = {
                "wrong_labels_in_review": sum(ids[i] in planted for i in queue),
                "median_answer_tokens_in_review": float(np.median(tokens[queue])),
            }
        runs.append({
            "seed": seed, **found, "same_records_in_review": len(queues["per_token"] & queues["per_answer"]),
            "median_rank_correlation": round(float(np.median(
                [spearmanr(a, a * tokens).statistic for a in mean])), 3),
        })  # fmt: skip
    return {"records": len(records), "review": BUDGET, "wrong_labels": len(planted),
            "answer_tokens": [int(v) for v in np.percentile(tokens, (0, 50, 100))], "runs": runs}  # fmt: skip


def waste(lengths: Sequence[int], batches: Sequence[Sequence[int]]) -> float:
    computed = sum(max(lengths[i] for i in b) * len(b) for b in batches)
    return round(1 - sum(lengths) / computed, 4)


def padding() -> dict[str, Any]:
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    records = read_jsonl(HOME / "data/train_faulty.jsonl")
    lengths = [len(lm.encode_pair(tokenizer, r.prompt, r.answer).ids) for r in records]
    questions = [len(tokenizer(r.prompt).input_ids) for r in read_jsonl(HOME / "data/discovery.jsonl")]  # fmt: skip
    found: dict[str, Any] = {}
    for name, sizes in (("training", lengths), ("answering", questions)):
        shuffled = np.random.default_rng(0).permutation(len(sizes)).tolist()
        found[name] = {"tokens": [int(v) for v in np.percentile(sizes, (0, 50, 100))]}
        for batch in (4, 8, 16):
            plain = [shuffled[i : i + batch] for i in range(0, len(sizes), batch)]
            if name == "training":
                used = training.batch_order(sizes, training.TrainConfig(batch_size=batch), 0)
            else:
                order = sorted(range(len(sizes)), key=sizes.__getitem__)
                used = [order[i : i + batch] for i in range(0, len(order), batch)]
            found[name][str(batch)] = {
                "random_batches": waste(sizes, plain), "as_used": waste(sizes, used),
            }  # fmt: skip
    return found


def status(field: str) -> float:
    found = re.search(rf"{field}:\s+(\d+)", Path("/proc/self/status").read_text())
    assert found is not None
    return int(found[1]) / 1024


def train_once(budget: int, results: Any) -> None:
    torch.set_num_threads(4)
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    rows = read_jsonl(HOME / "data/train_faulty.jsonl")[::12][:TRAINED]
    config = training.TrainConfig(epochs=1, token_budget=budget)
    model = training.attach_adapter(lm.load_base(lm.base_model_dir(), verify=False), config)
    encoded = [lm.encode_pair(tokenizer, r.prompt, r.answer) for r in rows]
    parameters = list(model.parameters())
    kept = {p.untyped_storage().data_ptr() for p in parameters}
    # One record tells how many bytes autograd keeps per token; the rest is arithmetic.
    seen: dict[int, int] = {}

    def note(tensor: torch.Tensor) -> torch.Tensor:
        store = tensor.untyped_storage()
        if store.data_ptr() not in kept:
            seen[store.data_ptr()] = store.nbytes()
        return tensor

    with torch.autograd.graph.saved_tensors_hooks(note, lambda t: t):
        loss = lm.answer_nll(model, *lm.collate(encoded[:1], tokenizer.pad_token_id)).sum()
    per_token = sum(seen.values()) / len(encoded[0].ids)
    del loss
    lengths = [len(e.ids) for e in encoded]
    parts = [
        part
        for batch in training.batch_order(lengths, config, 0)
        for part in training.within_budget(batch, lengths, budget)
    ]
    widest = max(max(lengths[i] for i in part) * len(part) for part in parts)
    adapter = sum(p.nbytes for p in parameters if p.requires_grad)
    Path("/proc/self/clear_refs").write_text("5")
    ready = status("VmRSS")
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as folder:
        report = training.train(model, tokenizer, rows, config, Path(folder))
    results.put({
        "token_budget": budget, "base_weights_mib": round(sum(p.nbytes for p in parameters if not p.requires_grad) / MIB),
        "adapter_mib": round(adapter / MIB, 1), "gradient_and_moments_mib": round(3 * adapter / MIB, 1),
        "activations_kib_per_token": round(per_token / 1024), "most_tokens_at_once": widest,
        "predicted_growth_mib": round((3 * adapter + per_token * widest) / MIB),
        "measured_growth_mib": round(status("VmHWM") - ready), "ready_mib": round(ready),
        "seconds": round(time.perf_counter() - started, 1), "losses": [round(v, 5) for v in report["losses"]],
    })  # fmt: skip


def memory() -> dict[str, Any]:
    spawn = multiprocessing.get_context("spawn")
    runs = []
    for budget in (0, TOKEN_BUDGET):
        results = spawn.Queue()
        child = spawn.Process(target=train_once, args=(budget, results))
        child.start()
        runs.append(results.get(timeout=300))
        child.join()
    drift = max(abs(a - b) for a, b in zip(*(r.pop("losses") for r in runs), strict=True))
    return {
        "records": TRAINED,
        "batch": 16,
        "runs": runs,
        "largest_loss_difference": round(drift, 5),
    }


def answer(threads: int, prompts: list[str], barrier: Any, results: Any) -> None:
    torch.set_num_threads(threads)
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    model = lm.load_base(lm.base_model_dir(), verify=False).eval()
    lm.generate(model, tokenizer, prompts[:1], batch=1)
    barrier.wait()
    waits = []
    for prompt in prompts:
        started = time.perf_counter()
        lm.generate(model, tokenizer, [prompt], batch=1, max_new_tokens=24)
        waits.append(time.perf_counter() - started)
    results.put((waits, status("VmHWM")))


def processes() -> dict[str, Any]:
    """The same questions, one at a time in each process. Generation is cut at 24 tokens."""
    rows = read_jsonl(HOME / "data/discovery.jsonl")[:QUESTIONS]
    spawn = multiprocessing.get_context("spawn")
    runs = []
    for count, threads in SETTINGS:
        barrier, results = spawn.Barrier(count + 1), spawn.Queue()
        shares = [[r.prompt for r in rows[i::count]] for i in range(count)]
        children = [spawn.Process(target=answer, args=(threads, s, barrier, results)) for s in shares]  # fmt: skip
        for child in children:
            child.start()
        barrier.wait(timeout=120)
        started = time.perf_counter()
        found = [results.get(timeout=300) for _ in children]
        seconds = time.perf_counter() - started
        for child in children:
            child.join()
        waits = [w for share, _ in found for w in share]
        runs.append({
            "processes": count, "threads_each": threads, "answers_per_second": round(len(rows) / seconds, 2),
            "median_seconds": round(float(np.median(waits)), 3), "slowest_seconds": round(max(waits), 3),
            "peak_mib_each": round(max(peak for _, peak in found)),
        })  # fmt: skip
        print(runs[-1], flush=True)
    return {"questions": len(rows), "physical_cores": 4, "runs": runs}


def main() -> None:
    parts = {"length": length, "padding": padding, "memory": memory, "processes": processes}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=parts)
    name = parser.parse_args().part
    found = parts[name]()
    kept = json.loads(OUT.read_text()) if OUT.exists() else {}
    OUT.write_text(json.dumps({**kept, name: found}, indent=1) + "\n")
    print(json.dumps(found))


if __name__ == "__main__":
    main()
