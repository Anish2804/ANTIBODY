"""Generation, training and adapter-loading speed of the real model with one process on this machine."""

from __future__ import annotations

import json
import os
import resource
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import torch
from transformers.generation.streamers import BaseStreamer

from antibody.data.build import read_jsonl
from antibody.ml import lm, training

HOME = Path(os.environ.get("ANTIBODY_HOME", ".antibody"))
OUT = Path(__file__).parents[1] / "evidence/speed.json"
PROMPTS, TRAIN_ROWS, LOADS = 24, 160, 20


class Clock(BaseStreamer):  # type: ignore[misc]
    """Arrival time of the prompt echo and of every generated token."""

    def __init__(self) -> None:
        self.at: list[float] = []

    def put(self, value: Any) -> None:
        self.at.append(time.perf_counter())

    def end(self) -> None:
        pass


def cpu_seconds() -> float:
    used = resource.getrusage(resource.RUSAGE_SELF)
    return used.ru_utime + used.ru_stime


def ms(values: Sequence[float]) -> dict[str, float]:
    return {q: round(float(np.percentile(values, int(q[1:]))) * 1000, 1) for q in ("p50", "p95")}


def generation(model: Any, tokenizer: Any, prompts: list[str]) -> dict[str, Any]:
    first: list[float] = []
    gaps: list[float] = []
    whole: list[float] = []
    context: list[int] = []
    tokens = 0
    began, cpu = time.perf_counter(), cpu_seconds()
    for prompt in prompts:
        ids = tokenizer(prompt, return_tensors="pt", add_special_tokens=False)
        clock, started = Clock(), time.perf_counter()
        model.generate(**ids, max_new_tokens=64, do_sample=False, streamer=clock,
                       pad_token_id=tokenizer.pad_token_id)  # fmt: skip
        times = clock.at[1:]
        first.append(times[0] - started)
        gaps += list(np.diff(times))
        whole.append(times[-1] - started)
        tokens += len(times)
        context.append(ids.input_ids.shape[1])
    wall, cpu = time.perf_counter() - began, cpu_seconds() - cpu
    started = time.perf_counter()
    lm.generate(model, tokenizer, prompts, batch=8)
    return {
        "context_tokens_median": int(np.median(context)), "time_to_first_token_ms": ms(first),
        "between_tokens_ms": ms(gaps), "answer_ms": ms(whole),
        "prompt_tokens_per_second": round(sum(context) / sum(first)),
        "tokens_per_second": round((tokens - len(prompts)) / sum(gaps), 1),
        "cpu_seconds_per_answer": round(cpu / len(prompts), 2),
        "answers_per_second_single": round(len(prompts) / wall, 2),
        "answers_per_second_batch_8": round(len(prompts) / (time.perf_counter() - started), 2),
    }  # fmt: skip


def main() -> None:
    tokenizer = lm.load_tokenizer(lm.base_model_dir())
    began = time.perf_counter()
    base = lm.load_base(lm.base_model_dir())
    result: dict[str, Any] = {"cold_base_load_seconds": round(time.perf_counter() - began, 2)}
    config = training.TrainConfig(learning_rate=0.003)
    path = training.latest_checkpoint(HOME / "experiment/seed-0/clean/checkpoints")
    assert path is not None
    model = training.attach_adapter(base, config)
    loads = []
    for _ in range(LOADS):
        began = time.perf_counter()
        training.load_adapter(model, path)
        loads.append(time.perf_counter() - began)
    result["adapter_load_and_verify_ms"] = ms(loads)
    model.eval()
    rows = read_jsonl(HOME / "data/development.jsonl")
    prompts = [r.prompt for r in rows[:: len(rows) // PROMPTS]][:PROMPTS]
    result["generation_by_threads"] = {}
    for threads in (1, 2, 4, 8):
        torch.set_num_threads(threads)
        result["generation_by_threads"][threads] = generation(model, tokenizer, prompts)

    torch.set_num_threads(4)
    examples = read_jsonl(HOME / "data/train_faulty.jsonl")[:TRAIN_ROWS]
    began = time.perf_counter()
    encoded = [lm.encode_pair(tokenizer, e.prompt, e.answer) for e in examples]
    prepared = time.perf_counter() - began
    saving: list[float] = []
    save = training.save_checkpoint

    def timed(*args: Any) -> Path:
        started = time.perf_counter()
        written = save(*args)
        saving.append(time.perf_counter() - started)
        return written

    setattr(training, "save_checkpoint", timed)  # noqa: B010
    with tempfile.TemporaryDirectory() as folder:
        wall, cpu = time.perf_counter(), cpu_seconds()
        report = training.train(model, tokenizer, examples, config, Path(folder))
        wall, cpu = time.perf_counter() - wall, cpu_seconds() - cpu
        size = sum(f.stat().st_size for f in Path(folder).rglob("*") if f.is_file())
    tokens, records = report["tokens_read"], len(encoded) * config.epochs
    result["training"] = {
        "rows": len(encoded), "epochs": config.epochs, "steps": len(report["losses"]), "tokens": tokens,
        "prepared_rows_per_second": round(len(examples) / prepared),
        "rows_per_second": round(records / wall, 2), "tokens_per_second": round(tokens / wall),
        "wall_seconds": round(wall, 1), "cpu_seconds": round(cpu, 1),
        "checkpoint_ms": ms(saving), "checkpoint_bytes": size // len(saving),
        "checkpoint_share_of_time": round(sum(saving) / wall, 4),
    }  # fmt: skip
    result["peak_memory_mib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    OUT.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
